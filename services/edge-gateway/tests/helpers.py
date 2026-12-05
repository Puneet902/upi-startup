"""Test doubles: a stub identity-service, a recording echo upstream and a failing Redis. Test-only
secrets are generated per run."""

import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from pydantic import SecretStr

from app.main import build_app
from app.routing import parse
from app.settings import Settings
from directupi_common.clock import FakeClock

T0 = datetime(2026, 12, 1, 10, 0, 0, 500000, tzinfo=UTC)
KEY_ID = "key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"
MER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T2"
SECRET = "A" * 43
TEST_SK = f"du_test_sk_{KEY_ID}_{SECRET}"
TEST_PK = f"du_test_pk_{KEY_ID[:-1]}9_{SECRET}"

ROUTES = {
    "routes": [
        {
            "method": "GET",
            "path": "/v1/whoami",
            "upstream": "identity-service",
            "upstream_path": "/internal/whoami",
            "auth": "secret_or_publishable",
            "scopes": [],
        },
        {
            "method": "GET",
            "path": "/v1/echo/{thing_id}",
            "upstream": "echo-service",
            "upstream_path": "/echo/{thing_id}",
            "auth": "secret",
            "scopes": ["orders:read"],
        },
        {
            "method": "POST",
            "path": "/v1/echo",
            "upstream": "echo-service",
            "upstream_path": "/echo",
            "auth": "secret",
            "scopes": ["orders:write"],
            "fields": ["amount_paise", "reference", "metadata"],
            "rate_limit": 3,
        },
        {
            "method": "GET",
            "path": "/v1/status",
            "upstream": "echo-service",
            "upstream_path": "/status",
            "auth": "secret_or_publishable",
            "scopes": ["orders:status"],
        },
        {
            "method": "GET",
            "path": "/v1/pub/{token}",
            "upstream": "echo-service",
            "upstream_path": "/pub/{token}",
            "auth": "public",
            "scopes": [],
            "rate_limit": 3,
        },
        {
            "method": "POST",
            "path": "/v1/pub/{token}",
            "upstream": "echo-service",
            "upstream_path": "/pub/{token}",
            "auth": "public",
            "scopes": [],
            "fields": ["utr"],
        },
    ]
}


@dataclass
class Stubs:
    keys: dict[str, dict[str, Any]] = field(default_factory=dict)  # raw key -> introspection answer
    introspections: int = 0
    identity_down: bool = False
    upstream_requests: list[httpx.Request] = field(default_factory=list)
    upstream_mode: str = "ok"  # ok | slow | down | error500

    def add_key(self, raw: str, **overrides: Any) -> None:
        kind = "pk" if "_pk_" in raw else "sk"
        self.keys[raw] = {
            "active": True,
            "key_id": raw.split("_")[3] + "_" + raw.split("_")[4],
            "merchant_id": MER,
            "livemode": "_live_" in raw,
            "kind": kind,
            "scopes": ["orders:status"]
            if kind == "pk"
            else ["orders:read", "orders:write", "orders:status"],
            "ip_allowlist": [],
            "token": f"internal-jwt-for-{kind}",
            "valid_until": None,
            **overrides,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "identity.internal":
            if self.identity_down:
                raise httpx.ConnectError("identity down")
            self.introspections += 1
            assert request.headers["x-service-token"]
            body = json.loads(request.content)
            answer = self.keys.get(body["key"], {"active": False, "reason": "invalid"})
            return httpx.Response(200, json=answer)
        self.upstream_requests.append(request)
        if self.upstream_mode == "slow":
            raise httpx.ReadTimeout("slow")
        if self.upstream_mode == "down":
            raise httpx.ConnectError("down")
        status = 500 if self.upstream_mode == "error500" else 200
        return httpx.Response(
            status,
            json={
                "path": request.url.path,
                "n": len(self.upstream_requests),
                "body": request.content.decode(),
            },
            headers={"x-internal-debug": "leak", "set-cookie": "leak=1"},
        )


class BrokenRedis:
    """Every call fails, as when Redis is unreachable."""

    def __getattr__(self, name: str) -> Any:
        def fail(*_: Any, **__: Any) -> Any:
            raise ConnectionError("redis down")

        return fail


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "service_name": "edge-gateway",
        "environment": "test",
        "upstreams": SecretStr(
            json.dumps(
                {
                    "identity-service": "http://identity.internal",
                    "echo-service": "http://echo.internal",
                    "order-service": "http://order.internal",
                    "verification-service": "http://verification.internal",
                    "matching-service": "http://matching.internal",
                    "webhook-service": "http://webhook.internal",
                }
            )
        ),
        "edge_service_token": SecretStr(secrets.token_urlsafe(32)),
        "redis_url": SecretStr("redis://unused"),
    }
    values.update(overrides)
    return Settings(**values)


def make_app(
    stubs: Stubs, *, redis: Any = None, clock: FakeClock | None = None, **overrides: Any
) -> FastAPI:
    app = build_app(
        make_settings(**overrides),
        redis=redis if redis is not None else FakeAsyncRedis(),
        clock=clock or FakeClock(T0),
        transport=httpx.MockTransport(stubs.handler),
    )
    gateway = app.state.gateway
    gateway.routes = parse(ROUTES, set(gateway.upstreams))
    return app


def client(app: FastAPI, ip: str = "198.51.100.10") -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 5555)), base_url="https://api.test"
    )


def auth(raw: str = TEST_SK, **extra: str) -> dict[str, str]:
    return {"authorization": f"Bearer {raw}", **extra}
