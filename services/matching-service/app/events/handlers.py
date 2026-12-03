"""Consumed events (matching spec §5). Each runs once per event (inbox) inside the event's tenant
transaction, and takes the tenant advisory lock before touching state."""

import logging
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rules import Reason
from app.events.schemas import CreditObserved, OrderSnapshot, SettingsUpdated, UtrClaimed
from app.repo import matching, projections
from app.repo.matching import open_case
from app.repo.tables import matches
from app.services import Services
from directupi_common.clock import Clock
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler
from directupi_common.scheduler import JobHandler

log = logging.getLogger(__name__)
REFUSED_REASONS = {"cancelled_but_paid": Reason.CANCELLED_BUT_PAID, "late_payment": Reason.LATE}
ORDER_EVENTS = (
    "order.created",
    "order.awaiting",
    "order.confirming",
    "order.paid",
    "order.expired",
    "order.cancelled",
    "order.late_payment",
)
RERUN_ON = frozenset({"order.created", "order.awaiting"})


def _tenant(event: EventEnvelope) -> TenantContext | None:
    if event.merchant_id is None:
        log.warning("tenant event without merchant_id ignored", extra={"event_id": event.event_id})
        return None
    return TenantContext(event.merchant_id, event.livemode)


def on_credit_observed(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if _tenant(event) is None:
            return
        payload = CreditObserved.model_validate(event.payload)
        await projections.lock_tenant(db)
        up = await projections.upsert_credit(db, event, payload, now=svc.clock.now())
        await matching.run_matching(db, svc, payload.credit_id, raised=up.raised)

    return handle


def on_order(svc: Services, event_type: str) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _tenant(event)
        if ctx is None:
            return
        snap = OrderSnapshot.model_validate(event.payload)
        await projections.lock_tenant(db)
        applied = await projections.upsert_order(db, event, snap)
        if applied and event_type in RERUN_ON:
            await matching.rerun(db, svc, await projections.waiting_credits_for(db, snap))

    return handle


def on_order_needs_attention(svc: Services) -> Handler:
    """order-service refused one of our confirmations (the order is cancelled, or expired): the
    match stands, a human decides."""

    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _tenant(event)
        if ctx is None:
            return
        snap = OrderSnapshot.model_validate(event.payload)
        await projections.lock_tenant(db)
        await projections.upsert_order(db, event, snap)
        reason = REFUSED_REASONS.get(snap.reason or "")
        if reason is None:
            return
        match = (
            await db.execute(select(matches).where(matches.c.order_id == snap.order_id))
        ).first()
        if match is None:
            return  # a case of our own (no match): nothing was refused
        credit = await projections.get_credit(db, match.credit_id)
        if credit is None:
            raise RuntimeError("match without a credit projection")
        await open_case(
            db,
            svc,
            ctx,
            reason=reason,
            order_id=snap.order_id,
            credit_id=match.credit_id,
            amount_paise=credit.amount_paise,
        )

    return handle


def on_settings_updated(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if _tenant(event) is None:
            return
        payload = SettingsUpdated.model_validate(event.payload)
        await projections.lock_tenant(db)
        await projections.upsert_caps(db, event, payload, now=svc.clock.now())

    return handle


def on_utr_claimed(svc: Services) -> Handler:
    """A payer's claim never confirms. It is logged, and a credit with that UTR that is still
    undecided is run again through the normal rules."""

    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if _tenant(event) is None:
            return
        claim = UtrClaimed.model_validate(event.payload)
        await projections.lock_tenant(db)
        await projections.record_claim(db, event, claim, now=svc.clock.now())
        await matching.rerun(db, svc, await projections.credits_with_utr(db, claim.utr))

    return handle


def make_retry_handler(svc: Services) -> JobHandler:
    async def handle(db: AsyncSession, credit_id: str, _clock: Clock) -> None:
        await projections.lock_tenant(db)
        await matching.run_matching(db, svc, credit_id)

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = {
    "credit.observed": on_credit_observed,
    "order.needs_attention": on_order_needs_attention,
    "merchant.settings.updated": on_settings_updated,
    "order.utr_claimed": on_utr_claimed,
    **{t: (lambda svc, t=t: on_order(svc, t)) for t in ORDER_EVENTS},  # type: ignore[misc]
}
