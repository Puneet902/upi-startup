"""Inbox dedupe (ADR-0004): process each event's effects exactly once despite at-least-once
delivery.

The inbox row and the handler's writes commit in one transaction. If the handler fails, both roll
back and redelivery runs the handler again; if the event was already processed, it is skipped.
"""

from collections.abc import Awaitable, Callable

from sqlalchemy import Text, column, table
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.types import DateTime

from directupi_common.clock import Clock, SystemClock
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.events import EventEnvelope

INBOX = table("inbox", column("event_id", Text), column("received_at", DateTime(timezone=True)))

Handler = Callable[[AsyncSession, EventEnvelope], Awaitable[None]]


async def claim(session: AsyncSession, event_id: str, clock: Clock) -> bool:
    """True if this transaction is the first to see `event_id`. Blocks while another uncommitted
    claim exists."""
    stmt = (
        insert(INBOX)
        .values(event_id=event_id, received_at=clock.now())
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(INBOX.c.event_id)
    )
    return (await session.execute(stmt)).first() is not None


async def process_once(
    factory: async_sessionmaker[AsyncSession],
    event: EventEnvelope,
    handler: Handler,
    *,
    clock: Clock | None = None,
) -> bool:
    """Run `handler` for `event` unless already processed. Returns False for a duplicate.

    Tenant events run under that tenant's RLS context, so a handler cannot touch another merchant's
    rows.
    """
    clk = clock or SystemClock()
    if event.merchant_id is not None:
        scope = tenant_session(factory, TenantContext(event.merchant_id, event.livemode))
    else:
        scope = worker_session(factory)
    async with scope as session:
        if not await claim(session, event.event_id, clk):
            return False
        await handler(session, event)
        return True
