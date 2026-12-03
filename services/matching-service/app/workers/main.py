"""matching-service worker: outbox relay + event consumers. `python -m app.workers.main`."""

import asyncio

from app.events.handlers import HANDLERS, make_retry_handler
from app.repo.matching import RETRY_KIND
from app.services import Services
from app.settings import Settings
from directupi_common.clock import SystemClock
from directupi_common.db import create_engine, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.scheduler import run_due
from directupi_common.settings import load_settings
from directupi_common.worker import Periodic, Subscription, run_worker


async def main() -> None:
    cfg = load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value(), pool_size=5, max_overflow=0)
    sessions = make_sessionmaker(engine)
    svc = Services.from_settings(cfg, sessions, SystemClock())
    retry = make_retry_handler(svc)
    try:
        await run_worker(
            service=cfg.service_name,
            nats_url=cfg.nats_url,
            factory=sessions,
            subscriptions=[Subscription(t, make(svc)) for t, make in HANDLERS.items()],
            periodic=[
                Periodic(
                    RETRY_KIND,
                    lambda f, c: run_due(f, c, RETRY_KIND, retry),
                    every_seconds=10,
                )
            ],
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
