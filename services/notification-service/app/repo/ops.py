"""Tenant-scoped writes shared by event handlers and jobs. Callers pass a session opened with
`tenant_session`, so RLS applies; every query also filters by merchant (CLAUDE.md invariant 6)."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.render import TEMPLATE_CATEGORIES
from app.repo.tables import batch_items, intents
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.scheduler import schedule

EXPAND = "expand_intent"
SEND = "send_notification"
FLUSH = "flush_batch"
ADAPTER = "adapter_alert"
ATTENTION_WINDOW = timedelta(minutes=5)
WEBHOOK_WINDOW = timedelta(hours=1)
ADAPTER_GRACE = timedelta(minutes=5)
MAX_ENDPOINT_ID = 64


def mode(livemode: bool) -> str:
    return "live" if livemode else "test"


async def add_intent(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    template: str,
    dedupe_key: str,
    roles: Sequence[str],
    variables: dict[str, Any],
) -> bool:
    """Queue a notification for `roles` of the merchant. False if `dedupe_key` was already used
    (the same source event or batch window never produces a second email)."""
    category = TEMPLATE_CATEGORIES[template]
    intent_id = svc.ids.new("nti")
    inserted = (
        await db.execute(
            insert(intents)
            .values(
                id=intent_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                category=category,
                template=template,
                dedupe_key=dedupe_key,
                roles=list(roles),
                variables=variables,
                status="queued",
                created_at=svc.clock.now(),
            )
            .on_conflict_do_nothing(index_elements=["dedupe_key"])
            .returning(intents.c.id)
        )
    ).first()
    if inserted is None:
        return False
    await schedule(db, EXPAND, ctx, intent_id, svc.clock.now())
    return True


def batch_ref(ctx: TenantContext, batch_key: str) -> str:
    return f"{ctx.merchant_id}:{mode(ctx.livemode)}:{batch_key}"


async def add_batch_item(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    batch_key: str,
    event_id: str,
    item: dict[str, Any],
    window: timedelta,
) -> None:
    """Add an event to its open batch and make sure a flush job exists at window-end. The window
    starts at the oldest unflushed item, so one digest per key per window."""
    now = svc.clock.now()
    await db.execute(
        insert(batch_items)
        .values(
            id=svc.ids.new("nbi"),
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            batch_key=batch_key,
            event_id=event_id,
            item=item,
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
    )
    oldest: datetime = (
        await db.execute(
            select(batch_items.c.created_at)
            .where(
                batch_items.c.merchant_id == ctx.merchant_id,
                batch_items.c.livemode == ctx.livemode,
                batch_items.c.batch_key == batch_key,
                batch_items.c.flushed_at.is_(None),
            )
            .order_by(batch_items.c.created_at)
            .limit(1)
        )
    ).scalar_one()
    await schedule(db, FLUSH, ctx, batch_ref(ctx, batch_key), oldest + window)


async def mark_flushed(db: AsyncSession, ids: list[str], when: datetime) -> None:
    await db.execute(update(batch_items).where(batch_items.c.id.in_(ids)).values(flushed_at=when))
