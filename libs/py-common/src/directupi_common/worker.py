"""One worker process per service (docs/12 §3 `workers/`): outbox relay, event consumers and
periodic jobs running side by side until SIGTERM, then finishing their current batch (docs/08 §2
graceful shutdown)."""

import asyncio
import contextlib
import logging
import signal
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import nats
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import Clock, SystemClock
from directupi_common.consumer import run_consumer
from directupi_common.inbox import Handler
from directupi_common.outbox import JetStreamPublisher, OutboxRelay
from directupi_common.streams import ensure_streams, stream_for

log = logging.getLogger(__name__)
Job = Callable[[async_sessionmaker[AsyncSession], Clock], Awaitable[int]]


@dataclass(frozen=True)
class Subscription:
    """Consume one event type (both modes) with `handler`."""

    event_type: str
    handler: Handler


@dataclass(frozen=True)
class Periodic:
    name: str
    job: Job
    every_seconds: float


async def _loop_job(
    p: Periodic, factory: async_sessionmaker[AsyncSession], clock: Clock, stop: asyncio.Event
) -> None:
    while not stop.is_set():
        try:
            await p.job(factory, clock)
        except Exception as exc:  # a failing job must not take the worker down
            log.error("periodic job failed", extra={"job": p.name, "error": type(exc).__name__})
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=p.every_seconds)


async def run_worker(
    *,
    service: str,
    nats_url: str,
    factory: async_sessionmaker[AsyncSession],
    subscriptions: Sequence[Subscription] = (),
    periodic: Sequence[Periodic] = (),
    clock: Clock | None = None,
) -> None:
    clk = clock or SystemClock()
    nc = await nats.connect(nats_url, name=f"{service}-worker")
    js = nc.jetstream()
    await ensure_streams(js)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(OutboxRelay(factory, JetStreamPublisher(js), clock=clk).run(stop))]
    for sub in subscriptions:
        durable = f"{service}-{sub.event_type.replace('.', '-')}"
        tasks.append(
            asyncio.create_task(
                run_consumer(
                    js,
                    stream=stream_for(sub.event_type),
                    durable=durable,
                    subject=f"*.{sub.event_type}",
                    dlq_subject=f"dlq.{service}",
                    factory=factory,
                    handler=sub.handler,
                    stop=stop,
                )
            )
        )
    tasks += [asyncio.create_task(_loop_job(p, factory, clk, stop)) for p in periodic]
    try:
        await asyncio.gather(*tasks)
    finally:
        stop.set()
        await nc.drain()
