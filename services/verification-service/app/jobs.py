"""Scheduled jobs (durable delayed work, `directupi_common.scheduler`). Each runs inside the job's
own tenant transaction and is idempotent: delivery is at-least-once."""

import logging
import secrets
from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.base import CallbackRejected
from app.adapters.simulator import connection_id_for
from app.domain import signing
from app.pipeline import ingest_callback
from app.repo import ops
from app.repo.tables import sim_payments
from app.services import Services
from directupi_common.clock import Clock
from directupi_common.scheduler import JobHandler, run_due, schedule
from directupi_common.worker import Periodic

log = logging.getLogger(__name__)
INTERVAL_SECONDS = 1.0


def order_lookup(svc: Services) -> JobHandler:
    async def handle(db: AsyncSession, ref: str, clock: Clock) -> None:
        order_id, _, attempt = ref.partition(":")
        await ops.lookup_order(db, svc, await ops.current_ctx(db), order_id, int(attempt))

    return handle


def credit_lookup(svc: Services) -> JobHandler:
    async def handle(db: AsyncSession, ref: str, clock: Clock) -> None:
        await ops.lookup_credit(db, svc, await ops.current_ctx(db), ref)

    return handle


def adapter_recover(svc: Services) -> JobHandler:
    async def handle(db: AsyncSession, ref: str, clock: Clock) -> None:
        await ops.recover(db, svc, await ops.current_ctx(db), ref)

    return handle


def sim_callback(svc: Services) -> JobHandler:
    """The simulator, as a provider, posting its callback through the real inbound pipeline. A
    forged callback is signed with a throwaway key and must be rejected."""

    async def handle(db: AsyncSession, ref: str, clock: Clock) -> None:
        ctx = await ops.current_ctx(db)
        provider = ops.provider_for(svc, ctx)
        row = await ops.lock_payment(db, ctx, ref)
        if provider is None or row is None or row.callback not in ("pending", "forged"):
            return
        health = await provider.adapter.health(db, provider.conn, now=clock.now())
        if not health.up and health.down_until is not None:
            await schedule(db, ops.KIND_SIM_CALLBACK, ctx, ref, health.down_until)
            return
        raw = ops.callback_bytes(row)
        key = secrets.token_bytes(32) if row.callback == "forged" else svc.simulator_secret
        header = signing.sign(key, int(clock.now().timestamp()), raw)
        try:
            await ingest_callback(
                svc,
                "simulator",
                connection_id_for(ctx.merchant_id),
                {signing.HEADER_NAME: header},
                raw,
            )
        except CallbackRejected:
            if row.callback != "forged":
                raise
            return
        await db.execute(
            update(sim_payments).where(sim_payments.c.id == ref).values(callback="sent")
        )

    return handle


HANDLERS: dict[str, Callable[[Services], JobHandler]] = {
    ops.KIND_ORDER_LOOKUP: order_lookup,
    ops.KIND_CREDIT_LOOKUP: credit_lookup,
    ops.KIND_SIM_CALLBACK: sim_callback,
    ops.KIND_ADAPTER_RECOVER: adapter_recover,
}


def periodic(svc: Services) -> list[Periodic]:
    def make(kind: str, handler: JobHandler) -> Periodic:
        async def job(factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
            return await run_due(factory, clock, kind, handler)

        return Periodic(kind, job, INTERVAL_SECONDS)

    return [make(kind, build(svc)) for kind, build in HANDLERS.items()]
