"""Database operations shared by the callback pipeline, scheduled jobs, event handlers and the API.
Every function runs inside a tenant transaction (RLS bound to the merchant + mode) and filters by
merchant_id/livemode again; every state change is published through the outbox in the same
transaction."""

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.base import (
    AdapterConnection,
    AdapterUnavailableError,
    ConfirmationAdapter,
    CreditObservation,
    LookupQuery,
)
from app.adapters.simulator import encode, ledger_body
from app.domain.rules import (
    OTHER_PAYEE_VPA,
    PAYER_MASKED,
    SIM_ADAPTER,
    OrderFacts,
    Scenario,
    plan_payments,
)
from app.events.models import OrderSnapshot
from app.repo.tables import adapter_health, credits, lookups_done, orders_view, sim_payments
from app.services import Services
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext
from directupi_common.outbox import add_event
from directupi_common.scheduler import schedule

log = logging.getLogger(__name__)

KIND_ORDER_LOOKUP = "order_lookup"
KIND_CREDIT_LOOKUP = "credit_lookup"
KIND_SIM_CALLBACK = "sim_callback"
KIND_ADAPTER_RECOVER = "adapter_recover"
LOOKUPABLE = ("awaiting_payment", "confirming")
CLAIM_ATTEMPT = 4  # attempts 1..3 are scheduled; 4 is the one extra a UTR claim may trigger


class CreditResult(StrEnum):
    CREATED = "created"
    EXISTING = "existing"


@dataclass(frozen=True)
class Provider:
    adapter: ConfirmationAdapter
    conn: AdapterConnection


async def current_ctx(db: AsyncSession) -> TenantContext:
    """The tenant this transaction is bound to (set by tenant_session)."""
    row = (
        await db.execute(
            text(
                "SELECT current_setting('app.merchant_id', true), "
                "current_setting('app.livemode', true)"
            )
        )
    ).one()
    return TenantContext(str(row[0]), row[1] == "true")


def provider_for(svc: Services, ctx: TenantContext) -> Provider | None:
    """The confirmation source for this merchant and mode; None = there is none (fail closed)."""
    adapter = svc.adapters.get(SIM_ADAPTER, ctx.livemode)
    if adapter is None:
        return None
    return Provider(adapter, svc.adapters.simulator_connection(ctx.merchant_id))


# --- orders projection ---


async def upsert_order(
    db: AsyncSession, ctx: TenantContext, snap: OrderSnapshot, as_of: datetime
) -> None:
    """Newer (or equal-time) snapshots win; an older one never overwrites a newer one."""
    values = {
        "tr": snap.tr,
        "status": snap.status,
        "payable_amount_paise": snap.payable_amount_paise,
        "payee_vpa_hash": snap.payee_vpa_hash,
        "created_at": snap.created_at,
        "expires_at": snap.expires_at,
        "as_of": as_of,
    }
    stmt = pg_insert(orders_view).values(
        order_id=snap.order_id, merchant_id=ctx.merchant_id, livemode=ctx.livemode, **values
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["order_id"],
            set_=values,
            where=(orders_view.c.as_of <= stmt.excluded.as_of)
            & (orders_view.c.merchant_id == ctx.merchant_id)
            & (orders_view.c.livemode == ctx.livemode),
        )
    )


async def get_order(db: AsyncSession, ctx: TenantContext, order_id: str) -> Any:  # noqa: ANN401
    return (
        await db.execute(
            select(orders_view).where(
                orders_view.c.order_id == order_id,
                orders_view.c.merchant_id == ctx.merchant_id,
                orders_view.c.livemode == ctx.livemode,
            )
        )
    ).first()


async def schedule_order_lookups(
    db: AsyncSession, svc: Services, ctx: TenantContext, snap: OrderSnapshot
) -> None:
    if provider_for(svc, ctx) is None:
        return
    for attempt, offset in enumerate(svc.timings.lookup_offsets, start=1):
        await schedule(
            db, KIND_ORDER_LOOKUP, ctx, f"{snap.order_id}:{attempt}", snap.created_at + offset
        )


# --- credits ---


