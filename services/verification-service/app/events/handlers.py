"""Consumed events (spec §4). Each runs once per event (inbox) inside the event's tenant
transaction. Events arrive in any order: an order we do not know yet is retried by the consumer
(bounded redelivery, then the DLQ)."""

import logging
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OrderSnapshot, SimulationRequested, UtrClaimed
from app.repo import ops
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler

log = logging.getLogger(__name__)
ORDER_EVENTS = (
    "order.created",
    "order.awaiting",
    "order.confirming",
    "order.paid",
    "order.expired",
    "order.cancelled",
    "order.needs_attention",
    "order.late_payment",
)


class OrderNotKnownYetError(LookupError):
    """The order snapshot has not reached us; redelivery will retry."""


def _ctx(event: EventEnvelope) -> TenantContext:
    if event.merchant_id is None:
        raise ValueError("tenant event without merchant_id")
    return TenantContext(event.merchant_id, event.livemode)


def on_order_event(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        snap = OrderSnapshot.model_validate(event.payload)
        await ops.upsert_order(db, ctx, snap, event.occurred_at)
        if event.event_type == "order.awaiting":
            await ops.schedule_order_lookups(db, svc, ctx, snap)

    return handle


def on_simulation_requested(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if event.livemode:
            log.warning("simulation requested in live mode: ignored")
            return
        ctx = _ctx(event)
        request = SimulationRequested.model_validate(event.payload)
        if await ops.start_simulation(db, svc, ctx, request.order_id, request.scenario) is None:
            raise OrderNotKnownYetError

    return handle


def on_utr_claimed(svc: Services) -> Handler:
    """A typed UTR confirms nothing; it only buys one extra bounded lookup (attempt 4)."""

    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        claim = UtrClaimed.model_validate(event.payload)
        if await ops.get_order(db, ctx, claim.order_id) is None:
            raise OrderNotKnownYetError
        await ops.lookup_order(db, svc, ctx, claim.order_id, ops.CLAIM_ATTEMPT)

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = {
    **{t: on_order_event for t in ORDER_EVENTS},
    "order.simulation_requested": on_simulation_requested,
    "order.utr_claimed": on_utr_claimed,
}
