"""Consumed events (order spec §3). Each runs once per event (inbox) inside the event's tenant
transaction. Handlers tolerate unknown fields; a malformed payload raises, so the consumer retries
and then dead-letters it. A fact about an order that cannot apply (unknown order, already paid by
another match) is logged and dropped without a transition."""

import logging
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import states
from app.domain.states import Status
from app.repo import ops
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler

log = logging.getLogger(__name__)
TrustTier = Literal["bank_verified", "provider_verified", "device_observed", "simulated"]
Reason = Literal[
    "unmatched_credit",
    "ambiguous",
    "amount_mismatch",
    "late_payment",
    "duplicate_credit",
    "needs_approval",
    "security_review",
    "cancelled_but_paid",
    "conflict",
]


class _In(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ProfileIn(_In):
    display_name: str
    mcc: str | None
    status: str
    version: int


class SettingsIn(_In):
    order_expiry_seconds: int
    max_order_paise: int
    matching_mode: Literal["reference", "unique_amount"]
    allowed_domains: list[str]
    version: int


class PayeeActivatedIn(_In):
    payee_id: str
    vpa_encrypted: str
    vpa_hash: str
    vpa_masked: str
    name: str
    replaced_payee_id: str | None = None


class PayeeRemovedIn(_In):
    payee_id: str
    was_active: bool = False


class MatchConfirmedIn(_In):
    match_id: str
    order_id: str
    utr: str
    trust_tier: TrustTier
    method: Literal["reference", "unique_amount", "manual"]
    payer_vpa_masked: str | None


class ReviewRequiredIn(_In):
    reason: Reason
    order_id: str | None


class ReviewResolvedIn(_In):
    order_id: str | None
    outcome: Literal["paid", "expired", "cancelled", "none"]
    match_id: str | None = None
    utr: str | None = None
    trust_tier: TrustTier | None = None
    payer_vpa_masked: str | None = None


class CreditObservedIn(_In):
    lookup_confirmed: bool
    reference_tr: str | None


def _ctx(event: EventEnvelope) -> TenantContext:
    if event.merchant_id is None:
        raise ValueError(f"{event.event_type} must carry a merchant_id")
    return TenantContext(event.merchant_id, event.livemode)


def _actor(event: EventEnvelope) -> str:
    return f"event:{event.event_type}"


def on_profile(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        p = ProfileIn.model_validate(event.payload)
        await ops.upsert_profile(
            db,
            _ctx(event),
            display_name=p.display_name,
            mcc=p.mcc,
            status=p.status,
            version=p.version,
            at=event.occurred_at,
        )

    return handle


def on_settings(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        s = SettingsIn.model_validate(event.payload)
        await ops.upsert_settings(
            db,
            _ctx(event),
            order_expiry_seconds=s.order_expiry_seconds,
            max_order_paise=s.max_order_paise,
            matching_mode=s.matching_mode,
            allowed_domains=s.allowed_domains,
            version=s.version,
            at=event.occurred_at,
        )

    return handle


def on_payee_activated(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        p = PayeeActivatedIn.model_validate(event.payload)
        vpa = svc.vpa_from_event(p.payee_id, p.vpa_encrypted)
        changed = await ops.activate_payee(
            db,
            svc,
            _ctx(event),
            payee_id=p.payee_id,
            vpa=vpa,
            vpa_hash=p.vpa_hash,
            vpa_masked=p.vpa_masked,
            name=p.name,
            replaced_payee_id=p.replaced_payee_id,
            at=event.occurred_at,
        )
        if not changed:
            log.info("stale payee.activated ignored", extra={"event_id": event.event_id})

    return handle


def on_payee_removed(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        p = PayeeRemovedIn.model_validate(event.payload)
        await ops.remove_payee(db, _ctx(event), payee_id=p.payee_id, at=event.occurred_at)

    return handle


async def _paid(
    db: AsyncSession,
    svc: Services,
    order: Any,  # noqa: ANN401 - Row
    event: EventEnvelope,
    values: dict[str, Any],
) -> None:
    await ops.transition(
        db,
        svc,
        order,
        Status.PAID,
        actor=_actor(event),
        cause_event_id=event.event_id,
        values={**values, "paid_at": event.occurred_at},
    )


def on_match_confirmed(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        m = MatchConfirmedIn.model_validate(event.payload)
        order = await ops.locked_order(db, _ctx(event), order_id=m.order_id)
        if order is None:
            log.warning("match.confirmed for an unknown order", extra={"event_id": event.event_id})
            return
        if order.status == Status.PAID and order.match_id != m.match_id:
            log.error(
                "order already paid by a different match",
                extra={"event_id": event.event_id, "order_id": order.id},
            )
            return
        decision = states.on_match_confirmed(Status(order.status))
        if decision is None:
            return  # duplicate delivery, or a human decides
        target, reason = decision
        if target == Status.PAID:
            await _paid(
                db,
                svc,
                order,
                event,
                {
                    "match_id": m.match_id,
                    "utr": m.utr,
                    "trust_tier": m.trust_tier,
                    "match_method": m.method,
                    "payer_vpa_masked": m.payer_vpa_masked,
                },
            )
            return
        events = (
            ("order.needs_attention", "order.late_payment")
            if reason == "late_payment"
            else ("order.needs_attention",)
        )
        await ops.transition(
            db,
            svc,
            order,
            target,
            actor=_actor(event),
            cause_event_id=event.event_id,
            values={"attention_reason": reason},
            event_types=events,
        )

    return handle


def on_review_required(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        r = ReviewRequiredIn.model_validate(event.payload)
        if r.order_id is None:
            return  # an unmatched credit: nothing to flag on an order
        if r.reason == "duplicate_credit":
            # A second credit never says anything against the order: the first one confirms it (or a
            # human decides via its own case). Events of different types are consumed independently,
            # so this one can overtake `match.confirmed`; flagging then would block paid for good.
            return
        order = await ops.locked_order(db, _ctx(event), order_id=r.order_id)
        if order is None:
            log.warning("review for an unknown order", extra={"event_id": event.event_id})
            return
        target = states.on_review_required(Status(order.status))
        if target is None:
            return
        await ops.transition(
            db,
            svc,
            order,
            target,
            actor=_actor(event),
            cause_event_id=event.event_id,
            values={"attention_reason": r.reason},
        )

    return handle


def on_review_resolved(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        r = ReviewResolvedIn.model_validate(event.payload)
        if r.order_id is None:
            return
        order = await ops.locked_order(db, _ctx(event), order_id=r.order_id)
        if order is None:
            log.warning("resolution for an unknown order", extra={"event_id": event.event_id})
            return
        target = states.on_review_resolved(Status(order.status), r.outcome)
        if target is None:
            return
        if target == Status.PAID:
            if r.match_id is None or r.utr is None or r.trust_tier is None:
                # Never mark paid without its evidence: stays in needs_attention, loudly.
                log.error(
                    "paid resolution without match evidence",
                    extra={"event_id": event.event_id, "order_id": order.id},
                )
                return
            await _paid(
                db,
                svc,
                order,
                event,
                {
                    "match_id": r.match_id,
                    "utr": r.utr,
                    "trust_tier": r.trust_tier,
                    "match_method": "manual",
                    "payer_vpa_masked": r.payer_vpa_masked,
                },
            )
            return
        await ops.transition(
            db, svc, order, target, actor=_actor(event), cause_event_id=event.event_id
        )

    return handle


def on_credit_observed(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        c = CreditObservedIn.model_validate(event.payload)
        if c.lookup_confirmed or c.reference_tr is None:
            return  # confirmed credits are matching's business; no reference, no order
        order = await ops.locked_order(db, _ctx(event), tr=c.reference_tr)
        if order is None:
            return
        target = states.on_unconfirmed_credit(Status(order.status))
        if target is None:
            return
        await ops.transition(
            db, svc, order, target, actor=_actor(event), cause_event_id=event.event_id
        )

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = {
    "merchant.created": on_profile,
    "merchant.updated": on_profile,
    "merchant.settings.updated": on_settings,
    "payee.activated": on_payee_activated,
    "payee.removed": on_payee_removed,
    "match.confirmed": on_match_confirmed,
    "match.review_required": on_review_required,
    "match.review_resolved": on_review_resolved,
    "credit.observed": on_credit_observed,
}
