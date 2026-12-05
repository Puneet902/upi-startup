"""Real Postgres: `DU_TEST_PG_DSN` (superuser SQLAlchemy URL) or Testcontainers `postgres:16`. Skips
locally without either, fails when `CI` is set. Schema comes from the real Alembic migrations."""

import importlib.util
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import ModuleType

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.repo.migrations import alembic_config
from directupi_common.testing import TemporaryDatabase, temporary_database
from tests.helpers import Harness, harness

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0001_initial.py"


def migration_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ledger_0001", MIGRATION)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the migration")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        # temporary_database grants the runtime role blanket table privileges AFTER migrating. A
        # deployment's grants happen before the migration revokes them, so repeat the revoke here to
        # give the runtime role the privileges it really has (test_append_only checks the migration
        # itself against default privileges).
        async with database.admin.begin() as conn:
            for stmt in migration_module().revoke_statements():
                await conn.execute(text(stmt))
            assert (
                await conn.execute(text("SELECT count(*) FROM alembic_version"))
            ).scalar_one() == 1
        yield database


@pytest.fixture
async def h(db: TemporaryDatabase) -> AsyncIterator[Harness]:
    """ledger-service on a fresh database, running as the NOBYPASSRLS runtime role."""
    async with harness(db) as running:
        yield running
