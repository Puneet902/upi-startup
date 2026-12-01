"""Real Postgres: `DU_TEST_PG_DSN` (superuser SQLAlchemy URL) or Testcontainers `postgres:16`. Skips
locally without either, fails when `CI` is set. Schema comes from the real Alembic migrations."""

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.repo.migrations import alembic_config
from directupi_common.testing import TemporaryDatabase, temporary_database
from tests.helpers import Harness, build, running


def unavailable(reason: str) -> None:
    if os.environ.get("CI"):
        pytest.fail(f"integration dependency unavailable in CI: {reason}")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def admin_dsn() -> Iterator[str]:
    dsn = os.environ.get("DU_TEST_PG_DSN")
    if dsn:
        yield dsn
        return
    try:
        from testcontainers.postgres import PostgresContainer

        container = PostgresContainer("postgres:16-alpine", driver="asyncpg")
        container.start()
    except Exception as exc:  # any Docker failure: no Postgres here
        unavailable(f"no DU_TEST_PG_DSN and Docker/Testcontainers failed: {type(exc).__name__}")
        return
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


async def migrate(conn: AsyncConnection) -> None:
    def upgrade(sync_conn: object) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

    await conn.run_sync(upgrade)


@pytest.fixture
async def db(admin_dsn: str) -> AsyncIterator[TemporaryDatabase]:
    async with temporary_database(admin_dsn, migrate) as database:
        async with database.admin.begin() as conn:
            assert (
                await conn.execute(text("SELECT count(*) FROM alembic_version"))
            ).scalar_one() == 1
        yield database


@pytest.fixture
async def h(db: TemporaryDatabase) -> AsyncIterator[Harness]:
    """identity-service on a fresh database, running as the NOBYPASSRLS runtime role."""
    harness = build(db.app_url.render_as_string(hide_password=False))
    async with running(harness.app):
        yield harness
        for client in harness.clients:
            await client.aclose()
