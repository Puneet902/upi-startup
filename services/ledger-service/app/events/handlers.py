"""Consumed events (ledger spec §2). One Subscription per event type; each runs once per event
(inbox) inside the event's tenant transaction and appends to the payment ledger, the audit log, or
both (`match.review_resolved` and `payee.*` are payment facts AND security facts)."""

import logging
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.chain import Kind
from app.domain.minimise import AUDIT_TYPES, LEDGER_TYPES, SUBSCRIBED, minimise
from app.repo.chain import append
from app.services import Services
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler

log = logging.getLogger(__name__)


def record(svc: Services, event_type: str) -> Handler:
    to_ledger = event_type in LEDGER_TYPES
    to_audit = event_type in AUDIT_TYPES

    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        kept = minimise(event)
        recorded_at = svc.clock.now()
        # Fixed order (ledger, then audit) so two transactions can never lock them crosswise.
        targets: list[tuple[Kind, bool]] = [("ledger", to_ledger), ("audit", to_audit)]
        for kind, wanted in targets:
            if not wanted:
                continue
            appended = await append(
                db,
                kind=kind,
                merchant_id=event.merchant_id,
                livemode=event.livemode,
                entry_type=event.event_type,
                ref_id=kept.ref_id,
                source_event_id=event.event_id,
                full_payload=event.payload,
                minimised=kept.payload,
                occurred_at=event.occurred_at,
                recorded_at=recorded_at,
            )
            if appended is None:
                log.info("event already recorded", extra={"event_id": event.event_id})

    return handle


def _factory(event_type: str) -> Callable[[Services], Handler]:
    return lambda svc: record(svc, event_type)


HANDLERS: dict[str, Callable[[Services], Handler]] = {t: _factory(t) for t in SUBSCRIBED}
