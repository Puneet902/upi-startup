"""Test helpers for services. Never imported by production code paths.

`temporary_database` creates a fresh database and a NOSUPERUSER NOBYPASSRLS role (random password),
lets the caller build the schema as the admin (e.g. run Alembic), grants the role table access, and
drops both at the end, so integration tests exercise real RLS exactly as the runtime role sees it.
"""

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine


@dataclass(frozen=True)
class TemporaryDatabase:
    admin: AsyncEngine  # superuser on the temporary database (BYPASSRLS): setup and assertions only
    app: AsyncEngine  # runtime role: RLS applies
    app_url: URL
    role: str


@asynccontextmanager
async def temporary_database(
    admin_dsn: str, setup: Callable[[AsyncConnection], Awaitable[None]]
) -> AsyncIterator[TemporaryDatabase]:
    suffix = secrets.token_hex(4)
    db_name, role = f"du_test_{suffix}", f"du_app_{suffix}"
    password = secrets.token_urlsafe(24)
    root = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    async with root.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        await conn.execute(
            text(f"CREATE ROLE \"{role}\" LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'")
        )
    base = make_url(admin_dsn).set(database=db_name)
    admin = create_async_engine(base)
    async with admin.begin() as conn:
        await setup(conn)
        await conn.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
        await conn.execute(
            text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"')
        )
    app_url = base.set(username=role, password=password)
    app = create_async_engine(app_url)
    try:
        yield TemporaryDatabase(admin=admin, app=app, app_url=app_url, role=role)
    finally:
        await app.dispose()
        await admin.dispose()
        async with root.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
            await conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        await root.dispose()