def _credit_payload(row: Any) -> dict[str, object]:  # noqa: ANN401 - Row
    return {
        "credit_id": row.id,
        "connection_id": row.connection_id,
        "adapter": row.adapter,
        "trust_tier": row.trust_tier,
        "utr": row.utr,
        "amount_paise": row.amount_paise,
        "payee_vpa_hash": row.payee_vpa_hash,
        "payee_vpa_masked": row.payee_vpa_masked,
        "payer_vpa_masked": row.payer_vpa_masked,
        "reference_tr": row.reference_tr,
        "credited_at": to_wire(row.credited_at),
        "observed_at": to_wire(row.observed_at),
        "source_event_id": row.source_event_id,
        "lookup_confirmed": row.lookup_confirmed,
        "payee_mismatch": row.payee_mismatch,
        "conflict": row.conflict,
    }


async def _get_credit(db: AsyncSession, ctx: TenantContext, **where: Any) -> Any:  # noqa: ANN401
    stmt = select(credits).where(
        credits.c.merchant_id == ctx.merchant_id, credits.c.livemode == ctx.livemode
    )
    for column, value in where.items():
        stmt = stmt.where(credits.c[column] == value)
    return (await db.execute(stmt.with_for_update())).first()


async def _publish_credit(db: AsyncSession, svc: Services, ctx: TenantContext, row: Any) -> None:  # noqa: ANN401
    await add_event(
        db,
        svc.event(
            "credit.observed",
            _credit_payload(row),
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
        ),
    )


async def _payee_mismatch(db: AsyncSession, ctx: TenantContext, obs: CreditObservation) -> bool:
    """The credit paid someone other than the payee the order (matched by tr) expected."""
    if obs.reference_tr is None:
        return False
    expected: str | None = (
        await db.execute(
            select(orders_view.c.payee_vpa_hash).where(
                orders_view.c.merchant_id == ctx.merchant_id,
                orders_view.c.livemode == ctx.livemode,
                orders_view.c.tr == obs.reference_tr,
            )
        )
    ).scalar_one_or_none()
    return expected is not None and expected != obs.payee_vpa_hash


async def record_credit(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    provider: Provider,
    obs: CreditObservation,
    *,
    evidence_id: str | None,
) -> CreditResult:
    """Create the credit for `obs`, or fold a repeat sighting into the existing one.

    From a callback (`evidence_id` set) a new credit is unconfirmed until its lookup runs; from a
    status lookup (`evidence_id` None) the provider itself just confirmed it."""
    now = svc.clock.now()
    from_lookup = evidence_id is None
    stmt = (
        pg_insert(credits)
        .values(
            id=svc.ids.new("crd"),
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            connection_id=provider.conn.id,
            adapter=provider.adapter.kind,
            trust_tier=provider.adapter.trust_tier,
            utr=obs.utr,
            amount_paise=obs.amount_paise,
            payee_vpa_hash=obs.payee_vpa_hash,
            payee_vpa_masked=obs.payee_vpa_masked,
            payer_vpa_masked=obs.payer_vpa_masked,
            reference_tr=obs.reference_tr,
            credited_at=obs.credited_at,
            observed_at=now,
            source_event_id=obs.source_event_id,
            lookup_confirmed=from_lookup,
            payee_mismatch=await _payee_mismatch(db, ctx, obs),
            conflict=False,
            evidence_ids=[] if evidence_id is None else [evidence_id],
            created_at=now,
        )
        .on_conflict_do_nothing(constraint="credits_utr")
        .returning(credits.c.id)
    )
    credit_id: str | None = (await db.execute(stmt)).scalar_one_or_none()
    if credit_id is None:
        await _fold_into_existing(db, svc, ctx, obs, evidence_id)
        return CreditResult.EXISTING
    row = await _get_credit(db, ctx, id=credit_id)
    await _publish_credit(db, svc, ctx, row)
    if not from_lookup:
        await schedule(db, KIND_CREDIT_LOOKUP, ctx, credit_id, now + svc.timings.lookup_offsets[0])
    return CreditResult.CREATED


