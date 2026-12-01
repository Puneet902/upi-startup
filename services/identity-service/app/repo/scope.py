"""Transactions with identity's RLS settings (migration 0001), all transaction-local."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_ALLOWED = frozenset({"merchant_id", "livemode", "user_id", "key_id", "invite_token_hash"})
_SET = text("SELECT set_config(:name, :value, true)")


@asynccontextmanager
async def scoped(
    factory: async_sessionmaker[AsyncSession], **settings: str | bool | None
) -> AsyncIterator[AsyncSession]:
    """One transaction; `scoped(f, merchant_id=..., livemode=False, user_id=...)` sets `app.<name>`.
    With no settings the merchant-scoped tables are invisible (fail closed)."""
    unknown = set(settings) - _ALLOWED
    if unknown:
        raise ValueError(f"unknown RLS settings {sorted(unknown)}")
    async with factory() as session, session.begin():
        for name, value in settings.items():
            if value is None:
                continue
            rendered = ("true" if value else "false") if isinstance(value, bool) else value
            await session.execute(_SET, {"name": f"app.{name}", "value": rendered})
        yield session
