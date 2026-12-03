"""Readiness: the database schema must be at this build's Alembic head before we take traffic."""

from collections.abc import Awaitable, Callable
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

SERVICE_ROOT = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    cfg = Config(str(SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_ROOT / "migrations"))
    return cfg


def expected_heads() -> set[str]:
    return set(ScriptDirectory.from_config(alembic_config()).get_heads())


def migrations_ready_check(engine: AsyncEngine) -> Callable[[], Awaitable[None]]:
    heads = expected_heads()

    async def check() -> None:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT version_num FROM alembic_version"))
            versions: list[str] = list(result.scalars().all())
            current = set(versions)
        if current != heads:
            raise RuntimeError("database schema is not at the expected migration head")

    return check
