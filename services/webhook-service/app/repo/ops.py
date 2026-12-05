"""Writes shared by the API, the event handlers and the delivery loop. Every function runs inside a
tenant transaction (RLS bound to the merchant and mode)."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rules import EVENT_RETENTION_DAYS
from app.repo.tables import deliveries, delivery_queue, endpoints, events
from app.services import Services
from directupi_common.db import TenantContext

_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")


async def lock_tenant(db: AsyncSession, ctx: TenantContext, name: str) -> None:
    """Serialise a check-then-insert (e.g. the endpoint cap) per merchant and mode."""
    await db.execute(_LOCK, {"key": f"{name}:{ctx.merchant_id}:{ctx.livemode}"})


async def enqueue(
    db: AsyncSession, ctx: TenantContext, delivery_id: str, endpoint_id: str, due_at: datetime
) -> None:
    stmt = pg_insert(delivery_queue).values(
        delivery_id=delivery_id,
        merchant_id=ctx.merchant_id,
        livemode=ctx.livemode,
        endpoint_id=endpoint_id,
        due_at=due_at,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["delivery_id"],
            set_={"due_at": stmt.excluded.due_at, "lease_until": None},
        )
    )


async def add_delivery(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    endpoint_id: str,
    event_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> str | None:
    """One pending delivery, due now. None if this endpoint already has one for the event."""
    now = svc.clock.now()
    delivery_id = svc.ids.new("whd")
    inserted = (
        await db.execute(
            pg_insert(deliveries)
            .values(
                id=delivery_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                endpoint_id=endpoint_id,
                event_id=event_id,
                event_type=event_type,
                attempt=0,
                status="pending",
                next_attempt_at=now,
                payload=payload,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(constraint="deliveries_endpoint_event")
            .returning(deliveries.c.id)
        )
    ).first()
    if inserted is None:
        return None
    await enqueue(db, ctx, delivery_id, endpoint_id, now)
    return delivery_id


async def ingest_public_event(
    db: AsyncSession, svc: Services, ctx: TenantContext, envelope: dict[str, Any]
) -> bool:
    """Store a public event and fan it out to the matching enabled endpoints. Idempotent on the
    event id: a redelivered internal event changes nothing. Also drops this tenant's events and
    finished deliveries past the 30-day retention (cheap, indexed; keeps cleanup tenant-scoped)."""
    now = svc.clock.now()
    event_type = str(envelope["type"])
    stored = (
        await db.execute(
            pg_insert(events)
            .values(
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                id=envelope["id"],
                type=event_type,
                envelope=envelope,
                stored_at=now,
            )
            .on_conflict_do_nothing(index_elements=["merchant_id", "livemode", "id"])
            .returning(events.c.id)
        )
    ).first()
    if stored is None:
        return False
    cutoff = now - timedelta(days=EVENT_RETENTION_DAYS)
    await db.execute(
        delete(events).where(
            events.c.merchant_id == ctx.merchant_id,
            events.c.livemode == ctx.livemode,
            events.c.stored_at < cutoff,
        )
    )
    old = await db.execute(
        delete(deliveries)
        .where(
            deliveries.c.merchant_id == ctx.merchant_id,
            deliveries.c.livemode == ctx.livemode,
            deliveries.c.status.in_(("succeeded", "failed")),
            deliveries.c.updated_at < cutoff,
        )
        .returning(deliveries.c.id)
    )
    for row in old.all():
        await db.execute(delete(delivery_queue).where(delivery_queue.c.delivery_id == row.id))
    matching = (
        await db.execute(
            select(endpoints.c.id).where(
                endpoints.c.merchant_id == ctx.merchant_id,
                endpoints.c.livemode == ctx.livemode,
                endpoints.c.status == "enabled",
                (endpoints.c.enabled_events.contains(["*"]))
                | (endpoints.c.enabled_events.contains([event_type])),
            )
        )
    ).all()
    for row in matching:
        await add_delivery(
            db, svc, ctx, endpoint_id=row.id, event_id=str(envelope["id"]), event_type=event_type
        )
    return True


async def count_endpoints(db: AsyncSession, ctx: TenantContext) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(endpoints)
                .where(
                    endpoints.c.merchant_id == ctx.merchant_id, endpoints.c.livemode == ctx.livemode
                )
            )
        ).scalar_one()
    )
