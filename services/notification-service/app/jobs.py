"""Background jobs, all driven by the durable scheduler (`scheduled_jobs`, no RLS) so no worker
needs BYPASSRLS: a due job names its tenant and runs in that tenant's transaction. Network calls
(identity-service, SMTP) never happen inside a database transaction. For those jobs the scheduled
handler only *claims* the work: it re-arms the job for 5 minutes (a lease) inside its
transaction; the real work then runs outside any transaction and records its outcome in a fresh
one. If the process dies in between, the lease expires and the job runs again (at-least-once; a
crash after SMTP accepted the mail but before we recorded it can send that one email twice).
Retry schedule for email: 1 m, 5 m, 30 m, 2 h, then `failed` with an ERROR log. A directory
outage (identity-service down) retries on the same schedule but only gives up after 24 h, never
sooner: a security notice is not dropped because a dependency blinked."""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Table, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.directory import DirectoryError, Recipient
from app.adapters.mailer import MailError
from app.domain.render import ROLES_ALL, SECURITY, RenderError, ist_display, render
from app.domain.tokens import make_token
from app.repo import ops
from app.repo.tables import (
    adapter_incidents,
    batch_items,
    intents,
    notifications,
    preferences,
    send_log,
)
from app.services import Services
from directupi_common.clock import Clock
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.money import paise_to_rupee_str
from directupi_common.scheduler import cancel, run_due, schedule

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
LEASE_MARGIN = timedelta(seconds=30)
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
DIRECTORY_GIVE_UP = timedelta(hours=24)
HOURLY_LIMIT = 30  # non-security emails per person per hour
DIGEST_CASES_SHOWN = 10
REASON_LABELS = {
    "unmatched_credit": "money received with no matching order",
    "ambiguous": "money that could match more than one order",
    "amount_mismatch": "amount does not match the order",
    "late_payment": "payment after the order expired",
    "duplicate_credit": "duplicate credit",
    "needs_approval": "decision needs approval",
    "security_review": "held for security review",
    "cancelled_but_paid": "paid after the order was cancelled",
    "conflict": "conflicting confirmations",
}


@dataclass(frozen=True)
class Claim:
    ref: str
    ctx: TenantContext


def _rupees(paise: int) -> str:
    return f"₹{paise_to_rupee_str(paise)}"


async def _claim(
    factory: async_sessionmaker[AsyncSession], clock: Clock, kind: str, table: Table
) -> list[Claim]:
    claimed: list[Claim] = []

    async def handler(session: AsyncSession, ref: str, clk: Clock) -> None:
        row = (
            await session.execute(
                select(table.c.merchant_id, table.c.livemode, table.c.status).where(
                    table.c.id == ref
                )
            )
        ).first()
        if row is None or row.status != "queued":
            return  # done elsewhere: the job is deleted
        ctx = TenantContext(row.merchant_id, row.livemode)
        claimed.append(Claim(ref, ctx))
        # The lease must differ from the scheduler's own lease (now + 5 min) or run_due would see an
        # unchanged due time and delete the job as finished.
        await schedule(session, kind, ctx, ref, clk.now() + LEASE + LEASE_MARGIN)

    await run_due(factory, clock, kind, handler)
    return claimed


# --- expanding an intent into one notification per recipient ---


async def _retry_or_fail_intent(
    svc: Services, claim: Claim, reason: str, created_at: datetime
) -> None:
    now = svc.clock.now()
    async with tenant_session(svc.sessions, claim.ctx) as db:
        attempts: int = (
            await db.execute(
                update(intents)
                .where(intents.c.id == claim.ref, intents.c.merchant_id == claim.ctx.merchant_id)
                .values(attempts=intents.c.attempts + 1, last_error=reason)
                .returning(intents.c.attempts)
            )
        ).scalar_one()
        if now - created_at >= DIRECTORY_GIVE_UP:
            await db.execute(
                update(intents)
                .where(intents.c.id == claim.ref, intents.c.merchant_id == claim.ctx.merchant_id)
                .values(status="failed")
            )
            await cancel(db, ops.EXPAND, claim.ref)
            log.error(
                "notification intent failed", extra={"intent_id": claim.ref, "reason": reason}
            )
            return
        delay = BACKOFF[min(attempts, len(BACKOFF)) - 1]
        await schedule(db, ops.EXPAND, claim.ctx, claim.ref, now + delay)


