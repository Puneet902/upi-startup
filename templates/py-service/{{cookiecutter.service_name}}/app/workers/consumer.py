"""Event consumer worker: `python -m app.workers.consumer`."""

import asyncio

from nats.aio.client import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.events.handlers import on_note_created
from app.settings import DOMAIN, Settings
from app.workers.common import run
from app.workers.relay import STREAM, SUBJECTS
from directupi_common.consumer import ensure_stream, run_consumer


async def consume(
    settings: Settings,
    nc: Client,
    sessions: async_sessionmaker[AsyncSession],
    stop: asyncio.Event,
) -> None:
    js = nc.jetstream()
    await ensure_stream(js, STREAM, SUBJECTS)
    await ensure_stream(js, "DLQ", ["dlq.>"])
    await run_consumer(
        js,
        stream=STREAM,
        durable=f"{settings.service_name}-note-created",
        subject=f"*.{DOMAIN}.note_created",
        dlq_subject=f"dlq.{settings.service_name}",
        factory=sessions,
        handler=on_note_created,
        stop=stop,
    )


if __name__ == "__main__":
    run(consume)
