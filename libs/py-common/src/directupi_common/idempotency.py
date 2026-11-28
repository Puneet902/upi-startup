"""Idempotency keys for mutating APIs (docs/04 §2): same key + same request -> same response for 24
h; same key + different request -> 422 `idempotency_key_reused`.

Call `begin` and `complete` inside the same `tenant_session` as the business change, so the key, the
change and the stored response commit or roll back together. A concurrent request with the same key
blocks on the primary key until the first transaction ends, then replays its response (or proceeds
if it rolled back).
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Boolean, Integer, Text, column, delete, select, table, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import DateTime

from directupi_common.clock import Clock, SystemClock
from directupi_common.db import TenantContext
from directupi_common.errors import ApiError

MAX_KEY_LENGTH = 255
DEFAULT_TTL = timedelta(hours=24)
_KEY_RE = re.compile(r"[\x21-\x7e]{1,255}")  # printable ASCII, no spaces

IDEMPOTENCY_KEYS = table(
    "idempotency_keys",
    column("key", Text),
    column("merchant_id", Text),
    column("livemode", Boolean),
    column("request_hash", Text),
    column("response", JSONB),
    column("status_code", Integer),
    column("created_at", DateTime(timezone=True)),
)
_T = IDEMPOTENCY_KEYS.c


@dataclass(frozen=True, slots=True)
class Proceed:
    """First time this key is seen (or it expired): run the request, then call `complete`."""


@dataclass(frozen=True, slots=True)
class Replay:
    """Already handled: return this stored response without doing anything."""

    status_code: int
    response: dict[str, Any]


def validate_idempotency_key(key: str) -> str:
    if not key:
        raise ApiError("idempotency_key_missing")
    if not _KEY_RE.fullmatch(key):
        raise ApiError("invalid_idempotency_key", param="Idempotency-Key")
    return key


def request_fingerprint(method: str, path: str, body: bytes) -> str:
    digest = hashlib.sha256(f"{method.upper()}\n{path}\n".encode())
    digest.update(body)
    return digest.hexdigest()


def _pk(ctx: TenantContext, key: str) -> tuple[Any, ...]:
    return (_T.merchant_id == ctx.merchant_id, _T.livemode == ctx.livemode, _T.key == key)


class IdempotencyStore:
    def __init__(self, *, clock: Clock | None = None, ttl: timedelta = DEFAULT_TTL) -> None:
        self._clock = clock or SystemClock()
        self.ttl = ttl

    async def begin(
        self, session: AsyncSession, ctx: TenantContext, key: str, request_hash: str
    ) -> Proceed | Replay:
        validate_idempotency_key(key)
        now = self._clock.now()
        inserted = await session.execute(
            insert(IDEMPOTENCY_KEYS)
            .values(
                key=key,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                request_hash=request_hash,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["merchant_id", "livemode", "key"])
            .returning(_T.key)
        )
        if inserted.first() is not None:
            return Proceed()

        cutoff = now - self.ttl
        reclaimed = await session.execute(
            update(IDEMPOTENCY_KEYS)
            .where(*_pk(ctx, key), _T.created_at <= cutoff)
            .values(request_hash=request_hash, response=None, status_code=None, created_at=now)
            .returning(_T.key)
        )
        if reclaimed.first() is not None:
            return Proceed()

        row = (
            await session.execute(
                select(_T.request_hash, _T.status_code, _T.response).where(*_pk(ctx, key))
            )
        ).first()
        if row is None:
            raise RuntimeError(
                "idempotency key vanished during lookup"
            )  # purge raced us; caller retries
        if row.request_hash != request_hash:
            raise ApiError("idempotency_key_reused", param="Idempotency-Key")
        if row.status_code is None:
            raise RuntimeError(
                "idempotency key was committed but never completed (missing complete())"
            )
        return Replay(status_code=row.status_code, response=row.response)

    async def complete(
        self,
        session: AsyncSession,
        ctx: TenantContext,
        key: str,
        status_code: int,
        response: dict[str, Any],
    ) -> None:
        result = await session.execute(
            update(IDEMPOTENCY_KEYS)
            .where(*_pk(ctx, key), _T.status_code.is_(None))
            .values(status_code=status_code, response=response)
            .returning(_T.key)
        )
        if result.first() is None:
            raise RuntimeError(
                "complete() called without a matching begin() -> Proceed in this transaction"
            )

    async def purge_expired(self, session: AsyncSession) -> int:
        """Delete expired keys across all tenants. Worker-only (needs a BYPASSRLS role)."""
        cutoff = self._clock.now() - self.ttl
        result = await session.execute(
            delete(IDEMPOTENCY_KEYS).where(_T.created_at <= cutoff).returning(_T.key)
        )
        return len(result.all())
