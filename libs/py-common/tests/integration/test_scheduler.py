"""scheduled_jobs: cross-tenant discovery, tenant-scoped execution, retries, leases, re-arming."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import Clock, FakeClock
from directupi_common.db import TenantContext, tenant_session
from directupi_common.scheduler import JOBS, run_due, schedule
from tests.integration.conftest import widgets

pytestmark = pytest.mark.integration
T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
A = TenantContext("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1", False)
B = TenantContext("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T2", True)


async def _add(
    sessions: async_sessionmaker[AsyncSession], ctx: TenantContext, ref: str, due: datetime
) -> None:
    async with tenant_session(sessions, ctx) as s:
        await s.execute(
            insert(widgets).values(
                id=ref, merchant_id=ctx.merchant_id, livemode=ctx.livemode, qty=0
            )
        )
        await schedule(s, "bump", ctx, ref, due)


async def bump(session: AsyncSession, ref: str, clock: Clock) -> None:
    # Runs under the job's tenant: only that tenant's widget is visible.
    visible: list[str] = list((await session.execute(select(widgets.c.id))).scalars().all())
    assert ref in visible and not {"w_a", "w_b"} <= set(visible)
    await session.execute(widgets.update().where(widgets.c.id == ref).values(qty=widgets.c.qty + 1))


async def test_runs_due_jobs_per_tenant_once(app_factory: async_sessionmaker[AsyncSession]) -> None:
    clock = FakeClock(T0)
    await _add(app_factory, A, "w_a", T0)
    await _add(app_factory, B, "w_b", T0 - timedelta(minutes=1))
    await _add(app_factory, A, "w_later", T0 + timedelta(hours=1))
    assert await run_due(app_factory, clock, "bump", bump) == 2
    assert await run_due(app_factory, clock, "bump", bump) == 0
    async with app_factory() as s, s.begin():
        left: list[str] = list((await s.execute(select(JOBS.c.ref))).scalars().all())
    assert left == ["w_later"]


async def test_failures_back_off_and_rescheduling_survives(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    clock = FakeClock(T0)
    await _add(app_factory, A, "w1", T0)
    calls = 0

    async def flaky(session: AsyncSession, ref: str, clk: Clock) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        await schedule(session, "bump", A, ref, clk.now() + timedelta(minutes=3))  # re-arm itself

    assert await run_due(app_factory, clock, "bump", flaky) == 0
    assert await run_due(app_factory, clock, "bump", flaky) == 0  # backing off
    clock.advance(minutes=1)
    assert await run_due(app_factory, clock, "bump", flaky) == 1
    async with app_factory() as s, s.begin():
        row = (await s.execute(select(JOBS.c.due_at, JOBS.c.attempts))).one()
    assert row.due_at == T0 + timedelta(minutes=4) and row.attempts == 0


async def test_schedule_moves_existing_job(app_factory: async_sessionmaker[AsyncSession]) -> None:
    await _add(app_factory, A, "w2", T0)
    async with tenant_session(app_factory, A) as s:
        await schedule(s, "bump", A, "w2", T0 + timedelta(days=1))
    async with app_factory() as s, s.begin():
        assert (await s.execute(text("SELECT count(*) FROM scheduled_jobs"))).scalar_one() == 1
    assert await run_due(app_factory, FakeClock(T0), "bump", bump) == 0