async def _fold_into_existing(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    obs: CreditObservation,
    evidence_id: str | None,
) -> None:
    """The UTR already has a credit. Immutable fields never change; we only link the new evidence
    and, if the new sighting disagrees on amount or payee, raise the conflict flag."""
    row = await _get_credit(db, ctx, utr=obs.utr)
    if row is None or evidence_id is None:
        return
    await db.execute(
        update(credits)
        .where(credits.c.id == row.id)
        .values(evidence_ids=func.array_append(credits.c.evidence_ids, evidence_id))
    )
    differs = row.amount_paise != obs.amount_paise or row.payee_vpa_hash != obs.payee_vpa_hash
    if differs and not row.conflict:
        await db.execute(update(credits).where(credits.c.id == row.id).values(conflict=True))
        await _publish_credit(db, svc, ctx, await _get_credit(db, ctx, id=row.id))


async def lookup_credit(
    db: AsyncSession, svc: Services, ctx: TenantContext, credit_id: str
) -> None:
    """Confirm a callback-born credit with the provider. Success with the same amount sets
    lookup_confirmed; anything else (failed, different amount, unknown) sets conflict. Never
    confirms from a source that is down."""
    row = await _get_credit(db, ctx, id=credit_id)
    if row is None or row.lookup_confirmed or row.conflict:
        return
    provider = provider_for(svc, ctx)
    if provider is None or provider.conn.id != row.connection_id:
        log.warning("no adapter for credit lookup", extra={"credit_id": credit_id})
        return  # fail closed: the credit stays unconfirmed
    health = await provider.adapter.health(db, provider.conn, now=svc.clock.now())
    if not health.up and health.down_until is not None:
        await schedule(db, KIND_CREDIT_LOOKUP, ctx, credit_id, health.down_until)
        return
    sightings = [
        provider.adapter.normalise(ev)
        for ev in await provider.adapter.lookup(db, provider.conn, LookupQuery(utr=row.utr))
    ]
    seen = next((o for o in sightings if o.utr == row.utr), None)
    confirmed = (
        seen is not None and seen.status == "success" and seen.amount_paise == row.amount_paise
    )
    flag = {"lookup_confirmed": True} if confirmed else {"conflict": True}
    await db.execute(update(credits).where(credits.c.id == credit_id).values(**flag))
    await _publish_credit(db, svc, ctx, await _get_credit(db, ctx, id=credit_id))


# --- order lookups ---


async def lookup_order(
    db: AsyncSession, svc: Services, ctx: TenantContext, order_id: str, attempt: int
) -> None:
    """One bounded status lookup for an order (this is how a lost callback is found). Each
    (order, attempt) runs at most once; attempts are 1..3 plus 4 for a UTR claim."""
    order = await get_order(db, ctx, order_id)
    provider = provider_for(svc, ctx)
    if order is None or provider is None or order.status not in LOOKUPABLE:
        return
    health = await provider.adapter.health(db, provider.conn, now=svc.clock.now())
    if not health.up and health.down_until is not None:
        await schedule(db, KIND_ORDER_LOOKUP, ctx, f"{order_id}:{attempt}", health.down_until)
        return
    claimed = await db.execute(
        pg_insert(lookups_done)
        .values(
            order_id=order_id,
            attempt=attempt,
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            done_at=svc.clock.now(),
            result="started",
        )
        .on_conflict_do_nothing()
        .returning(lookups_done.c.attempt)
    )
    if claimed.first() is None:
        return
    found = 0
    for ev in await provider.adapter.lookup(db, provider.conn, LookupQuery(tr=order.tr)):
        obs = provider.adapter.normalise(ev)
        if obs.status == "success":
            result = await record_credit(db, svc, ctx, provider, obs, evidence_id=None)
            found += result is CreditResult.CREATED
    await db.execute(
        update(lookups_done)
        .where(lookups_done.c.order_id == order_id, lookups_done.c.attempt == attempt)
        .values(result=f"found:{found}")
    )


# --- simulator control ---


