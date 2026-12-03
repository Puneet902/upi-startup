"""Writes shared by the API, the event handlers and the scheduled jobs. Every function runs inside
a tenant transaction (RLS bound to the merchant and mode); each state change is recorded in
`order_transitions` and published through the outbox in that same transaction."""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.states import Status, can, sources_of
from app.repo.tables import (
    active_payees,
    amount_slots,
    merchant_profiles,
    merchant_settings,
    order_transitions,
    orders,
    removed_payees,
)
from app.services import Services
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext
from directupi_common.outbox import add_event
from directupi_common.scheduler import cancel, schedule

log = logging.getLogger(__name__)

SLOT_GRACE = timedelta(minutes=30)  # a terminal order keeps its unique amount this long
MAX_OFFSET = 99
EVENT_FOR: dict[Status, str] = {
    Status.AWAITING: "order.awaiting",
    Status.CONFIRMING: "order.confirming",
    Status.PAID: "order.paid",
    Status.EXPIRED: "order.expired",
    Status.CANCELLED: "order.cancelled",
    Status.NEEDS_ATTENTION: "order.needs_attention",
}
SLOT_RELEASING = frozenset({Status.PAID, Status.EXPIRED, Status.CANCELLED})
_SLOT_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")


def snapshot(row: Any, event_type: str, previous: str | None) -> dict[str, Any]:  # noqa: ANN401
    """Event payload: the order snapshot (never the clear VPA) plus what the event type adds."""
    payload: dict[str, Any] = {
        "order_id": row.id,
        "tr": row.tr,
        "status": row.status,
        "previous_status": previous,
        "amount_paise": row.amount_paise,
        "payable_amount_paise": row.payable_amount_paise,
        "payee_vpa_hash": row.payee_vpa_hash,
        "created_at": to_wire(row.created_at),
        "expires_at": to_wire(row.expires_at),
        "reference": row.reference,
        "currency": row.currency,
    }
    if event_type == "order.paid":
        payload |= {
            "match_id": row.match_id,
            "utr": row.utr,
            "paid_at": to_wire(row.paid_at),
            "trust_tier": row.trust_tier,
            "payer_vpa_masked": row.payer_vpa_masked,
            "match_method": row.match_method,
        }
    elif event_type == "order.needs_attention":
        payload["reason"] = row.attention_reason
    return payload


async def _emit(
    db: AsyncSession,
    svc: Services,
    row: Any,  # noqa: ANN401 - Row
    event_type: str,
    previous: str | None,
    cause: str | None,
) -> None:
    await add_event(
        db,
        svc.event(
            event_type,
            snapshot(row, event_type, previous),
            merchant_id=row.merchant_id,
            livemode=row.livemode,
            causation_id=cause,
        ),
    )


async def _log_transition(
    db: AsyncSession,
    svc: Services,
    row: Any,  # noqa: ANN401 - Row
    frm: str | None,
    actor: str,
    cause: str | None,
) -> None:
    await db.execute(
        insert(order_transitions).values(
            order_id=row.id,
            merchant_id=row.merchant_id,
            livemode=row.livemode,
            from_status=frm,
            to_status=row.status,
            cause_event_id=cause,
            actor=actor,
            at=svc.clock.now(),
        )
    )


async def record_created(db: AsyncSession, svc: Services, row: Any, actor: str) -> None:  # noqa: ANN401
    """History row and `order.created` for a freshly inserted order."""
    await _log_transition(db, svc, row, None, actor, None)
    await _emit(db, svc, row, "order.created", None, None)


async def locked_order(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    order_id: str | None = None,
    tr: str | None = None,
    lock: bool = True,
) -> Any:  # noqa: ANN401 - Row
    """The tenant's order, row-locked (unless `lock` is off) so concurrent events for it queue
    up. None if absent."""
    stmt = select(orders).where(
        orders.c.merchant_id == ctx.merchant_id, orders.c.livemode == ctx.livemode
    )
    if order_id is not None:
        stmt = stmt.where(orders.c.id == order_id)
    if tr is not None:
        stmt = stmt.where(orders.c.tr == tr)
    return (await db.execute(stmt.with_for_update() if lock else stmt)).first()


async def transition(
    db: AsyncSession,
    svc: Services,
    order: Any,  # noqa: ANN401 - Row read under lock
    to: Status,
    *,
    actor: str,
    cause_event_id: str | None = None,
    values: dict[str, Any] | None = None,
    event_types: tuple[str, ...] | None = None,
) -> Any:  # noqa: ANN401
    """Move `order` to `to` with one conditional UPDATE (`status IN sources_of(to)`), a history row
    and the events, all in the caller's transaction. Returns the updated row, or None when
    nothing changed (not allowed from this state, or someone else got there first): a no-op
    transition records and emits nothing."""
    frm = Status(order.status)
    if not can(frm, to):
        return None
    now = svc.clock.now()
    row = (
        await db.execute(
            update(orders)
            .where(
                orders.c.id == order.id,
                orders.c.merchant_id == order.merchant_id,
                orders.c.livemode == order.livemode,
                orders.c.status.in_([s.value for s in sources_of(to)]),
            )
            .values(status=to.value, version=orders.c.version + 1, updated_at=now, **(values or {}))
            .returning(orders)
        )
    ).first()
    if row is None:
        return None
    await _log_transition(db, svc, row, frm.value, actor, cause_event_id)
    for event_type in event_types or (EVENT_FOR[to],):
        await _emit(db, svc, row, event_type, frm.value, cause_event_id)
    ctx = TenantContext(row.merchant_id, row.livemode)
    if to != Status.AWAITING:
        await cancel(db, "expire", row.id)
    if to in SLOT_RELEASING and row.payable_amount_paise != row.amount_paise:
        await schedule(db, "release_slot", ctx, row.id, now + SLOT_GRACE)
    return row


