"""FastAPI building blocks every service uses: app factory, route policies, health and metrics
endpoints, request IDs, security headers and error shaping (docs/02-services/README.md, docs/06
§3.2).

Every route must declare exactly how it is authorised by depending on `public()`,
`cluster_internal()` or `require_scopes(...)`. `assert_routes_have_policy(app)` fails a test if any
route forgets.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any, Protocol

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute, iter_route_contexts
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from directupi_common.auth import AuthError, InternalClaims, InternalJwtVerifier, Role
from directupi_common.errors import ApiError, internal_error
from directupi_common.ids import RandomIdGenerator, is_valid_id
from directupi_common.logging import bind_log_context, log_context

log = logging.getLogger(__name__)

POLICY_ATTR = "__directupi_policy__"
ReadinessCheck = Callable[[], Awaitable[None]]
_IDS = RandomIdGenerator()

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
}


# --- policies ---


def mark_policy[F: Callable[..., Any]](dependency: F, name: str) -> F:
    """Tag a FastAPI dependency as an auth policy, so `assert_routes_have_policy` can see it.
    Services that authenticate differently (identity-service session cookies) use this for their
    own policies."""
    setattr(dependency, POLICY_ATTR, name)
    return dependency


_mark = mark_policy
STEP_UP_WINDOW = timedelta(minutes=10)


def public() -> Callable[[], Awaitable[None]]:
    """No authentication. Only for probes and genuinely public resources."""

    async def dependency() -> None:
        return None

    return _mark(dependency, "public")


def cluster_internal() -> Callable[[Request], Awaitable[None]]:
    """Refuse requests that came through a proxy/ingress. Network policy is the primary control."""

    async def dependency(request: Request) -> None:
        if "x-forwarded-for" in request.headers or "forwarded" in request.headers:
            raise ApiError("resource_missing")

    return _mark(dependency, "cluster_internal")


def _authenticate(request: Request) -> InternalClaims:
    verifier: InternalJwtVerifier | None = getattr(request.app.state, "internal_jwt_verifier", None)
    if verifier is None:
        raise RuntimeError("no internal JWT verifier configured")  # fail closed -> 500
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError("invalid_internal_token")
    try:
        claims = verifier.verify(token.strip())
    except AuthError as exc:
        log.warning("internal token rejected", extra={"reason": str(exc)})
        raise ApiError("invalid_internal_token") from None
    header_merchant = request.headers.get("x-merchant-id")
    header_livemode = request.headers.get("x-livemode")
    if header_merchant is not None and header_merchant != claims.merchant_id:
        raise ApiError("invalid_internal_token")
    if header_livemode is not None and header_livemode != ("true" if claims.livemode else "false"):
        raise ApiError("invalid_internal_token")
    bind_log_context(merchant_id=claims.merchant_id, livemode=claims.livemode)
    return claims


def require_scopes(*scopes: str) -> Callable[[Request], Awaitable[InternalClaims]]:
    """Valid internal JWT for this service, carrying every listed scope. Returns the claims."""
    needed = frozenset(scopes)

    async def dependency(request: Request) -> InternalClaims:
        claims = _authenticate(request)
        if not needed <= set(claims.scopes):
            raise ApiError("insufficient_scope")
        request.state.principal = claims
        return claims

    return _mark(dependency, "scopes:" + ",".join(sorted(needed)))


def require_role(
    *roles: Role, recent_2fa: bool = False
) -> Callable[[Request], Awaitable[InternalClaims]]:
    """A dashboard user (internal JWT with actor_type "user") holding one of `roles`. With
    `recent_2fa`, the user must also have completed 2FA within the last 10 minutes (step-up,
    identity spec §3)."""
    allowed = frozenset(roles)

    async def dependency(request: Request) -> InternalClaims:
        claims = _authenticate(request)
        if claims.actor_type != "user" or claims.role not in allowed:
            raise ApiError("insufficient_scope")
        if recent_2fa:
            verifier: InternalJwtVerifier = request.app.state.internal_jwt_verifier
            now = int(verifier.clock.now().timestamp())
            if claims.mfa_at is None or now - claims.mfa_at > STEP_UP_WINDOW.total_seconds():
                raise ApiError("step_up_required")
        request.state.principal = claims
        return claims

    suffix = "+recent_2fa" if recent_2fa else ""
    return mark_policy(dependency, "roles:" + ",".join(sorted(allowed)) + suffix)


def require_recent_2fa(*roles: Role) -> Callable[[Request], Awaitable[InternalClaims]]:
    """Shorthand for `require_role(*roles, recent_2fa=True)` (docs/06 §3.2)."""
    return require_role(*roles, recent_2fa=True)


def _policies(dependant: Dependant) -> list[str]:
    found: list[str] = []
    for dep in dependant.dependencies:
        name = getattr(dep.call, POLICY_ATTR, None)
        if isinstance(name, str):
            found.append(name)
        found.extend(_policies(dep))
    return found


def route_policies(app: FastAPI) -> dict[tuple[str, str], list[str]]:
    """(method, path) -> policies, for authz-matrix tests."""
    out: dict[tuple[str, str], list[str]] = {}
    # iter_route_contexts flattens included routers and merges router-level dependencies.
    for ctx in iter_route_contexts(app.routes):
        if not isinstance(ctx.original_route, APIRoute):
            continue
        dependant: Dependant | None = getattr(ctx, "dependant", None)
        policies = _policies(dependant) if dependant is not None else []
        for method in sorted(ctx.methods or ()):
            out[(method, str(ctx.path))] = policies
    return out


def assert_routes_have_policy(app: FastAPI) -> None:
    missing = sorted(f"{m} {p}" for (m, p), pols in route_policies(app).items() if not pols)
    if missing:
        raise AssertionError(f"routes without an auth policy: {', '.join(missing)}")


# --- middleware: request id, log context, security headers, metrics, last-resort 500 ---


class _Metrics:
    def __init__(self, registry: CollectorRegistry) -> None:
        self.requests = Counter(
            "http_requests", "HTTP requests", ["method", "route", "status"], registry=registry
        )
        self.latency = Histogram(
            "http_request_duration_seconds", "HTTP latency", ["method", "route"], registry=registry
        )


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, metrics: _Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        inbound = Headers(scope=scope).get("x-request-id", "")
        request_id = inbound if is_valid_id(inbound, "req") else _IDS.new("req")
        scope.setdefault("state", {})["request_id"] = request_id
        status = 500
        started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = request_id
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        t0 = time.perf_counter()
        with log_context(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                log.exception("unhandled error")
                if started:
                    raise
                body = internal_error().to_body(request_id)
                await JSONResponse(body, status_code=500)(scope, receive, send_wrapper)
            finally:
                route = getattr(scope.get("route"), "path", "unmatched")
                method = scope.get("method", "")
                self.metrics.requests.labels(method, route, str(status)).inc()
                self.metrics.latency.labels(method, route).observe(time.perf_counter() - t0)


# --- error handlers ---


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "")) or _IDS.new("req")


async def _api_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, ApiError):
        raise TypeError("handler registered for ApiError only")
    return JSONResponse(
        exc.to_body(_request_id(request)), status_code=exc.http_status, headers=exc.headers or None
    )


async def _validation_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):
        raise TypeError("handler registered for RequestValidationError only")
    errors = exc.errors()
    extra = next((e for e in errors if e.get("type") == "extra_forbidden"), None)
    chosen = extra or (errors[0] if errors else {"loc": ()})
    loc = chosen.get("loc", ())
    param = str(loc[-1]) if len(loc) > 1 else None
    code = "unknown_field" if extra is not None else "invalid_parameter"
    return await _api_error(request, ApiError(code, param=param))


async def _http_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        raise TypeError("handler registered for StarletteHTTPException only")
    if exc.status_code in (404, 405):
        code = "resource_missing"  # don't reveal which methods exist
    elif 400 <= exc.status_code < 500:  # noqa: PLR2004
        code = "invalid_parameter"
    else:
        code = "internal_error"
    return await _api_error(request, ApiError(code))


# --- health ---


class _Connected(Protocol):
    @property
    def is_connected(self) -> bool: ...


def nats_ready_check(client: _Connected) -> ReadinessCheck:
    async def check() -> None:
        if not client.is_connected:
            raise ConnectionError("NATS not connected")

    return check


def _health_router(registry: CollectorRegistry) -> APIRouter:
    router = APIRouter()

    @router.get("/healthz", dependencies=[Depends(public())], include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz", dependencies=[Depends(public())], include_in_schema=False)
    async def readyz(request: Request) -> Response:
        checks: Mapping[str, ReadinessCheck] = request.app.state.readiness_checks
        timeout: float = request.app.state.readiness_timeout

        async def run(name: str, check: ReadinessCheck) -> tuple[str, bool]:
            try:
                await asyncio.wait_for(check(), timeout=timeout)
            except Exception as exc:
                log.warning(
                    "readiness check failed", extra={"check": name, "error": type(exc).__name__}
                )
                return name, False
            return name, True

        results = await asyncio.gather(*(run(n, c) for n, c in checks.items()))
        ok = all(passed for _, passed in results)
        body = {
            "status": "ok" if ok else "unavailable",
            "checks": {name: "ok" if passed else "failed" for name, passed in results},
        }
        return JSONResponse(body, status_code=200 if ok else 503)

    @router.get("/metrics", dependencies=[Depends(cluster_internal())], include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return router


# --- factory ---


def create_app(
    *,
    service_name: str,
    verifier: InternalJwtVerifier | None,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
    check_timeout: float = 2.0,
    registry: CollectorRegistry | None = None,
    title: str | None = None,
) -> FastAPI:
    """A FastAPI app with the standard endpoints, middleware and error handlers. No public
    OpenAPI/docs: the public contract lives in contracts/openapi."""
    reg = registry or CollectorRegistry()
    app = FastAPI(title=title or service_name, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service_name = service_name
    app.state.internal_jwt_verifier = verifier
    app.state.readiness_checks = dict(readiness_checks or {})
    app.state.readiness_timeout = check_timeout
    app.add_middleware(RequestContextMiddleware, metrics=_Metrics(reg))
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.include_router(_health_router(reg))
    return app
