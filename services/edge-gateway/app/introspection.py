"""API-key authentication via identity-service, cached in Redis for at most 60 s (edge spec §2.2).

Cache layout: one Redis hash per key id, `edge:{test|live}:intro:{key_id}`, with a field per
`{sha256(raw key)}:{audience}`, so a revocation purges everything for that key with a single DEL.
The raw key is never stored. If identity-service is down, cached entries keep working until their
TTL; unknown keys get 503. If Redis is down, every request is introspected (slower, never less
safe).
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from directupi_common.clock import Clock
from directupi_common.errors import ApiError

log = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 60
INTROSPECT_TIMEOUT = 2.0


@dataclass(frozen=True)
class Principal:
    key_id: str
    merchant_id: str
    livemode: bool
    kind: str
    scopes: tuple[str, ...]
    ip_allowlist: tuple[str, ...]
    token: str


def cache_name(livemode: bool, key_id: str) -> str:
    return f"edge:{'live' if livemode else 'test'}:intro:{key_id}"


def _field(raw_key: str, audience: str) -> str:
    return f"{hashlib.sha256(raw_key.encode()).hexdigest()}:{audience}"


class Introspector:
    def __init__(
        self,
        *,
        identity_url: str,
        service_token: str,
        cache: Any,  # noqa: ANN401 - redis.asyncio.Redis, a test fake, or None
        clock: Clock,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{identity_url}/internal/introspect"
        self._token = service_token
        self.cache = cache
        self._clock = clock
        self._http = httpx.AsyncClient(transport=transport, timeout=INTROSPECT_TIMEOUT)

    async def close(self) -> None:
        await self._http.aclose()

    async def _cached(self, name: str, field: str) -> Principal | None:
        if self.cache is None:
            return None
        try:
            raw = await self.cache.hget(name, field)
        except Exception as exc:  # Redis trouble: fall through to identity-service
            log.warning("introspection cache read failed", extra={"error": type(exc).__name__})
            return None
        if raw is None:
            return None
        data = json.loads(raw)
        return Principal(
            **{**data, "scopes": tuple(data["scopes"]), "ip_allowlist": tuple(data["ip_allowlist"])}
        )

    async def _store(
        self, name: str, field: str, principal: Principal, valid_until: str | None
    ) -> None:
        if self.cache is None:
            return
        ttl = CACHE_TTL_SECONDS
        if valid_until is not None:  # a rolled key with a grace period: never cache past its end
            remaining = int(
                (datetime.fromisoformat(valid_until) - self._clock.now()).total_seconds()
            )
            ttl = max(1, min(ttl, remaining))
        payload = {
            **principal.__dict__,
            "scopes": list(principal.scopes),
            "ip_allowlist": list(principal.ip_allowlist),
        }
        try:
            await self.cache.hset(name, field, json.dumps(payload))
            await self.cache.expire(name, ttl)
        except Exception as exc:
            log.warning("introspection cache write failed", extra={"error": type(exc).__name__})

    async def authenticate(
        self, raw_key: str, *, livemode: bool, key_id: str, audience: str
    ) -> Principal:
        name, field = cache_name(livemode, key_id), _field(raw_key, audience)
        cached = await self._cached(name, field)
        if cached is not None:
            return cached
        try:
            resp = await self._http.post(
                self._url,
                json={"key": raw_key, "audience": audience},
                headers={"x-service-token": self._token},
            )
        except httpx.HTTPError:
            raise ApiError(
                "service_unavailable"
            ) from None  # identity down and nothing cached: fail closed
        if resp.status_code != 200:  # noqa: PLR2004
            log.error("introspection failed", extra={"status": resp.status_code})
            raise ApiError("service_unavailable")
        body: dict[str, Any] = resp.json()
        if not body.get("active"):
            reason = body.get("reason")
            if reason == "revoked":
                raise ApiError("api_key_revoked")
            if reason == "merchant_suspended":
                raise ApiError("merchant_suspended")
            raise ApiError("invalid_api_key")
        principal = Principal(
            key_id=body["key_id"],
            merchant_id=body["merchant_id"],
            livemode=bool(body["livemode"]),
            kind=body["kind"],
            scopes=tuple(body["scopes"]),
            ip_allowlist=tuple(body["ip_allowlist"]),
            token=body["token"],
        )
        await self._store(name, field, principal, body.get("valid_until"))
        return principal

    async def purge(self, livemode: bool, key_id: str) -> None:
        """Called on apikey.revoked: the next request for this key goes to identity-service."""
        if self.cache is not None:
            await self.cache.delete(cache_name(livemode, key_id))
