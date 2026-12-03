"""The request pipeline (edge spec §2): route → auth → limits → body checks → idempotency →
upstream.

Only allowlisted headers are forwarded; the upstream receives an internal JWT instead of the API
key, and the merchant/mode headers are set from the key, never from the caller (anything inbound
like X-Merchant-Id, X-Internal-*, Cookie or X-Service-Token is dropped).
"""

import ipaddress
import json
import re
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import Response

from app.idempotency import Idempotency
from app.introspection import Introspector, Principal
from app.ratelimit import (
    LIVE_PER_SECOND,
    TEST_PER_SECOND,
    UNAUTHENTICATED_PER_MINUTE,
    Decision,
    RateLimiter,
)
from app.routing import PUBLIC_DEFAULT_PER_MINUTE, Route, match, public_methods
from directupi_common.errors import ApiError
from directupi_common.idempotency import request_fingerprint, validate_idempotency_key

MAX_BODY = 32 * 1024
MAX_DEPTH = 5
_KEY_SHAPE = re.compile(r"du_(test|live)_(sk|pk)_(key_[0-9A-Z]{26})_[0-9A-Za-z]{43}", re.ASCII)
_VERSION = re.compile(r"\d{4}-\d{2}-\d{2}")
FORWARD_REQUEST_HEADERS = (
    "content-type",
    "accept",
    "idempotency-key",
    "directupi-version",
    "user-agent",
)
FORWARD_RESPONSE_HEADERS = ("content-type", "retry-after")


