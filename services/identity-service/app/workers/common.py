"""Shared worker bootstrap: settings, logging, DB, NATS, and a SIGTERM-driven stop event (docs/08
§2)."""

import asyncio
import signal
from collections.abc import Awaitable, Callable

import nats
from nats.aio.client import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.settings import Settings
from directupi_common.db import create_engine, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.settings import load_settings

Worker = Callable[
    [Settings, Client, async_sessionmaker[AsyncSession], asyncio.Event], Awaitable[None]
]


async def _run(worker: Worker) -> None:
    settings = load_settings(Settings)
    configure_logging(settings.service_name, settings.log_level)
    engine = create_engine(settings.database_url.get_secret_value(), pool_size=5, max_overflow=0)
    nc = await nats.connect(settings.nats_url, name=settings.service_name)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows dev machines; containers are Linux
            signal.signal(sig, lambda *_: stop.set())
    try:
        await worker(settings, nc, make_sessionmaker(engine), stop)
    finally:
        await nc.drain()
        await engine.dispose()


def run(worker: Worker) -> None:
    asyncio.run(_run(worker))
