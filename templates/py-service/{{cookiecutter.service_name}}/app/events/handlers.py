"""Event handlers. Each runs inside the inbox transaction under the event's tenant (RLS), so it runs
at most once per event and cannot touch another merchant's rows."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.repo import notes as repo
from directupi_common.clock import SystemClock
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope

CLOCK = SystemClock()


async def on_note_created(session: AsyncSession, event: EventEnvelope) -> None:
    """EXAMPLE consumer: records that the note's event was received."""
    if event.merchant_id is None:
        raise ValueError("note events are tenant events")
    note_id = event.payload.get("note_id")
    if not isinstance(note_id, str):
        raise ValueError("payload.note_id missing")
    ctx = TenantContext(event.merchant_id, event.livemode)
    await repo.record_receipt(session, ctx, note_id, event.event_id, CLOCK.now())
