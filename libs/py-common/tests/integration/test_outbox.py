import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from directupi_common.clock import FakeClock
from directupi_common.db import TenantContext, tenant_session
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.outbox import OUTBOX, OutboxRelay, add_event

from .conftest import widgets

pytestmark = pytest.mark.integration

IDS = RandomIdGenerator()
MER = IDS.new("mer")
T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


class SimulatedCrash(BaseException):
    """Stands in for the process dying (SIGKILL/OOM): not an Exception, so nothing catches it."""


class RecordingPublisher:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, object], str]] = []
        self.fail_with: Exception | None = None
        self.crash_after_publish = False

    async def publish(self, subject: str, data: bytes, msg_id: str) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append((subject, json.loads(data), msg_id))
        if self.crash_after_publish:
            raise SimulatedCrash


def _event(clock: FakeClock, n: int = 0) -> EventEnvelope:
    return new_event(
        "order.created",
        {"n": n},
        producer="order-service",
        livemode=False,
        merchant_id=MER,
        ids=IDS,
        clock=clock,
    )


async def _write(factory: async_sessionmaker, event: EventEnvelope, *, fail: bool = False) -> None:  # type: ignore[type-arg]
    async with tenant_session(factory, TenantContext(MER, livemode=False)) as s:
        await s.execute(
            insert(widgets).values(id=IDS.new("ord"), merchant_id=MER, livemode=False, qty=1)
        )
        await add_event(s, event)
        if fail:
            raise RuntimeError("business step failed")


async def test_event_published_once_and_marked(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    ev = _event(clock)
    await _write(app_factory, ev)
    relay = OutboxRelay(app_factory, pub, clock=clock)
    assert await relay.run_once() == 1
    assert await relay.run_once() == 0
    (subject, body, msg_id) = pub.sent[0]
    assert subject == "test.order.created"
    assert msg_id == ev.event_id
    assert EventEnvelope.model_validate(body) == ev


async def test_rolled_back_transaction_emits_nothing(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    with pytest.raises(RuntimeError):
        await _write(app_factory, _event(clock), fail=True)
    assert await OutboxRelay(app_factory, pub, clock=clock).run_once() == 0
    assert pub.sent == []


async def test_crash_after_publish_republishes_same_id(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    ev = _event(clock)
    await _write(app_factory, ev)
    pub.crash_after_publish = True
    with pytest.raises(SimulatedCrash):
        await OutboxRelay(app_factory, pub, clock=clock).run_once()
    pub.crash_after_publish = False
    assert await OutboxRelay(app_factory, pub, clock=clock).run_once() == 1
    # At-least-once: delivered twice, but with the same id so JetStream/inbox dedupe it.
    assert [m[2] for m in pub.sent] == [ev.event_id, ev.event_id]
    assert await OutboxRelay(app_factory, pub, clock=clock).run_once() == 0


async def test_publish_failure_backs_off_then_recovers(
    app_factory: async_sessionmaker,  # type: ignore[type-arg]
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]
) -> None:
    clock, pub = FakeClock(T0), RecordingPublisher()
    ev = _event(clock)
    await _write(app_factory, ev)
    relay = OutboxRelay(app_factory, pub, clock=clock, jitter=lambda: 1.0)
    pub.fail_with = ConnectionError("nats down, token=abc123secret")
    assert await relay.run_once() == 0
    async with admin_factory() as s:
        row = (await s.execute(select(OUTBOX).where(OUTBOX.c.id == ev.event_id))).one()
    assert row.attempts == 1
    assert row.published_at is None
    assert row.next_attempt_at == T0 + timedelta(seconds=1)
    assert "abc123secret" not in row.last_error
    pub.fail_with = None
    assert await relay.run_once() == 0  # not due yet
    clock.advance(seconds=1)
    assert await relay.run_once() == 1


async def test_failure_stops_batch_to_keep_order(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    for n in range(3):
        await _write(app_factory, _event(clock, n))
        clock.advance(milliseconds=1)
    pub.fail_with = ConnectionError("down")
    relay = OutboxRelay(app_factory, pub, clock=clock, jitter=lambda: 1.0)
    assert await relay.run_once() == 0
    pub.fail_with = None
    clock.advance(seconds=5)
    assert await relay.run_once() == 3
    assert [m[1]["payload"] for m in pub.sent] == [{"n": 0}, {"n": 1}, {"n": 2}]


async def test_concurrent_relays_publish_each_event_once(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    for n in range(40):
        await _write(app_factory, _event(clock, n))
    relays = [OutboxRelay(app_factory, pub, clock=clock, batch_size=5) for _ in range(4)]

    async def drain(relay: OutboxRelay) -> None:
        while await relay.run_once():
            await asyncio.sleep(0)

    await asyncio.gather(*(drain(r) for r in relays))
    ids = [m[2] for m in pub.sent]
    assert len(ids) == 40
    assert len(set(ids)) == 40


async def test_run_loop_stops_on_event(app_factory: async_sessionmaker) -> None:  # type: ignore[type-arg]
    clock, pub = FakeClock(T0), RecordingPublisher()
    await _write(app_factory, _event(clock))
    stop = asyncio.Event()
    relay = OutboxRelay(app_factory, pub, clock=clock)
    task = asyncio.create_task(relay.run(stop, idle_interval=0.01))
    for _ in range(200):
        if pub.sent:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, timeout=5)
    assert len(pub.sent) == 1
