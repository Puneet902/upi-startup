"""Transactional outbox (ADR-0004): write events in the business transaction, publish them from a
relay.

Delivery is at-least-once. Crash safety comes from publishing while holding the row lock and marking
the row published in the same transaction: a crash before commit means the row is published again,
with the same `Nats-Msg-Id` (= event_id), so JetStream's duplicate window and consumer inboxes drop
the repeat.
"""

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Protocol

from nats.js import JetStreamContext
from sqlalchemy import Integer, Text, column, insert, select, table, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.types import DateTime

from directupi_common.clock import Clock, SystemClock
from directupi_common.db import worker_session
from directupi_common.events import EventEnvelope
from directupi_common.logging import redact

log = logging.getLogger(__name__)

_TS = DateTime(timezone=True)
OUTBOX = table(
    "outbox",
    column("id", Text),
    column("event_type", Text),
    column("subject", Text),
    column("payload", JSONB),
    column("created_at", _TS),
    column("next_attempt_at", _TS),
    column("published_at", _TS),
    column("attempts", Integer),
    column("last_error", Text),
)
_MAX_ERROR_LEN = 500


async def add_event(session: AsyncSession, event: EventEnvelope) -> None:
    """Queue an event inside the caller's transaction. It is published only if that transaction
    commits."""
    await session.execute(
        insert(OUTBOX).values(
            id=event.event_id,
            event_type=event.event_type,
            subject=event.subject,
            payload=event.model_dump(mode="json"),
            created_at=event.occurred_at,
            next_attempt_at=event.occurred_at,
            attempts=0,
        )
    )


class Publisher(Protocol):
    async def publish(self, subject: str, data: bytes, msg_id: str) -> None:
        """Publish and wait for the broker's ack; raise on any failure."""
        ...


class JetStreamPublisher:
    def __init__(self, js: JetStreamContext, *, timeout: float = 5.0) -> None:
        self._js = js
        self._timeout = timeout

    async def publish(self, subject: str, data: bytes, msg_id: str) -> None:
        await self._js.publish(
            subject, data, timeout=self._timeout, headers={"Nats-Msg-Id": msg_id}
        )


def _default_jitter() -> float:
    return 0.5 + secrets.randbelow(501) / 1000  # 0.5 .. 1.0


def retry_delay(attempts: int, *, cap: timedelta, jitter: Callable[[], float]) -> timedelta:
    """Exponential backoff (1 s, 2 s, 4 s …) capped at `cap`, multiplied by jitter in (0, 1]."""
    base = min(timedelta(seconds=2 ** min(attempts - 1, 30)), cap)
    return base * jitter()


class OutboxRelay:
    """Publishes pending outbox rows. Safe to run as several replicas (rows are claimed with SKIP
    LOCKED). Runs in a worker Deployment; the outbox table has no RLS, so a plain worker session
    can read it."""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        publisher: Publisher,
        *,
        clock: Clock | None = None,
        batch_size: int = 100,
        max_backoff: timedelta = timedelta(minutes=5),
        jitter: Callable[[], float] = _default_jitter,
    ) -> None:
        self._factory = factory
        self._publisher = publisher
        self._clock = clock or SystemClock()
        self._batch_size = batch_size
        self._max_backoff = max_backoff
        self._jitter = jitter

    async def run_once(self) -> int:
        """Publish one batch. Returns how many rows were published."""
        now = self._clock.now()
        published = 0
        async with worker_session(self._factory) as session:
            rows = (
                await session.execute(
                    select(OUTBOX.c.id, OUTBOX.c.subject, OUTBOX.c.payload, OUTBOX.c.attempts)
                    .where(OUTBOX.c.published_at.is_(None), OUTBOX.c.next_attempt_at <= now)
                    .order_by(OUTBOX.c.created_at, OUTBOX.c.id)
                    .limit(self._batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in rows:
                data = json.dumps(row.payload, separators=(",", ":"), ensure_ascii=False).encode()
                try:
                    await self._publisher.publish(row.subject, data, row.id)
                except Exception as exc:
                    attempts = row.attempts + 1
                    error = redact(f"{type(exc).__name__}: {exc}")[:_MAX_ERROR_LEN]
                    await session.execute(
                        update(OUTBOX)
                        .where(OUTBOX.c.id == row.id)
                        .values(
                            attempts=attempts,
                            last_error=error,
                            next_attempt_at=now
                            + retry_delay(attempts, cap=self._max_backoff, jitter=self._jitter),
                        )
                    )
                    log.warning("outbox publish failed", extra={"event_id": row.id, "error": error})
                    break  # broker is likely down: stop, keep order, retry after backoff
                await session.execute(
                    update(OUTBOX).where(OUTBOX.c.id == row.id).values(published_at=now)
                )
                published += 1
        return published

    async def run(self, stop: asyncio.Event, *, idle_interval: float = 0.5) -> None:
        """Loop until `stop` is set (SIGTERM handler sets it). Finishes the current batch first."""
        while not stop.is_set():
            if await self.run_once() == 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=idle_interval)
