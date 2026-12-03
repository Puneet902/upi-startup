"""order-service worker: outbox relay, event consumers and the expiry / slot-release jobs.
`python -m app.workers.main`."""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.events.handlers import HANDLERS
from app.jobs import run_expiry, run_slot_release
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

    async def expire(factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
        return await run_expiry(svc, factory, clock)

    try:
        await run_worker(
            service=cfg.service_name,
            nats_url=cfg.nats_url,
            factory=sessions,
            subscriptions=[Subscription(t, make(svc)) for t, make in HANDLERS.items()],
            periodic=[
                Periodic("expire", expire, 5),
                Periodic("release_slot", run_slot_release, 60),
            ],
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
