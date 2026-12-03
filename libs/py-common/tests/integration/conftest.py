"""Real-Postgres fixtures. Postgres comes from `DU_TEST_PG_DSN` (a superuser SQLAlchemy URL, e.g.
`postgresql+asyncpg://postgres@127.0.0.1:55432/postgres`) or, if unset, a Testcontainers
`postgres:16`. Without either the tests skip locally but FAIL when `CI` is set, so CI can never
pass by skipping. Tests run as a separate NOSUPERUSER role so Row-Level Security actually
applies."""

import os
import secrets
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy import BigInteger, Boolean, Column, MetaData, Table, Text, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from directupi_common.db import add_standard_tables, enable_tenant_rls_sql, make_sessionmaker
from directupi_common.scheduler import add_scheduler_table

metadata = MetaData()
add_standard_tables(metadata)
add_scheduler_table(metadata)
widgets = Table(
    "widgets",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("qty", BigInteger, nullable=False),
)
RLS_TABLES = ("widgets", "idempotency_keys")
ALL_TABLES = ("widgets", "idempotency_keys", "outbox", "inbox", "scheduled_jobs")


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


@pytest.fixture(scope="session")
async def databases(admin_dsn: str) -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    """Create a fresh database + runtime role; yield (admin_engine, app_engine)."""
    suffix = secrets.token_hex(4)
    db_name, role = f"du_test_{suffix}", f"du_app_{suffix}"
    password = secrets.token_urlsafe(24)  # generated per run; never a fixture literal
    root = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    async with root.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        await conn.execute(
            text(f"CREATE ROLE \"{role}\" LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'")
        )
    base = make_url(admin_dsn).set(database=db_name)
    admin = create_async_engine(base)
    async with admin.begin() as conn:
        await conn.run_sync(metadata.create_all)
        for table in RLS_TABLES:
            for stmt in enable_tenant_rls_sql(table):
                await conn.execute(text(stmt))
        await conn.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
        await conn.execute(
            text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"')
        )
        await conn.execute(
            text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"')
        )
    app = create_async_engine(base.set(username=role, password=password))
    try:
        yield admin, app
    finally:
        await app.dispose()
        await admin.dispose()
        async with root.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
            await conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        await root.dispose()


@pytest.fixture
async def admin_factory(databases: tuple[AsyncEngine, AsyncEngine]) -> async_sessionmaker:  # type: ignore[type-arg]
    admin, _ = databases
    async with admin.begin() as conn:
        await conn.execute(text("TRUNCATE " + ", ".join(ALL_TABLES)))
    return make_sessionmaker(admin)


@pytest.fixture
def app_factory(
    databases: tuple[AsyncEngine, AsyncEngine],
    admin_factory: async_sessionmaker,  # type: ignore[type-arg]  # requested only so tables are truncated first
) -> async_sessionmaker:  # type: ignore[type-arg]
    return make_sessionmaker(databases[1])
