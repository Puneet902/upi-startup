"""Who to notify. identity-service owns users and their (encrypted) emails; we ask it for the
verified, active members of one merchant with given roles. Addresses are held in memory only for the
duration of a send and never logged."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import httpx

log = logging.getLogger(__name__)
TIMEOUT_SECONDS = 3.0
SERVICE_TOKEN_HEADER = "x-service-token"  # noqa: S105  # nosec B105


class DirectoryError(Exception):
    """The directory could not answer. Callers keep the notification queued and retry (fail
    closed: a security notice is never dropped)."""


@dataclass(frozen=True)
class Recipient:
    user_id: str
    email: str
    role: str

    def __repr__(self) -> str:  # never let an address reach a log line through repr
        return f"Recipient(user_id={self.user_id!r}, role={self.role!r})"


class RecipientDirectory(Protocol):
    async def recipients(self, merchant_id: str, roles: Sequence[str]) -> list[Recipient]: ...


class HttpRecipientDirectory:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=TIMEOUT_SECONDS
        )
        self._token = token

    async def recipients(self, merchant_id: str, roles: Sequence[str]) -> list[Recipient]:
        try:
            response = await self._client.get(
                "/internal/recipients",
                params={"merchant_id": merchant_id, "roles": ",".join(roles)},
                headers={SERVICE_TOKEN_HEADER: self._token},
            )
            response.raise_for_status()
            body = response.json()
            return [
                Recipient(str(r["user_id"]), str(r["email"]), str(r["role"])) for r in body["data"]
            ]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            # Type only: the URL carries the merchant id and the body would carry addresses.
            log.warning("recipient directory unavailable", extra={"error": type(exc).__name__})
            raise DirectoryError(type(exc).__name__) from None

    async def aclose(self) -> None:
        await self._client.aclose()