async def allocate_slot(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    order_id: str,
    base_paise: int,
) -> int | None:
    """Smallest free offset 1..99 for `base_paise` (unique-amount mode), or None if none is free.
    A payable amount is free only if no live slot of this merchant and mode already has it, so one
    credit amount names one order even across different base amounts. The advisory lock
    serialises allocation per merchant and mode; the unique indexes stay as the backstop."""
    await db.execute(_SLOT_LOCK, {"key": f"slots:{ctx.merchant_id}:{ctx.livemode}"})
    taken: set[int] = set(
        (
            await db.execute(
                select(amount_slots.c.payable_amount_paise).where(
                    amount_slots.c.merchant_id == ctx.merchant_id,
                    amount_slots.c.livemode == ctx.livemode,
                    amount_slots.c.payable_amount_paise.between(
                        base_paise + 1, base_paise + MAX_OFFSET
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    offset = next((o for o in range(1, MAX_OFFSET + 1) if base_paise + o not in taken), None)
    if offset is None:
        return None
    await db.execute(
        insert(amount_slots).values(
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            base_amount_paise=base_paise,
            offset_paise=offset,
            payable_amount_paise=base_paise + offset,
            order_id=order_id,
            created_at=svc.clock.now(),
        )
    )
    return offset


async def release_slot(db: AsyncSession, order_id: str) -> None:
    await db.execute(delete(amount_slots).where(amount_slots.c.order_id == order_id))


# --- projections of merchant-service events (an older snapshot never overwrites a newer one) ---


async def upsert_profile(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    display_name: str,
    mcc: str | None,
    status: str,
    version: int,
    at: datetime,
) -> None:
    stmt = pg_insert(merchant_profiles).values(
        merchant_id=ctx.merchant_id,
        livemode=ctx.livemode,
        display_name=display_name,
        mcc=mcc,
        status=status,
        version=version,
        updated_at=at,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["merchant_id", "livemode"],
            set_={
                "display_name": stmt.excluded.display_name,
                "mcc": stmt.excluded.mcc,
                "status": stmt.excluded.status,
                "version": stmt.excluded.version,
                "updated_at": stmt.excluded.updated_at,
            },
            where=merchant_profiles.c.version < stmt.excluded.version,
        )
    )


async def upsert_settings(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    order_expiry_seconds: int,
    max_order_paise: int,
    matching_mode: str,
    allowed_domains: list[str],
    version: int,
    at: datetime,
) -> None:
    stmt = pg_insert(merchant_settings).values(
        merchant_id=ctx.merchant_id,
        livemode=ctx.livemode,
        order_expiry_seconds=order_expiry_seconds,
        max_order_paise=max_order_paise,
        matching_mode=matching_mode,
        allowed_domains=allowed_domains,
        version=version,
        updated_at=at,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["merchant_id", "livemode"],
            set_={
                "order_expiry_seconds": stmt.excluded.order_expiry_seconds,
                "max_order_paise": stmt.excluded.max_order_paise,
                "matching_mode": stmt.excluded.matching_mode,
                "allowed_domains": stmt.excluded.allowed_domains,
                "version": stmt.excluded.version,
                "updated_at": stmt.excluded.updated_at,
            },
            where=merchant_settings.c.version < stmt.excluded.version,
        )
    )


async def activate_payee(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    payee_id: str,
    vpa: str,
    vpa_hash: str,
    vpa_masked: str,
    name: str,
    replaced_payee_id: str | None,
    at: datetime,
) -> bool:
    """Make `payee_id` the active payee unless it is stale: removed, or older than the one we hold
    (a late duplicate of an earlier activation). Returns whether the projection changed."""
    removed = (
        await db.execute(
            select(removed_payees.c.payee_id).where(
                removed_payees.c.merchant_id == ctx.merchant_id,
                removed_payees.c.livemode == ctx.livemode,
                removed_payees.c.payee_id == payee_id,
            )
        )
    ).first()
    if removed is not None:
        return False
    current = (
        await db.execute(
            select(active_payees.c.payee_id, active_payees.c.updated_at)
            .where(
                active_payees.c.merchant_id == ctx.merchant_id,
                active_payees.c.livemode == ctx.livemode,
            )
            .with_for_update()
        )
    ).first()
    if current is not None and not (
        at > current.updated_at or replaced_payee_id == current.payee_id
    ):
        return False
    values = {
        "payee_id": payee_id,
        "vpa_encrypted": svc.encrypt_active_vpa(payee_id, vpa),
        "vpa_hash": vpa_hash,
        "vpa_masked": vpa_masked,
        "name": name,
        "updated_at": at,
    }
    stmt = pg_insert(active_payees).values(
        merchant_id=ctx.merchant_id, livemode=ctx.livemode, **values
    )
    await db.execute(
        stmt.on_conflict_do_update(index_elements=["merchant_id", "livemode"], set_=values)
    )
    return True


async def remove_payee(
    db: AsyncSession, ctx: TenantContext, *, payee_id: str, at: datetime
) -> bool:
    """Remember the removal and clear the active payee if it is the removed one."""
    await db.execute(
        pg_insert(removed_payees)
        .values(
            merchant_id=ctx.merchant_id, livemode=ctx.livemode, payee_id=payee_id, removed_at=at
        )
        .on_conflict_do_nothing()
    )
    result = await db.execute(
        delete(active_payees)
        .where(
            active_payees.c.merchant_id == ctx.merchant_id,
            active_payees.c.livemode == ctx.livemode,
            active_payees.c.payee_id == payee_id,
        )
        .returning(active_payees.c.payee_id)
    )
    return result.first() is not None
