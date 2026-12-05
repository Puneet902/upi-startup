"""ledger-service worker: outbox relay, event consumers and the anchor/verify jobs.
`python -m app.workers.main`."""

import asyncio

from app.events.handlers import HANDLERS
from app.jobs import anchor_chains, verify_all
from app.services import Services
from app.settings import Settings
from directupi_common.clock import SystemClock
from directupi_common.db import create_engine, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.settings import load_settings
from directupi_common.worker import Periodic, Subscription, run_worker

HOUR = 3600.0
DAY = 24 * HOUR


async def main() -> None:
    cfg = load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value(), pool_size=5, max_overflow=0)
    sessions = make_sessionmaker(engine)
    svc = Services.from_settings(cfg, sessions, SystemClock())

    async def anchor(_factory: object, _clock: object) -> int:
        return await anchor_chains(svc)

    async def verify(_factory: object, _clock: object) -> int:
        return await verify_all(svc)

    try:
        await run_worker(
            service=cfg.service_name,
            nats_url=cfg.nats_url,
            factory=sessions,
            subscriptions=[Subscription(t, make(svc)) for t, make in HANDLERS.items()],
            periodic=[Periodic("anchor", anchor, HOUR), Periodic("verify", verify, DAY)],
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