async def mark_down(
    db: AsyncSession, svc: Services, ctx: TenantContext, conn: AdapterConnection
) -> datetime:
    now = svc.clock.now()
    until = now + svc.timings.adapter_down
    existing = (
        await db.execute(
            select(adapter_health)
            .where(adapter_health.c.connection_id == conn.id)
            .with_for_update()
        )
    ).first()
    stmt = pg_insert(adapter_health).values(
        connection_id=conn.id,
        merchant_id=ctx.merchant_id,
        livemode=ctx.livemode,
        down_until=until,
        degraded=True,
        updated_at=now,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["connection_id"],
            set_={
                "down_until": func.greatest(adapter_health.c.down_until, stmt.excluded.down_until),
                "degraded": True,
                "updated_at": now,
            },
        )
    )
    if existing is not None:
        until = max(until, existing.down_until)
    if existing is None or not existing.degraded:
        await add_event(
            db,
            svc.event(
                "adapter.health.degraded",
                {"connection_id": conn.id, "adapter": conn.adapter, "reason": "simulated_outage"},
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
            ),
        )
    await schedule(db, KIND_ADAPTER_RECOVER, ctx, conn.id, until)
    return until


async def recover(db: AsyncSession, svc: Services, ctx: TenantContext, connection_id: str) -> None:
    row = (
        await db.execute(
            select(adapter_health)
            .where(
                adapter_health.c.connection_id == connection_id,
                adapter_health.c.merchant_id == ctx.merchant_id,
                adapter_health.c.livemode == ctx.livemode,
            )
            .with_for_update()
        )
    ).first()
    if row is None or not row.degraded:
        return
    now = svc.clock.now()
    if row.down_until > now:  # the outage was extended: look again when it ends
        await schedule(db, KIND_ADAPTER_RECOVER, ctx, connection_id, row.down_until)
        return
    await db.execute(
        update(adapter_health)
        .where(adapter_health.c.connection_id == connection_id)
        .values(degraded=False, updated_at=now)
    )
    await add_event(
        db,
        svc.event(
            "adapter.health.recovered",
            {"connection_id": connection_id, "adapter": SIM_ADAPTER},
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
        ),
    )


async def start_simulation(
    db: AsyncSession, svc: Services, ctx: TenantContext, order_id: str, scenario: Scenario
) -> str | None:
    """Write the fake bank's ledger rows for `scenario` and schedule its callbacks. Returns the
    simulation id, or None if the order is unknown. Never in live mode."""
    if ctx.livemode:
        raise AdapterUnavailableError("the simulator never serves live mode")
    order = await get_order(db, ctx, order_id)
    if order is None:
        return None
    now = svc.clock.now()
    simulation_id = svc.ids.new("sml")
    conn = svc.adapters.simulator_connection(ctx.merchant_id)
    plans = plan_payments(
        scenario,
        OrderFacts(
            order.order_id,
            order.tr,
            order.payable_amount_paise,
            order.payee_vpa_hash,
            order.expires_at,
        ),
        now=now,
        other_payee_hash=svc.vpa_hash(OTHER_PAYEE_VPA),
    )
    send_from = await mark_down(db, svc, ctx, conn) if scenario is Scenario.ADAPTER_DOWN else now
    for plan in plans:
        payment_id = svc.ids.new("spy")
        await db.execute(
            insert(sim_payments).values(
                id=payment_id,
                simulation_id=simulation_id,
                merchant_id=ctx.merchant_id,
                livemode=False,
                order_id=order_id,
                tr=order.tr,
                utr=f"{secrets.randbelow(10**12):012d}",
                amount_paise=plan.amount_paise,
                payee_vpa_hash=plan.payee_vpa_hash,
                payee_vpa_masked=plan.payee_vpa_masked,
                payer_vpa_masked=PAYER_MASKED,
                credited_at=plan.credited_at,
                status=plan.status,
                callback=plan.callback,
                created_at=now,
            )
        )
        if plan.callback != "lost":
            await schedule(
                db, KIND_SIM_CALLBACK, ctx, payment_id, send_from + svc.timings.sim_callback_delay
            )
    return simulation_id


async def lock_payment(db: AsyncSession, ctx: TenantContext, payment_id: str) -> Any:  # noqa: ANN401
    return (
        await db.execute(
            select(sim_payments)
            .where(
                sim_payments.c.id == payment_id,
                sim_payments.c.merchant_id == ctx.merchant_id,
                sim_payments.c.livemode.is_(False),
            )
            .with_for_update()
        )
    ).first()


def callback_bytes(row: Any) -> bytes:  # noqa: ANN401 - Row
    return encode(ledger_body(row))
