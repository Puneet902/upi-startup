"""Edge idempotency (spec §2.5): every POST needs an Idempotency-Key. Same key + same request
replays the stored response for 24 h; a different request gets 422; a duplicate arriving while
the first is still running gets 409. The owning service also enforces keys in its database, so if
Redis is down the edge passes the request through (defence in depth, not a single point of
failure)."""

import json
import logging
from dataclasses import dataclass
from typing import Any

from directupi_common.errors import ApiError

log = logging.getLogger(__name__)
TTL_SECONDS = 24 * 3600
IN_FLIGHT_SECONDS = 60


@dataclass(frozen=True)
class Stored:
    status_code: int
    body: bytes
    content_type: str


def _name(livemode: bool, merchant_id: str, key: str) -> str:
    return f"edge:{'live' if livemode else 'test'}:idem:{merchant_id}:{key}"


class Idempotency:
    def __init__(self, store: Any) -> None:  # noqa: ANN401 - Redis, a test fake, or None
        self._store = store

    async def begin(
        self, *, livemode: bool, merchant_id: str, key: str, request_hash: str
    ) -> Stored | None:
        """None means: go ahead and call the upstream. A Stored value is the earlier response to
        replay."""
        if self._store is None:
            return None
        name = _name(livemode, merchant_id, key)
        marker = json.dumps({"state": "in_flight", "hash": request_hash})
        try:
            if await self._store.set(name, marker, nx=True, ex=IN_FLIGHT_SECONDS):
                return None
            raw = await self._store.get(name)
        except Exception as exc:
            log.warning(
                "idempotency store failed, passing through", extra={"error": type(exc).__name__}
            )
            return None
        if raw is None:  # expired between SET and GET: treat as new
            return None
        data = json.loads(raw)
        if data["hash"] != request_hash:
            raise ApiError("idempotency_key_reused", param="Idempotency-Key")
        if data["state"] == "in_flight":
            raise ApiError("idempotency_request_in_progress")
        return Stored(data["status_code"], data["body"].encode(), data["content_type"])

    async def complete(
        self,
        *,
        livemode: bool,
        merchant_id: str,
        key: str,
        request_hash: str,
        status_code: int,
        body: bytes,
        content_type: str,
    ) -> None:
        if self._store is None:
            return
        name = _name(livemode, merchant_id, key)
        try:
            if status_code >= 500:  # noqa: PLR2004 - server-side failures may be retried with the same key
                await self._store.delete(name)
                return
            record = {
                "state": "done",
                "hash": request_hash,
                "status_code": status_code,
                "body": body.decode("utf-8", errors="replace"),
                "content_type": content_type,
            }
            await self._store.set(name, json.dumps(record), ex=TTL_SECONDS)
        except Exception as exc:
            log.warning(
                "idempotency store failed on completion", extra={"error": type(exc).__name__}
            )
