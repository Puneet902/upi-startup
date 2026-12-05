"""Projections of other services' data (credits, orders, caps) and the UTR claim log. Every function
runs inside a tenant transaction (RLS bound to merchant + mode) AFTER `lock_tenant`, so the
read-modify-write below cannot interleave with another delivery for the same merchant and mode."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import exists, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rules import Caps, Credit, OrderView
from app.events.schemas import CreditObserved, OrderSnapshot, SettingsUpdated, UtrClaimed
from app.repo.tables import (
    attention_cases,
    credits_view,
    matches,
    merchant_caps,
    orders_view,
    utr_claims,
)
from directupi_common.events import EventEnvelope

# One lock per (merchant, mode), held to the end of the transaction. Every writer that can create a
# match or a case takes it first; it is what makes "one order, one UTR, one confirmation" hold under
# concurrent deliveries, with the UNIQUE constraints as the second line.
_LOCK = text(
    "SELECT pg_advisory_xact_lock(hashtextextended("
    "current_setting('app.merchant_id', true) || ':' || current_setting('app.livemode', true), 0))"
)
OPEN_STATUSES = ("created", "awaiting_payment", "confirming")


async def lock_tenant(db: AsyncSession) -> None:
    await db.execute(_LOCK)


@dataclass(frozen=True)
class CreditUpsert:
    row: Any  # the credits_view row after the upsert
    raised: frozenset[str]  # flags that went false -> true on this event


def to_credit(row: Any) -> Credit:  # noqa: ANN401 - Row
    return Credit(
        credit_id=row.credit_id,
        merchant_id=row.merchant_id,
        livemode=row.livemode,
        trust_tier=row.trust_tier,
        utr=row.utr,
        amount_paise=row.amount_paise,
        reference_tr=row.reference_tr,
        credited_at=row.credited_at,
        observed_at=row.observed_at,
        lookup_confirmed=row.lookup_confirmed,
        payee_mismatch=row.payee_mismatch,
        conflict=row.conflict,
    )


async def get_credit(db: AsyncSession, credit_id: str) -> Any:  # noqa: ANN401 - Row
    return (
        await db.execute(select(credits_view).where(credits_view.c.credit_id == credit_id))
    ).first()


async def upsert_credit(
    db: AsyncSession, event: EventEnvelope, p: CreditObserved, *, now: datetime
) -> CreditUpsert:
    if event.merchant_id is None:  # handlers skip merchant-less events; never write one untenanted
        raise ValueError("tenant event without merchant_id")
    existing = await get_credit(db, p.credit_id)
    if existing is None:
        await db.execute(
            insert(credits_view).values(
                credit_id=p.credit_id,
                merchant_id=event.merchant_id,
                livemode=event.livemode,
                connection_id=p.connection_id,
                adapter=p.adapter,
                trust_tier=p.trust_tier,
                utr=p.utr,
                amount_paise=p.amount_paise,
                payee_vpa_hash=p.payee_vpa_hash,
                payee_vpa_masked=p.payee_vpa_masked,
                payer_vpa_masked=p.payer_vpa_masked,
                reference_tr=p.reference_tr,
                credited_at=p.credited_at,
                observed_at=p.observed_at,
                source_event_id=p.source_event_id,
                lookup_confirmed=p.lookup_confirmed,
                payee_mismatch=p.payee_mismatch,
                conflict=p.conflict,
                first_seen_at=now,
                updated_at=now,
            )
        )
        # A payer's claim that predates the credit now has its credit.
        await db.execute(
            update(utr_claims)
            .where(
                utr_claims.c.merchant_id == event.merchant_id,
                utr_claims.c.livemode == event.livemode,
                utr_claims.c.utr == p.utr,
            )
            .values(outcome="found_credit")
        )
        return CreditUpsert(await get_credit(db, p.credit_id), frozenset())
    # Amount, UTR, reference and tier never change for a credit; a later event that disagrees
    # means the sources disagree, which is a conflict (never silently take the new value).
    disagrees = (
        p.amount_paise != existing.amount_paise
        or p.utr != existing.utr
        or p.reference_tr != existing.reference_tr
        or p.trust_tier != existing.trust_tier
    )
    flags = {
        "lookup_confirmed": existing.lookup_confirmed or p.lookup_confirmed,
        "payee_mismatch": existing.payee_mismatch or p.payee_mismatch,
        "conflict": existing.conflict or p.conflict or disagrees,
    }
    raised = frozenset(k for k, v in flags.items() if v and not getattr(existing, k))
    if raised:
        await db.execute(
            update(credits_view)
            .where(credits_view.c.credit_id == p.credit_id)
            .values(**flags, updated_at=now)
        )
    return CreditUpsert(await get_credit(db, p.credit_id), raised)


async def upsert_order(db: AsyncSession, event: EventEnvelope, p: OrderSnapshot) -> bool:
    """Keep the newest snapshot. True when this event was applied (not older than what we have)."""
    if event.merchant_id is None:  # handlers skip merchant-less events; never write one untenanted
        raise ValueError("tenant event without merchant_id")
    values = {
        "order_id": p.order_id,
        "merchant_id": event.merchant_id,
        "livemode": event.livemode,
        "tr": p.tr,
        "status": p.status,
        "amount_paise": p.amount_paise,
        "payable_amount_paise": p.payable_amount_paise,
        "payee_vpa_hash": p.payee_vpa_hash,
        "created_at": p.created_at,
        "expires_at": p.expires_at,
        "as_of": event.occurred_at,
    }
    ins = pg_insert(orders_view).values(**values)
    stmt = ins.on_conflict_do_update(
        index_elements=["order_id"],
        set_={k: v for k, v in values.items() if k not in ("order_id", "merchant_id", "livemode")},
        where=orders_view.c.as_of <= event.occurred_at,
    ).returning(orders_view.c.order_id)
    return (await db.execute(stmt)).first() is not None


async def get_order(db: AsyncSession, order_id: str) -> Any:  # noqa: ANN401 - Row
    return (await db.execute(select(orders_view).where(orders_view.c.order_id == order_id))).first()


async def upsert_caps(
    db: AsyncSession, event: EventEnvelope, p: SettingsUpdated, *, now: datetime
) -> bool:
    if event.merchant_id is None:  # handlers skip merchant-less events; never write one untenanted
        raise ValueError("tenant event without merchant_id")
    values = {
        "merchant_id": event.merchant_id,
        "livemode": event.livemode,
        "auto_confirm_cap_paise": p.auto_confirm_cap_paise,
        "device_cap_paise": p.device_cap_paise,
        "version": p.version,
        "updated_at": now,
    }
    ins = pg_insert(merchant_caps).values(**values)
    stmt = ins.on_conflict_do_update(
        index_elements=["merchant_id", "livemode"],
        set_={k: v for k, v in values.items() if k not in ("merchant_id", "livemode")},
        where=merchant_caps.c.version < p.version,
    ).returning(merchant_caps.c.version)
    return (await db.execute(stmt)).first() is not None


async def load_caps(db: AsyncSession) -> Caps:
    row = (await db.execute(select(merchant_caps))).first()  # RLS: this tenant and mode only
    if row is None:
        return Caps()
    return Caps(auto_confirm_paise=row.auto_confirm_cap_paise, device_paise=row.device_cap_paise)


async def candidate_orders(db: AsyncSession, credit: Credit) -> list[OrderView]:
    """The orders `decide` may consider for this credit: by reference when it carries one, else
    open orders payable for exactly its amount. `matched` says a match already exists."""
    matched = exists().where(matches.c.order_id == orders_view.c.order_id).label("matched")
    stmt = select(orders_view, matched).where(
        orders_view.c.merchant_id == credit.merchant_id,
        orders_view.c.livemode == credit.livemode,
    )
    if credit.reference_tr is not None:
        stmt = stmt.where(orders_view.c.tr == credit.reference_tr)
    else:
        stmt = stmt.where(
            orders_view.c.status.in_(OPEN_STATUSES),
            orders_view.c.payable_amount_paise == credit.amount_paise,
        )
    rows = (await db.execute(stmt.order_by(orders_view.c.order_id))).all()
    return [
        OrderView(
            order_id=r.order_id,
            merchant_id=r.merchant_id,
            livemode=r.livemode,
            tr=r.tr,
            payable_amount_paise=r.payable_amount_paise,
            created_at=r.created_at,
            expires_at=r.expires_at,
            status=r.status,
            matched=bool(r.matched),
        )
        for r in rows
    ]


async def record_claim(
    db: AsyncSession, event: EventEnvelope, p: UtrClaimed, *, now: datetime
) -> bool:
    """Log the claim; True when new. It never confirms anything."""
    if event.merchant_id is None:  # handlers skip merchant-less events; never write one untenanted
        raise ValueError("tenant event without merchant_id")
    found = await db.scalar(
        select(
            exists().where(
                credits_view.c.merchant_id == event.merchant_id,
                credits_view.c.livemode == event.livemode,
                credits_view.c.utr == p.utr,
            )
        )
    )
    stmt = (
        pg_insert(utr_claims)
        .values(
            id=p.claim_id,
            merchant_id=event.merchant_id,
            livemode=event.livemode,
            order_id=p.order_id,
            utr=p.utr,
            created_at=now,
            outcome="found_credit" if found else "no_credit_yet",
        )
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(utr_claims.c.id)
    )
    return (await db.execute(stmt)).first() is not None


async def credits_with_utr(db: AsyncSession, utr: str) -> list[str]:
    rows = await db.execute(
        select(credits_view.c.credit_id).where(credits_view.c.utr == utr).order_by("credit_id")
    )
    return [r[0] for r in rows]


async def waiting_credits_for(db: AsyncSession, order: OrderSnapshot) -> list[str]:
    """Credits with no match and no case yet that this order could belong to: same reference, or
    (no reference) same amount as the order's payable amount."""
    undecided = ~exists().where(matches.c.credit_id == credits_view.c.credit_id)
    no_case = ~exists().where(attention_cases.c.credit_id == credits_view.c.credit_id)
    rows = await db.execute(
        select(credits_view.c.credit_id)
        .where(
            undecided,
            no_case,
            (credits_view.c.reference_tr == order.tr)
            | (
                credits_view.c.reference_tr.is_(None)
                & (credits_view.c.amount_paise == order.payable_amount_paise)
            ),
        )
        .order_by(credits_view.c.credit_id)
    )
    return [r[0] for r in rows]
