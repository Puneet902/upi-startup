"""App factory: `uvicorn app.main:build_app --factory`."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from redis.asyncio import Redis

from app.gateway import Gateway
from app.idempotency import Idempotency
from app.introspection import Introspector
from app.ratelimit import RateLimiter
from app.routing import load
from app.settings import Settings
from directupi_common.clock import Clock, SystemClock
from directupi_common.logging import configure_logging
from directupi_common.otel import instrument_app, setup_tracing
from directupi_common.settings import load_settings
from directupi_common.web import create_app, mark_policy

PUBLIC_METHODS = ["GET", "POST", "PATCH", "DELETE", "OPTIONS"]


def routing_table() -> Callable[[], Awaitable[None]]:
    """Auth for /v1/* is decided per route by the reviewed routing table (routes.yaml)."""

    async def dependency() -> None:
        return None

    return mark_policy(dependency, "edge:routing-table")


def build_app(
    settings: Settings | None = None,
    *,
    redis: Any = None,  # noqa: ANN401 - redis.asyncio.Redis or a test double
    clock: Clock | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    cfg = settings or load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    clk = clock or SystemClock()
    upstreams = cfg.upstream_map()
    store = (
        redis
        if redis is not None
        else Redis.from_url(cfg.redis_url.get_secret_value(), socket_timeout=0.25)
    )
    introspector = Introspector(
        identity_url=upstreams["identity-service"],
        service_token=cfg.edge_service_token.get_secret_value(),
        cache=store,
        clock=clk,
        transport=transport,
    )
    gateway = Gateway(
        routes=load(set(upstreams)),
        upstreams=upstreams,
        introspector=introspector,
        limiter=RateLimiter(store, clk),
        idempotency=Idempotency(store),
        http=httpx.AsyncClient(transport=transport, follow_redirects=False),
        trusted_proxy_hops=cfg.trusted_proxy_hops,
        checkout_origins=frozenset(cfg.checkout_origins),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await gateway.http.aclose()
            await introspector.close()

    async def routes_loaded() -> None:
        if not gateway.routes:
            raise RuntimeError("routing table is empty")

    app = create_app(
        service_name=cfg.service_name, verifier=None, readiness_checks={"routes": routes_loaded}
    )
    app.router.lifespan_context = lifespan
    app.state.gateway = gateway

    @app.api_route(
        "/v1/{path:path}", methods=PUBLIC_METHODS, dependencies=[Depends(routing_table())]
    )
    async def public_api(request: Request, path: str) -> Response:
        return await gateway.handle(request)

    if cfg.otlp_endpoint:
        instrument_app(app, setup_tracing(cfg.service_name, otlp_endpoint=cfg.otlp_endpoint))
    return app
