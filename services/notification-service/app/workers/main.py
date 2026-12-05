"""notification-service worker: outbox relay, event consumers and the scheduled jobs (expand, send,
digest flush, adapter check). `python -m app.workers.main`."""

import asyncio
import contextlib

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import jobs
from app.adapters.directory import HttpRecipientDirectory
from app.events.handlers import HANDLERS
from app.services import Services
from app.settings import Settings
from directupi_common.clock import Clock, SystemClock
from directupi_common.db import create_engine, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.settings import load_settings
from directupi_common.worker import Periodic, Subscription, run_worker


async def main() -> None:
    cfg = load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value(), pool_size=5, max_overflow=0)
    sessions = make_sessionmaker(engine)
    svc = Services.from_settings(cfg, sessions, SystemClock())

    def periodic(name: str, every: float, job: jobs.JobFn) -> Periodic:
        async def run(factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
            return await job(factory, clock, svc)

        return Periodic(name, run, every)

    try:
        await run_worker(
            service=cfg.service_name,
            nats_url=cfg.nats_url,
            factory=sessions,
            subscriptions=[Subscription(t, make(svc)) for t, make in HANDLERS.items()],
            periodic=[
                periodic("expand", 2, jobs.run_expand),
                periodic("send", 2, jobs.run_send),
                periodic("flush", 10, jobs.run_flush),
                periodic("adapter_alerts", 10, jobs.run_adapter_alerts),
            ],
        )
    finally:
        if isinstance(svc.directory, HttpRecipientDirectory):
            with contextlib.suppress(Exception):
                await svc.directory.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