async def _expand(svc: Services, claim: Claim) -> bool:
    async with tenant_session(svc.sessions, claim.ctx) as db:
        row = (
            await db.execute(
                select(intents).where(
                    intents.c.id == claim.ref, intents.c.merchant_id == claim.ctx.merchant_id
                )
            )
        ).first()
    if row is None or row.status != "queued":
        return False
    try:
        people = await svc.directory.recipients(claim.ctx.merchant_id, row.roles)
    except DirectoryError as exc:
        await _retry_or_fail_intent(svc, claim, f"directory:{exc}", row.created_at)
        return False
    now = svc.clock.now()
    async with tenant_session(svc.sessions, claim.ctx) as db:
        for user_id in sorted({p.user_id for p in people}):
            note_id = svc.ids.new("ntf")
            created = (
                await db.execute(
                    pg_insert(notifications)
                    .values(
                        id=note_id,
                        merchant_id=claim.ctx.merchant_id,
                        livemode=claim.ctx.livemode,
                        category=row.category,
                        template=row.template,
                        dedupe_key=f"{row.dedupe_key}:{user_id}",
                        user_id=user_id,
                        variables=row.variables,
                        status="queued",
                        next_attempt_at=now,
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["dedupe_key"])
                    .returning(notifications.c.id)
                )
            ).first()
            if created is not None:
                await schedule(db, ops.SEND, claim.ctx, note_id, now)
        if not people:
            log.warning("no recipients for notification", extra={"intent_id": claim.ref})
        await db.execute(
            update(intents)
            .where(intents.c.id == claim.ref, intents.c.merchant_id == claim.ctx.merchant_id)
            .values(status="expanded")
        )
        await cancel(db, ops.EXPAND, claim.ref)
    return True


async def run_expand(factory: async_sessionmaker[AsyncSession], clock: Clock, svc: Services) -> int:
    done = 0
    for claim in await _claim(factory, clock, ops.EXPAND, intents):
        done += await _expand(svc, claim)
    return done


# --- sending one notification ---


async def _finish(
    svc: Services,
    claim: Claim,
    *,
    status: str,
    error: str | None = None,
    sent: bool = False,
) -> None:
    now = svc.clock.now()
    async with tenant_session(svc.sessions, claim.ctx) as db:
        values: dict[str, Any] = {
            "status": status,
            "attempts": notifications.c.attempts + (1 if sent else 0),
            "last_error": error,
        }
        if sent:
            values["sent_at"] = now
        await db.execute(
            update(notifications)
            .where(
                notifications.c.id == claim.ref,
                notifications.c.merchant_id == claim.ctx.merchant_id,
            )
            .values(**values)
        )
        await cancel(db, ops.SEND, claim.ref)


async def _retry_or_fail(
    svc: Services, claim: Claim, reason: str, *, count_attempt: bool, created_at: datetime
) -> None:
    now = svc.clock.now()
    async with tenant_session(svc.sessions, claim.ctx) as db:
        attempts: int = (
            await db.execute(
                update(notifications)
                .where(
                    notifications.c.id == claim.ref,
                    notifications.c.merchant_id == claim.ctx.merchant_id,
                )
                .values(attempts=notifications.c.attempts + 1, last_error=reason)
                .returning(notifications.c.attempts)
            )
        ).scalar_one()
        exhausted = (
            attempts > len(BACKOFF) if count_attempt else now - created_at >= DIRECTORY_GIVE_UP
        )
        if exhausted:
            await db.execute(
                update(notifications)
                .where(
                    notifications.c.id == claim.ref,
                    notifications.c.merchant_id == claim.ctx.merchant_id,
                )
                .values(status="failed")
            )
            await cancel(db, ops.SEND, claim.ref)
            log.error(
                "notification failed permanently",
                extra={"notification_id": claim.ref, "reason": reason, "attempts": attempts},
            )
            return
        delay = BACKOFF[min(attempts, len(BACKOFF)) - 1]
        await db.execute(
            update(notifications)
            .where(notifications.c.id == claim.ref)
            .values(next_attempt_at=now + delay)
        )
        await schedule(db, ops.SEND, claim.ctx, claim.ref, now + delay)


