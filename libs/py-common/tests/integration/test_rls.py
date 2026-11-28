import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from directupi_common.db import TenantContext, db_ready_check, tenant_session, worker_session
from directupi_common.ids import RandomIdGenerator

from .conftest import widgets

pytestmark = pytest.mark.integration

IDS = RandomIdGenerator()
A, B = IDS.new("mer"), IDS.new("mer")


async def _seed(admin_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    async with admin_factory() as s, s.begin():
        for merchant in (A, B):
            for livemode in (False, True):
                await s.execute(
                    insert(widgets).values(
                        id=IDS.new("ord"), merchant_id=merchant, livemode=livemode, qty=1
                    )
                )


async def _visible(factory: async_sessionmaker, ctx: TenantContext) -> list[tuple[str, bool]]:  # type: ignore[type-arg]
    async with tenant_session(factory, ctx) as s:
        rows = await s.execute(select(widgets.c.merchant_id, widgets.c.livemode))
        return [(r.merchant_id, r.livemode) for r in rows]


async def test_tenant_sees_only_own_rows_in_own_mode(
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    await _seed(admin_factory)
    assert await _visible(app_factory, TenantContext(A, livemode=False)) == [(A, False)]
    assert await _visible(app_factory, TenantContext(A, livemode=True)) == [(A, True)]
    assert await _visible(app_factory, TenantContext(B, livemode=True)) == [(B, True)]


async def test_cannot_write_other_tenant_or_mode(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    for merchant, livemode in ((B, False), (A, True)):
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(app_factory, TenantContext(A, livemode=False)) as s:
                await s.execute(
                    insert(widgets).values(
                        id=IDS.new("ord"), merchant_id=merchant, livemode=livemode, qty=1
                    )
                )


async def test_no_context_fails_closed(
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    await _seed(admin_factory)
    try:
        async with worker_session(app_factory) as s:
            count = (await s.execute(select(func.count()).select_from(widgets))).scalar_one()
    except DBAPIError:
        return  # unset setting -> error: closed
    assert count == 0  # or nothing visible: closed


async def test_context_does_not_leak_to_next_transaction(
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    await _seed(admin_factory)
    assert await _visible(app_factory, TenantContext(A, livemode=False))
    # Same pooled connection, new transaction without a context: SET LOCAL must not persist.
    try:
        async with worker_session(app_factory) as s:
            count = (await s.execute(select(func.count()).select_from(widgets))).scalar_one()
    except DBAPIError:
        return
    assert count == 0


async def test_rollback_on_exception(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    ctx = TenantContext(A, livemode=False)
    with pytest.raises(RuntimeError):
        async with tenant_session(app_factory, ctx) as s:
            await s.execute(
                insert(widgets).values(id=IDS.new("ord"), merchant_id=A, livemode=False, qty=1)
            )
            raise RuntimeError("boom")
    assert await _visible(app_factory, ctx) == []


async def test_db_ready_check(databases: tuple[AsyncEngine, AsyncEngine]) -> None:
    await db_ready_check(databases[1])()
