import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once

from .conftest import widgets

pytestmark = pytest.mark.integration

IDS = RandomIdGenerator()
MER = IDS.new("mer")
CLOCK = FakeClock(datetime(2026, 11, 28, 10, 0, tzinfo=UTC))


def _event(merchant_id: str | None = MER) -> EventEnvelope:
    return new_event(
        "credit.observed",
        {"amount_paise": 45000},
        producer="verification-service",
        livemode=False,
        merchant_id=merchant_id,
        ids=IDS,
        clock=CLOCK,
    )


async def _count(factory: async_sessionmaker) -> int:  # type: ignore[type-arg]
    async with factory() as s:
        return int((await s.execute(select(func.count()).select_from(widgets))).scalar_one())


async def _effect(session: AsyncSession, event: EventEnvelope) -> None:
    await session.execute(
        insert(widgets).values(
            id=IDS.new("ord"), merchant_id=event.merchant_id, livemode=event.livemode, qty=1
        )
    )


async def test_duplicate_delivery_applies_once(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    ev = _event()
    assert await process_once(app_factory, ev, _effect, clock=CLOCK) is True
    assert await process_once(app_factory, ev, _effect, clock=CLOCK) is False
    assert await _count(admin_factory) == 1


async def test_handler_failure_leaves_event_unprocessed(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    ev = _event()

    async def failing(session: AsyncSession, event: EventEnvelope) -> None:
        await _effect(session, event)
        raise RuntimeError("downstream blip")

    with pytest.raises(RuntimeError):
        await process_once(app_factory, ev, failing, clock=CLOCK)
    assert await _count(admin_factory) == 0
    assert await process_once(app_factory, ev, _effect, clock=CLOCK) is True
    assert await _count(admin_factory) == 1


async def test_concurrent_duplicates_apply_once(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    ev = _event()
    results = await asyncio.gather(
        *(process_once(app_factory, ev, _effect, clock=CLOCK) for _ in range(8))
    )
    assert results.count(True) == 1
    assert await _count(admin_factory) == 1


async def test_handler_runs_under_event_tenant(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    other = IDS.new("mer")

    async def write_other_tenant(session: AsyncSession, event: EventEnvelope) -> None:
        await session.execute(
            insert(widgets).values(id=IDS.new("ord"), merchant_id=other, livemode=False, qty=1)
        )

    with pytest.raises(Exception, match="row-level security"):
        await process_once(app_factory, _event(), write_other_tenant, clock=CLOCK)
