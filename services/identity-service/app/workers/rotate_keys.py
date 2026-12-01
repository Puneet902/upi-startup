"""Signing-key rotation: `python -m app.workers.rotate_keys` (run daily as a CronJob; it only acts
when the newest key is 30 days old). API pods pick up new keys within 5 minutes."""

import asyncio

from app.main import build_services
from app.settings import Settings
from directupi_common.db import create_engine, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.settings import load_settings


async def main() -> None:
    cfg = load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value(), pool_size=1, max_overflow=0)
    try:
        await build_services(cfg, make_sessionmaker(engine)).keys.rotate_if_due()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
