"""Alembic environment. Runs on a connection handed in by tests (`config.attributes["connection"]`)
or on its own async engine built from DU_DATABASE_URL (the migration user, never the runtime
role)."""

import asyncio
import os

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.repo.tables import metadata

config = context.config


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    url = os.environ.get("DU_DATABASE_URL")
    if not url:
        raise SystemExit("DU_DATABASE_URL is required to run migrations")
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        await conn.run_sync(_run)
        await conn.commit()
    await engine.dispose()


given = config.attributes.get("connection")
if given is not None:
    _run(given)
else:
    asyncio.run(_run_async())
