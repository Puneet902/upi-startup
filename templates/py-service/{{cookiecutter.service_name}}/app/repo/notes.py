"""EXAMPLE queries. Every query runs inside a tenant_session and also filters by tenant explicitly
(CLAUDE.md invariant 6: application filter + RLS)."""

from datetime import datetime
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.repo.tables import note_receipts, notes
from directupi_common.db import TenantContext


async def insert_note(
    session: AsyncSession, ctx: TenantContext, note_id: str, text: str, now: datetime
) -> None:
    await session.execute(
        insert(notes).values(
            id=note_id,
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            text=text,
            created_at=now,
        )
    )


async def get_note(
    session: AsyncSession, ctx: TenantContext, note_id: str
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(notes.c.id, notes.c.text, notes.c.created_at).where(
                notes.c.id == note_id,
                notes.c.merchant_id == ctx.merchant_id,
                notes.c.livemode == ctx.livemode,
            )
        )
    ).first()
    return dict(row._mapping) if row else None


async def record_receipt(
    session: AsyncSession, ctx: TenantContext, note_id: str, event_id: str, now: datetime
) -> None:
    await session.execute(
        pg_insert(note_receipts)
        .values(
            note_id=note_id,
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            event_id=event_id,
            received_at=now,
        )
        .on_conflict_do_nothing(index_elements=["note_id"])
    )


async def get_receipt(session: AsyncSession, ctx: TenantContext, note_id: str) -> str | None:
    return (
        await session.execute(
            select(note_receipts.c.event_id).where(
                note_receipts.c.note_id == note_id,
                note_receipts.c.merchant_id == ctx.merchant_id,
                note_receipts.c.livemode == ctx.livemode,
            )
        )
    ).scalar_one_or_none()
