import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from directupi_common.clock import FakeClock
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.errors import ApiError
from directupi_common.idempotency import IDEMPOTENCY_KEYS, IdempotencyStore, Proceed, Replay

pytestmark = pytest.mark.integration

A = TenantContext("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1", livemode=False)
B = TenantContext("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T2", livemode=False)
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
H1, H2 = "a" * 64, "b" * 64
RESP = {"id": "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T3", "status": "awaiting_payment"}


async def _request(
    factory: async_sessionmaker,  # type: ignore[type-arg]
    store: IdempotencyStore,
    ctx: TenantContext,
    key: str,
    request_hash: str,
    *,
    hold: asyncio.Event | None = None,
) -> Proceed | Replay:
    async with tenant_session(factory, ctx) as s:
        outcome = await store.begin(s, ctx, key, request_hash)
        if isinstance(outcome, Proceed):
            if hold is not None:
                await hold.wait()
            await store.complete(s, ctx, key, 201, RESP)
        return outcome


async def test_first_proceeds_then_replays(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    assert isinstance(await _request(app_factory, store, A, "k1", H1), Proceed)
    replay = await _request(app_factory, store, A, "k1", H1)
    assert replay == Replay(status_code=201, response=RESP)


async def test_same_key_different_body_rejected(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    await _request(app_factory, store, A, "k1", H1)
    with pytest.raises(ApiError) as exc:
        await _request(app_factory, store, A, "k1", H2)
    assert exc.value.code == "idempotency_key_reused"
    assert exc.value.http_status == 422


async def test_keys_are_scoped_per_tenant_and_mode(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    live_a = TenantContext(A.merchant_id, livemode=True)
    for ctx in (A, B, live_a):
        assert isinstance(await _request(app_factory, store, ctx, "same", H1), Proceed)


async def test_failed_request_does_not_burn_key(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    with pytest.raises(RuntimeError):
        async with tenant_session(app_factory, A) as s:
            assert isinstance(await store.begin(s, A, "k1", H1), Proceed)
            raise RuntimeError("business failure")
    assert isinstance(await _request(app_factory, store, A, "k1", H1), Proceed)


async def test_concurrent_same_key_runs_once(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    hold = asyncio.Event()
    first = asyncio.create_task(_request(app_factory, store, A, "k1", H1, hold=hold))
    await asyncio.sleep(0.2)  # first holds the row, uncommitted
    second = asyncio.create_task(_request(app_factory, store, A, "k1", H1))
    await asyncio.sleep(0.2)
    assert not second.done()  # blocked on the first transaction, not double-executing
    hold.set()
    assert isinstance(await first, Proceed)
    assert await second == Replay(status_code=201, response=RESP)


async def test_expired_key_can_be_reused(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock = FakeClock(T0)
    store = IdempotencyStore(clock=clock)
    await _request(app_factory, store, A, "k1", H1)
    clock.advance(hours=24, seconds=1)
    assert isinstance(await _request(app_factory, store, A, "k1", H2), Proceed)


async def test_uncompleted_key_is_a_bug_not_a_replay(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    async with tenant_session(app_factory, A) as s:
        await store.begin(s, A, "k1", H1)  # committed without complete()
    with pytest.raises(RuntimeError, match="never completed"):
        await _request(app_factory, store, A, "k1", H1)


async def test_purge_expired(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    clock = FakeClock(T0)
    store = IdempotencyStore(clock=clock)
    await _request(app_factory, store, A, "old", H1)
    clock.advance(hours=23)
    await _request(app_factory, store, B, "new", H1)
    clock.advance(hours=2)
    async with worker_session(admin_factory) as s:  # purge runs as the BYPASSRLS worker role
        assert await store.purge_expired(s) == 1
    async with admin_factory() as s:
        keys = (await s.execute(select(IDEMPOTENCY_KEYS.c.key))).scalars().all()
        assert keys == ["new"]
        assert (
            await s.execute(select(func.count()).select_from(IDEMPOTENCY_KEYS))
        ).scalar_one() == 1


async def test_complete_requires_proceed(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    store = IdempotencyStore(clock=FakeClock(T0))
    with pytest.raises(RuntimeError, match="begin"):
        async with tenant_session(app_factory, A) as s:
            await store.complete(s, A, "never-begun", 201, RESP)


def test_ttl_default() -> None:
    assert IdempotencyStore().ttl == timedelta(hours=24)
