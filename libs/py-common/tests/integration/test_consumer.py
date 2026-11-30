from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import FakeClock
from directupi_common.consumer import Outcome, handle_message
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator

from .conftest import widgets

pytestmark = pytest.mark.integration

IDS = RandomIdGenerator()
MER = IDS.new("mer")
CLOCK = FakeClock(datetime(2026, 11, 28, 10, 0, tzinfo=UTC))


@dataclass
class _Meta:
    num_delivered: int


@dataclass
class FakeMsg:
    data: bytes
    delivered: int = 1
    acked: bool = False
    nak_delay: float | None = None
    metadata: _Meta = field(init=False)

    def __post_init__(self) -> None:
        self.metadata = _Meta(self.delivered)

    async def ack(self) -> None:
        self.acked = True

    async def nak(self, delay: float | None = None) -> None:
        self.nak_delay = delay


class DeadLetters:
    def __init__(self) -> None:
        self.items: list[tuple[bytes, str]] = []

    async def __call__(self, data: bytes, reason: str) -> None:
        self.items.append((data, reason))


def _event() -> EventEnvelope:
    return new_event(
        "credit.observed",
        {"n": 1},
        producer="verification-service",
        livemode=False,
        merchant_id=MER,
        ids=IDS,
        clock=CLOCK,
    )


async def _effect(session: AsyncSession, event: EventEnvelope) -> None:
    await session.execute(
        insert(widgets).values(id=IDS.new("ord"), merchant_id=MER, livemode=False, qty=1)
    )


async def _failing(session: AsyncSession, event: EventEnvelope) -> None:
    raise RuntimeError("downstream down")


async def _count(factory: async_sessionmaker) -> int:  # type: ignore[type-arg]
    async with factory() as s:
        return int((await s.execute(select(func.count()).select_from(widgets))).scalar_one())


async def test_processed_then_duplicate(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    data = _event().to_json().encode()
    dlq = DeadLetters()
    first, second = FakeMsg(data), FakeMsg(data, delivered=2)
    kw = {"factory": app_factory, "handler": _effect, "dead_letter": dlq, "clock": CLOCK}
    assert await handle_message(first, **kw) is Outcome.PROCESSED  # type: ignore[arg-type]
    assert await handle_message(second, **kw) is Outcome.DUPLICATE  # type: ignore[arg-type]
    assert first.acked and second.acked
    assert await _count(admin_factory) == 1
    assert dlq.items == []


async def test_failure_naks_with_backoff(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    msg = FakeMsg(_event().to_json().encode(), delivered=3)
    outcome = await handle_message(
        msg, factory=app_factory, handler=_failing, dead_letter=DeadLetters(), clock=CLOCK
    )
    assert outcome is Outcome.RETRY
    assert not msg.acked
    assert msg.nak_delay == 4.0


async def test_failure_at_max_deliver_dead_letters(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    dlq = DeadLetters()
    msg = FakeMsg(_event().to_json().encode(), delivered=10)
    outcome = await handle_message(
        msg, factory=app_factory, handler=_failing, dead_letter=dlq, clock=CLOCK
    )
    assert outcome is Outcome.DEAD_LETTERED
    assert msg.acked
    assert "RuntimeError" in dlq.items[0][1]


async def test_poison_message_dead_lettered_immediately(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    dlq = DeadLetters()
    msg = FakeMsg(b'{"not":"an envelope"}')
    outcome = await handle_message(msg, factory=app_factory, handler=_effect, dead_letter=dlq)
    assert outcome is Outcome.DEAD_LETTERED
    assert msg.acked
    assert dlq.items == [(b'{"not":"an envelope"}', "invalid envelope")]
