"""Outbox relay worker: `python -m app.workers.relay`."""

import asyncio

from nats.aio.client import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.settings import DOMAIN, Settings
from app.workers.common import run
from directupi_common.consumer import ensure_stream
from directupi_common.outbox import JetStreamPublisher, OutboxRelay

STREAM = DOMAIN.upper()
SUBJECTS = [f"test.{DOMAIN}.>", f"live.{DOMAIN}.>"]


async def relay(
    settings: Settings,
    nc: Client,
    sessions: async_sessionmaker[AsyncSession],
    stop: asyncio.Event,
) -> None:
    js = nc.jetstream()
    await ensure_stream(js, STREAM, SUBJECTS)
    await OutboxRelay(sessions, JetStreamPublisher(js)).run(stop)


if __name__ == "__main__":
    run(relay)
