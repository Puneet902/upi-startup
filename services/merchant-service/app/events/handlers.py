"""Consumed events (merchant spec §4). Each runs once per event (inbox) inside the event's tenant
transaction."""

import logging
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.repo import ops
from app.services import Services
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler

log = logging.getLogger(__name__)


def on_user_created(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        if event.payload.get("role") != "owner" or event.merchant_id is None:
            return  # invited members join an existing merchant
        if event.payload.get("merchant_id") != event.merchant_id:
            raise ValueError("user.created merchant_id does not match its envelope")
        name = event.payload.get("business_name")
        created = await ops.create_merchant_shell(
            db,
            svc,
            merchant_id=event.merchant_id,
            owner_user_id=str(event.payload["user_id"]),
            business_name=name if isinstance(name, str) and name.strip() else None,
        )
        if not created:
            log.info("merchant already exists", extra={"event_id": event.event_id})

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = {"user.created": on_user_created}
