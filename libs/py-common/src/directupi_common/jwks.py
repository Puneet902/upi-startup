"""Keep a service's internal-JWT verifier in step with identity-service's rotating keys.

identity-service publishes its public keys at `/.well-known/jwks.json` and rotates them (identity
spec §3). `attach_jwks_refresh(app, url, ...)` loads them at startup and every `interval` seconds.
Until the first successful load the app has no verifier, so every protected route fails closed (500)
and `/readyz` reports `jwks` not ready. A failed refresh keeps the last good keys (a short identity
outage must not take every service down).
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI

from directupi_common.auth import InternalJwtVerifier, keys_from_jwks
from directupi_common.clock import Clock, SystemClock

log = logging.getLogger(__name__)
MAX_BYTES = 64 * 1024

Fetcher = Callable[[str], dict[str, Any]]


def _check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("JWKS URL must be http(s)://host/...")
    return url


def http_fetch(url: str, timeout: float = 3.0) -> dict[str, Any]:
    """GET the JWKS document (cluster-internal URL from settings, never from input)."""
    request = Request(_check_url(url), headers={"accept": "application/json"})  # noqa: S310
    with urlopen(request, timeout=timeout) as response:  # noqa: S310  # nosec B310 - scheme checked
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("JWKS document too large")
    doc: dict[str, Any] = json.loads(body)
    return doc


async def load_keys(url: str, fetch: Fetcher = http_fetch) -> dict[str, Ed25519PublicKey]:
    keys = keys_from_jwks(await asyncio.to_thread(fetch, url))
    if not keys:
        raise ValueError("JWKS has no usable keys")
    return keys


def attach_jwks_refresh(
    app: FastAPI,
    url: str,
    *,
    audience: str,
    clock: Clock | None = None,
    interval: float = 300.0,
    retry: float = 2.0,
    fetch: Fetcher = http_fetch,
) -> None:
    _check_url(url)
    clk = clock or SystemClock()
    inner = app.router.lifespan_context

    async def refresh() -> None:
        app.state.internal_jwt_verifier = InternalJwtVerifier(
            await load_keys(url, fetch), audience=audience, clock=clk
        )

    async def loop() -> None:
        while True:
            loaded = getattr(app.state, "internal_jwt_verifier", None) is not None
            try:
                await refresh()
                loaded = True
            except Exception as exc:  # keep the last good keys; retry soon while we have none
                log.error("JWKS refresh failed", extra={"error": type(exc).__name__})
            await asyncio.sleep(interval if loaded else retry)

    async def ready() -> None:
        if getattr(app.state, "internal_jwt_verifier", None) is None:
            raise RuntimeError("internal JWT keys not loaded yet")

    app.state.readiness_checks["jwks"] = ready

    @asynccontextmanager
    async def lifespan(a: FastAPI) -> AsyncIterator[Any]:
        task = asyncio.create_task(loop())
        try:
            async with inner(a) as state:
                yield state
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app.router.lifespan_context = lifespan