@dataclass
class Gateway:
    routes: list[Route]
    upstreams: dict[str, str]
    introspector: Introspector
    limiter: RateLimiter
    idempotency: Idempotency
    http: httpx.AsyncClient
    trusted_proxy_hops: int = 0
    checkout_origins: frozenset[str] = frozenset()

    def client_ip(self, request: Request) -> str:
        peer = request.client.host if request.client else "0.0.0.0"  # noqa: S104  # nosec B104 - not a bind
        if self.trusted_proxy_hops == 0:
            return peer
        hops = [
            h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()
        ]
        return hops[-self.trusted_proxy_hops] if len(hops) >= self.trusted_proxy_hops else peer

    async def _unauthenticated(self, ip: str, code: str) -> ApiError:
        decision = await self.limiter.hit(f"ip:{ip}", limit=UNAUTHENTICATED_PER_MINUTE, window=60)
        if not decision.allowed:
            return ApiError("rate_limited", headers={"Retry-After": str(decision.reset_after)})
        return ApiError(code)

    async def authenticate(self, request: Request, route: Route, ip: str) -> Principal:
        scheme, _, raw = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not raw.strip():
            raise await self._unauthenticated(ip, "missing_api_key")
        raw = raw.strip()
        shape = _KEY_SHAPE.fullmatch(raw)
        if shape is None:
            raise await self._unauthenticated(ip, "invalid_api_key")
        livemode, kind, key_id = shape.group(1) == "live", shape.group(2), shape.group(3)
        if kind == "sk" and "origin" in request.headers:
            raise ApiError(
                "secret_key_not_allowed_in_browser"
            )  # secret keys never come from browsers
        if kind == "pk" and route.auth == "secret":
            raise ApiError("publishable_key_not_allowed")
        try:
            principal = await self.introspector.authenticate(
                raw, livemode=livemode, key_id=key_id, audience=route.upstream
            )
        except ApiError as err:
            if err.code == "invalid_api_key":
                raise await self._unauthenticated(ip, "invalid_api_key") from None
            raise
        if principal.ip_allowlist and not any(
            ipaddress.ip_address(ip) in ipaddress.ip_network(net) for net in principal.ip_allowlist
        ):
            raise ApiError("ip_not_allowed")
        if not set(route.scopes) <= set(principal.scopes):
            raise ApiError("publishable_key_not_allowed" if kind == "pk" else "insufficient_scope")
        return principal

    async def limit(self, route: Route, principal: Principal) -> Decision:
        default = LIVE_PER_SECOND if principal.livemode else TEST_PER_SECOND
        limit = route.rate_limit or default
        key = (
            f"key:{principal.key_id}:{route.method}:{route.path}"
            if route.rate_limit
            else f"key:{principal.key_id}"
        )
        decision = await self.limiter.hit(key, limit=limit, window=1)
        if not decision.allowed:
            raise ApiError(
                "rate_limited",
                headers={**_limit_headers(decision), "Retry-After": str(decision.reset_after)},
            )
        return decision

    async def read_body(self, request: Request, route: Route) -> bytes:
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
            raise ApiError("request_too_large")
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise ApiError("request_too_large")
        if route.fields is None:
            if body:
                raise ApiError("invalid_parameter", "This endpoint takes no request body.")
            return body
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            raise ApiError(
                "invalid_parameter", "Send a JSON body with Content-Type: application/json."
            )
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(
                "invalid_parameter", "The request body is not valid UTF-8 JSON."
            ) from None
        if not isinstance(parsed, dict):
            raise ApiError("invalid_parameter", "The request body must be a JSON object.")
        if _depth(parsed) > MAX_DEPTH:
            raise ApiError("invalid_parameter", "The request body is nested too deeply.")
        unknown = sorted(set(parsed) - route.fields)
        if unknown:
            raise ApiError("unknown_field", param=unknown[0])
        return body

    async def forward(
        self,
        request: Request,
        route: Route,
        params: dict[str, str],
        principal: Principal | None,
        body: bytes,
        request_id: str,
    ) -> Response:
        names: tuple[str, ...] = FORWARD_REQUEST_HEADERS
        if principal is None:  # public route: no merchant, so no idempotency key either
            names = tuple(n for n in names if n != "idempotency-key")
        headers = {k: v for k in names if (v := request.headers.get(k)) is not None}
        headers["x-request-id"] = request_id
        if principal is not None:
            headers.update(
                {
                    "authorization": f"Bearer {principal.token}",
                    "x-merchant-id": principal.merchant_id,
                    "x-livemode": "true" if principal.livemode else "false",
                }
            )
        url = self.upstreams[route.upstream] + route.upstream_url_path(params)
        try:
            resp = await self.http.request(
                route.method,
                url,
                content=body or None,
                headers=headers,
                params=dict(request.query_params),
                timeout=route.timeout,
            )
        except httpx.TimeoutException:
            raise ApiError(
                "upstream_timeout"
            ) from None  # never retried: the call may not be idempotent
        except httpx.HTTPError:
            raise ApiError("service_unavailable") from None
        out_headers = {
            k: v for k in FORWARD_RESPONSE_HEADERS if (v := resp.headers.get(k)) is not None
        }
        return Response(resp.content, status_code=resp.status_code, headers=out_headers)

    def cors_headers(self, request: Request) -> dict[str, str]:
        """CORS for public routes only: exact-match origin allowlist, never `*`, no credentials."""
        origin = request.headers.get("origin")
        if origin is not None and origin in self.checkout_origins:
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
        return {}

    def preflight(self, request: Request) -> Response:
        methods = public_methods(self.routes, request.url.path)
        if not methods:
            raise ApiError("resource_missing")
        headers = self.cors_headers(request)
        if headers:
            headers.update(
                {
                    "Access-Control-Allow-Methods": ", ".join(methods),
                    "Access-Control-Allow-Headers": "content-type",
                    "Access-Control-Max-Age": "600",
                }
            )
        return Response(status_code=204, headers=headers)

    async def handle_public(
        self, request: Request, route: Route, params: dict[str, str], request_id: str
    ) -> Response:
        # No Authorization header is read or forwarded; the upstream authorises by the path token.
        ip = self.client_ip(request)
        limit = route.rate_limit or PUBLIC_DEFAULT_PER_MINUTE
        decision = await self.limiter.hit(
            f"pub:{ip}:{route.method}:{route.path}", limit=limit, window=60
        )
        if not decision.allowed:
            raise ApiError(
                "rate_limited",
                headers={**_limit_headers(decision), "Retry-After": str(decision.reset_after)},
            )
        body = await self.read_body(request, route)
        response = await self.forward(request, route, params, None, body, request_id)
        response.headers.update(_limit_headers(decision))
        return response

    async def handle(self, request: Request) -> Response:
        request_id = str(getattr(request.state, "request_id", ""))
        if request.method == "OPTIONS":
            return self.preflight(request)
        found = match(self.routes, request.method, request.url.path)
        if found is None:
            raise ApiError("resource_missing")
        route, params = found
        version = request.headers.get("directupi-version")
        if route.auth == "public":
            cors = {"Vary": "Origin", **self.cors_headers(request)}
            try:
                if version is not None and not _VERSION.fullmatch(version):
                    raise ApiError("invalid_parameter", param="DirectUPI-Version")
                response = await self.handle_public(request, route, params, request_id)
            except ApiError as err:
                err.headers.update(cors)
                raise
            response.headers.update(cors)
            return response
        if version is not None and not _VERSION.fullmatch(version):
            raise ApiError("invalid_parameter", param="DirectUPI-Version")
        ip = self.client_ip(request)
        principal = await self.authenticate(request, route, ip)
        decision = await self.limit(route, principal)
        body = await self.read_body(request, route)

        idem_key: str | None = None
        fingerprint = ""
        if route.method == "POST":
            idem_key = validate_idempotency_key(request.headers.get("idempotency-key", ""))
            fingerprint = request_fingerprint(route.method, request.url.path, body)
            stored = await self.idempotency.begin(
                livemode=principal.livemode,
                merchant_id=principal.merchant_id,
                key=idem_key,
                request_hash=fingerprint,
            )
            if stored is not None:
                return Response(
                    stored.body,
                    status_code=stored.status_code,
                    headers={
                        "content-type": stored.content_type,
                        "idempotent-replayed": "true",
                        **_limit_headers(decision),
                    },
                )
        try:
            response = await self.forward(request, route, params, principal, body, request_id)
        except ApiError as err:
            if idem_key is not None:
                await self.idempotency.complete(
                    livemode=principal.livemode,
                    merchant_id=principal.merchant_id,
                    key=idem_key,
                    request_hash=fingerprint,
                    status_code=err.http_status,
                    body=b"",
                    content_type="",
                )
            raise
        if idem_key is not None:
            await self.idempotency.complete(
                livemode=principal.livemode,
                merchant_id=principal.merchant_id,
                key=idem_key,
                request_hash=fingerprint,
                status_code=response.status_code,
                body=bytes(response.body),
                content_type=response.headers.get("content-type", "application/json"),
            )
        response.headers.update(_limit_headers(decision))
        return response


def _limit_headers(decision: Decision) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
        "X-RateLimit-Reset": str(decision.reset_after),
    }


def _depth(value: Any, level: int = 1) -> int:  # noqa: ANN401 - JSON
    if isinstance(value, dict):
        return max([level, *(_depth(v, level + 1) for v in value.values())])
    if isinstance(value, list):
        return max([level, *(_depth(v, level + 1) for v in value)])
    return level - 1 if level > 1 else level