async def _suppression(svc: Services, user_id: str, category: str) -> str | None:
    """Why a non-security email must not go out now, or None. Security never reaches here."""
    now = svc.clock.now()
    # preferences and send_log are per user, not per tenant: plain transaction, no tenant context
    async with worker_session(svc.sessions) as db:
        prefs = (
            await db.execute(select(preferences).where(preferences.c.user_id == user_id))
        ).first()
        if prefs is not None and not getattr(prefs, category):
            return "preference_off"
        await db.execute(delete(send_log).where(send_log.c.at < now - timedelta(hours=2)))
        recent: int = (
            await db.execute(
                select(func.count())
                .select_from(send_log)
                .where(send_log.c.user_id == user_id, send_log.c.at > now - timedelta(hours=1))
            )
        ).scalar_one()
    return "rate_limited" if recent >= HOURLY_LIMIT else None


def _unsubscribe_url(svc: Services, user_id: str, category: str) -> str:
    token = make_token(svc.unsubscribe_key, user_id, category, svc.clock.now())
    return f"{svc.unsubscribe_base_url}/unsubscribe/{token}"


async def _send(svc: Services, claim: Claim) -> bool:  # noqa: PLR0911 - one exit per outcome
    async with tenant_session(svc.sessions, claim.ctx) as db:
        row = (
            await db.execute(
                select(notifications).where(
                    notifications.c.id == claim.ref,
                    notifications.c.merchant_id == claim.ctx.merchant_id,
                )
            )
        ).first()
    if row is None or row.status != "queued":
        return False
    if row.category != SECURITY:  # security notices ignore preferences and limits, always
        reason = await _suppression(svc, row.user_id, row.category)
        if reason is not None:
            await _finish(svc, claim, status="suppressed", error=reason)
            return False
    try:
        people = await svc.directory.recipients(claim.ctx.merchant_id, ROLES_ALL)
    except DirectoryError as exc:
        await _retry_or_fail(
            svc, claim, f"directory:{exc}", count_attempt=False, created_at=row.created_at
        )
        return False
    person: Recipient | None = next((p for p in people if p.user_id == row.user_id), None)
    if person is None:  # left the team or lost verification since the event
        await _finish(svc, claim, status="suppressed", error="not_a_recipient")
        return False
    variables = dict(row.variables)
    unsubscribe: str | None = None
    if row.category != SECURITY:
        unsubscribe = _unsubscribe_url(svc, row.user_id, row.category)
        variables["unsubscribe_url"] = unsubscribe
    try:
        content = render(row.template, variables)
    except RenderError:
        await _finish(svc, claim, status="failed", error="render")
        log.error("notification cannot be rendered", extra={"notification_id": claim.ref})
        return False
    try:
        await svc.mailer.send(person.email, content, unsubscribe_url=unsubscribe)
    except MailError as exc:
        await _retry_or_fail(
            svc, claim, f"smtp:{exc}", count_attempt=True, created_at=row.created_at
        )
        return False
    await _finish(svc, claim, status="sent", sent=True)
    if row.category != SECURITY:
        async with worker_session(svc.sessions) as db:
            await db.execute(insert(send_log).values(user_id=row.user_id, at=svc.clock.now()))
    return True


async def run_send(factory: async_sessionmaker[AsyncSession], clock: Clock, svc: Services) -> int:
    sent = 0
    for claim in await _claim(factory, clock, ops.SEND, notifications):
        sent += await _send(svc, claim)
    return sent


# --- digests and the adapter check (pure database work: run inside the scheduler's transaction) ---


