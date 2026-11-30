import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from directupi_common.testing import temporary_database

pytestmark = pytest.mark.integration


async def test_temporary_database_role_is_restricted(admin_dsn: str) -> None:
    async def setup(conn: AsyncConnection) -> None:
        await conn.execute(text("CREATE TABLE t (id int)"))

    async with temporary_database(admin_dsn, setup) as db:
        async with db.app.connect() as conn:
            row = (
                await conn.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).one()
            assert row == (False, False)
            await conn.execute(text("INSERT INTO t VALUES (1)"))
            with pytest.raises(DBAPIError):
                await conn.execute(text("CREATE ROLE sneaky"))
        name = db.app_url.database
    async with temporary_database(admin_dsn, setup) as other:
        assert other.app_url.database != name
