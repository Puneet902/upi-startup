"""Consumed events (webhook spec §3): internal order/match/adapter events become public events and
fan out to the merchant's endpoints. Each runs once per event (inbox) inside the event's tenant
transaction."""

import logging
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.translate import TRANSLATORS, public_event
from app.repo import ops
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler

log = logging.getLogger(__name__)


def on_public_event(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if event.merchant_id is None:
            log.warning("event without merchant ignored", extra={"event_id": event.event_id})
            return
        public = public_event(event)
        if public is None:
            return
        ctx = TenantContext(event.merchant_id, event.livemode)
        await ops.ingest_public_event(db, svc, ctx, public)

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = dict.fromkeys(TRANSLATORS, on_public_event)
