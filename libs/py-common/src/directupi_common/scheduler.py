"""Durable delayed work (order expiry, status lookups, waiting-credit retries) without a BYPASSRLS
role. `scheduled_jobs` holds only routing data (kind, tenant, a reference id, due time), never
PII, so like the outbox it has no tenant RLS and the worker can find due work across tenants.
Each due job is then run inside `tenant_session` for its own merchant and mode, so the job's real
reads and writes are still bound by RLS. Delivery is at-least-once: handlers must be idempotent
(conditional updates, unique keys). A job is (kind, ref) unique: scheduling again moves the due
time (e.g. re-arming a lookup)."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    delete,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import Clock
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.outbox import retry_delay

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
MAX_BACKOFF = timedelta(minutes=10)
_meta = MetaData()


def add_scheduler_table(metadata: MetaData) -> Table:
    """Register `scheduled_jobs` on a service's metadata (no RLS: routing data only)."""
    return Table(
        "scheduled_jobs",
        metadata,
        Column("id", BigInteger, primary_key=True, autoincrement=True),
        Column("kind", Text, nullable=False),
        Column("ref", Text, nullable=False),
        Column("merchant_id", Text, nullable=False),
        Column("livemode", Boolean, nullable=False),
        Column("due_at", DateTime(timezone=True), nullable=False),
        Column("attempts", Integer, nullable=False, server_default="0"),
        Column("last_error", Text),
        UniqueConstraint("kind", "ref", name="scheduled_jobs_kind_ref"),
        Index("scheduled_jobs_due", "kind", "due_at"),
    )


JOBS = add_scheduler_table(_meta)
JobHandler = Callable[[AsyncSession, str, Clock], Awaitable[None]]


@dataclass(frozen=True)
class Due:
    id: int
    ref: str
    ctx: TenantContext
    leased_until: datetime


async def schedule(
    session: AsyncSession, kind: str, ctx: TenantContext, ref: str, due_at: datetime
) -> None:
    """Add or move a job in the caller's transaction (it commits with the business change)."""
    stmt = insert(JOBS).values(
        kind=kind, ref=ref, merchant_id=ctx.merchant_id, livemode=ctx.livemode, due_at=due_at
    )
    await session.execute(
        stmt.on_conflict_do_update(
            constraint="scheduled_jobs_kind_ref",
            set_={"due_at": stmt.excluded.due_at, "attempts": 0, "last_error": None},
        )
    )


async def cancel(session: AsyncSession, kind: str, ref: str) -> None:
    await session.execute(delete(JOBS).where(JOBS.c.kind == kind, JOBS.c.ref == ref))


async def _claim(
    factory: async_sessionmaker[AsyncSession], kind: str, now: datetime, limit: int
) -> list[Due]:
    """Lease due jobs (push their due time past the lease) so parallel workers never share one."""
    async with worker_session(factory) as session:
        rows = (
            await session.execute(
                select(JOBS.c.id, JOBS.c.ref, JOBS.c.merchant_id, JOBS.c.livemode)
                .where(JOBS.c.kind == kind, JOBS.c.due_at <= now)
                .order_by(JOBS.c.due_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if rows:
            await session.execute(
                update(JOBS).where(JOBS.c.id.in_([r.id for r in rows])).values(due_at=now + LEASE)
            )
    return [Due(r.id, r.ref, TenantContext(r.merchant_id, r.livemode), now + LEASE) for r in rows]


async def run_due(
    factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    kind: str,
    handler: JobHandler,
    *,
    limit: int = 100,
) -> int:
    """Run every due job of `kind` once. Success deletes the job in the handler's own transaction;
    failure backs it off. Returns the number of jobs that succeeded."""
    done = 0
    for job in await _claim(factory, kind, clock.now(), limit):
        try:
            async with tenant_session(factory, job.ctx) as session:
                await handler(session, job.ref, clock)
                # Delete only the lease we hold: if the handler re-scheduled the same job, keep it.
                await session.execute(
                    delete(JOBS).where(JOBS.c.id == job.id, JOBS.c.due_at == job.leased_until)
                )
            done += 1
        except Exception as exc:  # one bad job must not stop the others
            log.warning("scheduled job failed", extra={"kind": kind, "error": type(exc).__name__})
            async with worker_session(factory) as session:
                attempts: int = (
                    await session.execute(
                        update(JOBS)
                        .where(JOBS.c.id == job.id)
                        .values(attempts=JOBS.c.attempts + 1, last_error=type(exc).__name__)
                        .returning(JOBS.c.attempts)
                    )
                ).scalar_one()
                delay = retry_delay(attempts, cap=MAX_BACKOFF, jitter=lambda: 1.0)
                await session.execute(
                    update(JOBS).where(JOBS.c.id == job.id).values(due_at=clock.now() + delay)
                )
    return done
