"""Database sessions with tenant context, RLS migration helpers and the standard tables (docs/03
§1).

Request handlers use `tenant_session`, which sets `app.merchant_id` / `app.livemode` with SET LOCAL
semantics for the transaction, so Postgres RLS enforces tenant + mode isolation a second time
(CLAUDE.md invariants 5, 6).
"""

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from directupi_common.ids import is_valid_id

_IDENT_RE = re.compile(r"[a-z_][a-z0-9_]{0,62}", re.ASCII)
_SET_CONTEXT = text(
    "SELECT set_config('app.merchant_id', :merchant_id, true), "
    "set_config('app.livemode', :livemode, true)"
)
# missing_ok + NULLIF: an unset setting, or the '' a pooled connection keeps after SET LOCAL ends,
# compares as NULL, so the policy matches no rows (fail closed) instead of raising a cast error.
_TENANT_PREDICATE = (
    "merchant_id = NULLIF(current_setting('app.merchant_id', true), '') "
    "AND livemode = NULLIF(current_setting('app.livemode', true), '')::boolean"
)


@dataclass(frozen=True, slots=True)
class TenantContext:
    merchant_id: str
    livemode: bool

    def __post_init__(self) -> None:
        if not isinstance(self.merchant_id, str) or not is_valid_id(self.merchant_id, "mer"):
            raise ValueError("merchant_id must be a mer_ ID")
        if not isinstance(self.livemode, bool):
            raise ValueError("livemode must be a bool")


def create_engine(url: str, *, pool_size: int = 10, max_overflow: int = 5) -> AsyncEngine:
    """Async engine for `postgresql+asyncpg://` URLs. URL from a SecretStr; never log it."""
    return create_async_engine(
        url, pool_size=pool_size, max_overflow=max_overflow, pool_pre_ping=True
    )


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def tenant_session(
    factory: async_sessionmaker[AsyncSession], ctx: TenantContext
) -> AsyncIterator[AsyncSession]:
    """One transaction scoped to a tenant and mode. Commits on success, rolls back on error."""
    async with factory() as session, session.begin():
        await session.execute(
            _SET_CONTEXT,
            {"merchant_id": ctx.merchant_id, "livemode": "true" if ctx.livemode else "false"},
        )
        yield session


@asynccontextmanager
async def worker_session(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """One transaction with no tenant context. RLS tables stay invisible unless the role has
    BYPASSRLS, which only worker deployments get (docs/03 §1); never use this in a request
    handler."""
    async with factory() as session, session.begin():
        yield session


def db_ready_check(engine: AsyncEngine) -> Callable[[], Awaitable[None]]:
    """Readiness check for /readyz: one round trip to the database."""

    async def check() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    return check


# --- RLS migration helpers (call from Alembic: for s in enable_tenant_rls_sql("orders"):
# op.execute(s)) ---


def _ident(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"unsafe SQL identifier {name!r}")
    return f'"{name}"'


def enable_tenant_rls_sql(table: str) -> list[str]:
    t = _ident(table)
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {t} "
        f"USING ({_TENANT_PREDICATE}) WITH CHECK ({_TENANT_PREDICATE})",
    ]


def disable_tenant_rls_sql(table: str) -> list[str]:
    t = _ident(table)
    return [
        f"DROP POLICY IF EXISTS tenant_isolation ON {t}",
        f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY",
    ]


# --- standard tables present in every service DB (docs/03 §1) ---


def add_standard_tables(metadata: MetaData) -> None:
    """Register outbox, inbox and idempotency_keys on a service's metadata (for Alembic
    autogenerate). `idempotency_keys` is a tenant table: enable RLS on it in the migration."""
    ts = DateTime(timezone=True)
    Table(
        "outbox",
        metadata,
        Column("id", Text, primary_key=True),  # = event_id; also the JetStream Nats-Msg-Id
        Column("event_type", Text, nullable=False),
        Column("subject", Text, nullable=False),
        Column("payload", JSONB, nullable=False),  # the full event envelope
        Column("created_at", ts, nullable=False),
        Column("next_attempt_at", ts, nullable=False),
        Column("published_at", ts),
        Column("attempts", Integer, nullable=False, server_default="0"),
        Column("last_error", Text),
        Index("outbox_pending", "next_attempt_at", postgresql_where=text("published_at IS NULL")),
    )
    Table(
        "inbox",
        metadata,
        Column("event_id", Text, primary_key=True),
        Column("received_at", ts, nullable=False),
    )
    Table(
        "idempotency_keys",
        metadata,
        Column("key", Text, nullable=False),
        Column("merchant_id", Text, nullable=False),
        Column("livemode", Boolean, nullable=False),
        Column("request_hash", Text, nullable=False),
        Column("response", JSONB),
        Column("status_code", Integer),
        Column("created_at", ts, nullable=False),
        PrimaryKeyConstraint("merchant_id", "livemode", "key"),
        Index("idempotency_keys_created_at", "created_at"),
    )