def _digest_variables(items: Sequence[Any], now: datetime) -> dict[str, Any]:
    amounts = [i.item["amount_paise"] for i in items if i.item.get("amount_paise")]
    shown = items[:DIGEST_CASES_SHOWN]
    return {
        "mode_label": "",  # filled by the caller
        "occurred_at": ist_display(now),
        "count": len(items),
        "total_amount": _rupees(sum(amounts)) if amounts else "",
        "cases": [
            {
                "reason_label": REASON_LABELS.get(
                    i.item.get("reason", ""), str(i.item.get("reason", "")).replace("_", " ")
                ),
                "amount": _rupees(i.item["amount_paise"]) if i.item.get("amount_paise") else "",
            }
            for i in shown
        ],
        "more": max(0, len(items) - len(shown)),
    }


async def flush_batch(db: AsyncSession, ref: str, clock: Clock, svc: Services) -> None:
    merchant_id, mode_text, batch_key = ref.split(":", 2)
    ctx = TenantContext(merchant_id, mode_text == "live")
    items = (
        await db.execute(
            select(batch_items.c.id, batch_items.c.item)
            .where(
                batch_items.c.merchant_id == merchant_id,
                batch_items.c.livemode == ctx.livemode,
                batch_items.c.batch_key == batch_key,
                batch_items.c.flushed_at.is_(None),
            )
            .order_by(batch_items.c.created_at, batch_items.c.id)
        )
    ).all()
    if not items:
        return
    now = clock.now()
    mode_label = "Live mode" if ctx.livemode else "Test mode"
    if batch_key == "attention":
        template, roles = "attention_digest", ("owner", "finance")
        variables = {**_digest_variables(items, now), "mode_label": mode_label}
    elif batch_key.startswith("webhooks:"):
        template, roles = "webhook_delivery_failed", ("developer", "owner")
        variables = {
            "mode_label": mode_label,
            "occurred_at": ist_display(now),
            "endpoint_id": batch_key.split(":", 1)[1],
            "count": len(items),
        }
    else:
        raise ValueError("unknown batch key")
    await ops.add_intent(
        db,
        svc,
        ctx,
        template=template,
        dedupe_key=f"batch:{ref}:{items[0].id}",
        roles=roles,
        variables=variables,
    )
    await ops.mark_flushed(db, [i.id for i in items], now)


async def adapter_alert(db: AsyncSession, ref: str, clock: Clock, svc: Services) -> None:
    """Five minutes after `adapter.health.degraded`: email only if it is still degraded."""
    merchant_id, mode_text, connection = ref.split(":", 2)
    ctx = TenantContext(merchant_id, mode_text == "live")
    row = (
        await db.execute(
            select(adapter_incidents).where(
                adapter_incidents.c.merchant_id == merchant_id,
                adapter_incidents.c.livemode == ctx.livemode,
                adapter_incidents.c.connection_id == connection,
            )
        )
    ).first()
    if row is None or row.recovered_at is not None or row.notified_at is not None:
        return
    await ops.add_intent(
        db,
        svc,
        ctx,
        template="adapter_degraded",
        dedupe_key=f"adapter:{row.degraded_event_id}",
        roles=("owner", "developer"),
        variables={
            "mode_label": "Live mode" if ctx.livemode else "Test mode",
            "occurred_at": ist_display(row.degraded_at),
            "adapter": row.adapter,
            "connection_id": connection,
            "reason": row.reason,
        },
    )
    await db.execute(
        update(adapter_incidents)
        .where(
            adapter_incidents.c.merchant_id == merchant_id,
            adapter_incidents.c.livemode == ctx.livemode,
            adapter_incidents.c.connection_id == connection,
        )
        .values(notified_at=clock.now())
    )


async def run_flush(factory: async_sessionmaker[AsyncSession], clock: Clock, svc: Services) -> int:
    async def handler(db: AsyncSession, ref: str, clk: Clock) -> None:
        await flush_batch(db, ref, clk, svc)

    return await run_due(factory, clock, ops.FLUSH, handler)


async def run_adapter_alerts(
    factory: async_sessionmaker[AsyncSession], clock: Clock, svc: Services
) -> int:
    async def handler(db: AsyncSession, ref: str, clk: Clock) -> None:
        await adapter_alert(db, ref, clk, svc)

    return await run_due(factory, clock, ops.ADAPTER, handler)


JobFn = Callable[[async_sessionmaker[AsyncSession], Clock, Services], Awaitable[int]]
