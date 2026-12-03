"""Scheduled jobs: durable, at-least-once, each run in its own tenant transaction (RLS-bound)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain import states
from app.domain.states import Status
from app.repo import ops
from app.repo.tables import orders
from app.services import Services
from directupi_common.clock import Clock
from directupi_common.scheduler import JobHandler, run_due


def expire_handler(svc: Services) -> JobHandler:
    async def handle(db: AsyncSession, order_id: str, clock: Clock) -> None:
        # RLS already limits this transaction to the job's merchant and mode.
        order = (
            await db.execute(select(orders).where(orders.c.id == order_id).with_for_update())
        ).first()
        if order is None:
            return
        target = states.on_expiry(Status(order.status))
        if target is None:
            return  # confirming (a payment is being checked), paid, cancelled, ...
        await ops.transition(db, svc, order, target, actor="scheduler")

    return handle


async def release_slot_handler(db: AsyncSession, order_id: str, clock: Clock) -> None:
    await ops.release_slot(db, order_id)


async def run_expiry(svc: Services, factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
    return await run_due(factory, clock, "expire", expire_handler(svc))


async def run_slot_release(factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
    return await run_due(factory, clock, "release_slot", release_slot_handler)
