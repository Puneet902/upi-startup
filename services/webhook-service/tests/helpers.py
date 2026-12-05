"""Test-only helpers: throwaway keys, an API-key token minter, a fake merchant HTTP server
(httpx.MockTransport, never the real network), a fake DNS resolver and a harness. Every secret here
is generated per test run; nothing is a real credential."""

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from pydantic import SecretStr

from app.delivery import DeliveryEngine
from app.domain.ssrf import SsrfError
from app.events.handlers import HANDLERS
from app.main import build_app
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner
from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0))
PUBLIC_IP = "93.184.216.34"
ALL_SCOPES = ("webhooks:read", "webhooks:write", "events:read")


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "service_name": SERVICE_NAME,
        "environment": "test",
        "database_url": SecretStr(database_url),
        "internal_jwks": SecretStr(JWKS),
        "field_key": SecretStr(secrets.token_urlsafe(32)),
    }
    return Settings(**(values | overrides))


class FakeResolver:
    """Name -> addresses. Unknown names resolve to one public address."""

    def __init__(self) -> None:
        self.table: dict[str, list[str]] = {}
        self.lookups: list[str] = []

    def set(self, host: str, addresses: list[str]) -> None:
        self.table[host] = addresses

    async def resolve(self, host: str, port: int) -> list[str]:
        self.lookups.append(host)
        addresses = self.table.get(host, [PUBLIC_IP])
        if not addresses:
            raise SsrfError("dns_failure")
        return list(addresses)


@dataclass
class Call:
    host: str  # the Host header (what the merchant's server sees)
    connect_host: str  # where the request was actually sent (the pinned IP)
    sni: str | None
    url: str
    body: bytes
    headers: dict[str, str]


Behavior = Callable[[httpx.Request], Awaitable[httpx.Response]]


@dataclass
class FakeMerchantServers:
    """Records every request and answers per Host header (default: 200 OK)."""

    calls: list[Call] = field(default_factory=list)
    behaviors: dict[str, Behavior] = field(default_factory=dict)
    status: dict[str, int] = field(default_factory=dict)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        self.calls.append(
            Call(
                host=host,
                connect_host=request.url.host,
                sni=request.extensions.get("sni_hostname"),
                url=str(request.url),
                body=request.content,
                headers=dict(request.headers),
            )
        )
        behavior = self.behaviors.get(host)
        if behavior is not None:
            return await behavior(request)
        return httpx.Response(self.status.get(host, 200), content=b"ok")

    def to(self, host: str) -> list[Call]:
        return [c for c in self.calls if c.host == host]


@dataclass
class Harness:
    app: FastAPI
    clock: FakeClock
    resolver: FakeResolver
    servers: FakeMerchantServers
    engine: DeliveryEngine
    clients: list[httpx.AsyncClient] = field(default_factory=list)

    @property
    def svc(self) -> Services:
        svc: Services = self.app.state.services
        return svc

    def headers(
        self,
        merchant_id: str,
        *,
        livemode: bool = False,
        scopes: Sequence[str] = ALL_SCOPES,
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        token = signer.mint(
            sub="key_test",
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="api_key",
            scopes=list(scopes),
            audience=SERVICE_NAME,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://webhook.test"
        )
        self.clients.append(c)
        return c

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    async def pump(self) -> int:
        """One delivery tick, then wait for everything it started."""
        started = await self.engine.tick()
        await self.engine.drain()
        return started

    async def create_endpoint(
        self,
        merchant_id: str,
        url: str = "https://hooks.merchant.example/webhook",
        events: Sequence[str] = ("*",),
        *,
        livemode: bool = False,
    ) -> dict[str, Any]:
        r = await self.client().post(
            "/webhook-endpoints",
            json={"url": url, "enabled_events": list(events)},
            headers=self.headers(merchant_id, livemode=livemode),
        )
        assert r.status_code == 201, r.text
        body: dict[str, Any] = r.json()
        return body


def order_event(
    event_type: str, merchant_id: str, livemode: bool = False, **extra: Any
) -> EventEnvelope:
    payload: dict[str, Any] = {
        "order_id": IDS.new("ord"),
        "tr": "DUABCDEFGHIJKL",
        "status": {"order.late_payment": "needs_attention"}.get(
            event_type, event_type.split(".", 1)[1]
        ),
        "previous_status": "awaiting_payment",
        "amount_paise": 45000,
        "payable_amount_paise": 45000,
        "payee_vpa_hash": "a" * 64,
        "created_at": "2026-12-03T10:00:00Z",
        "expires_at": "2026-12-03T10:15:00Z",
        "reference": "INV-1042",
        "currency": "INR",
    }
    if event_type == "order.paid":
        payload |= {
            "status": "paid",
            "match_id": IDS.new("mat"),
            "utr": "612345678901",
            "paid_at": "2026-12-03T10:05:00Z",
            "trust_tier": "provider_verified",
            "payer_vpa_masked": "si***@ybl",
            "match_method": "reference",
        }
    if event_type == "order.needs_attention":
        payload["reason"] = "amount_mismatch"
    payload |= extra
    return new_event(
        event_type,
        payload,
        producer="order-service",
        livemode=livemode,
        merchant_id=merchant_id,
        ids=IDS,
        clock=FakeClock(T0),
    )


def new_merchant() -> str:
    return IDS.new("mer")


@asynccontextmanager
async def harness(database_url: str) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    resolver = FakeResolver()
    servers = FakeMerchantServers()
    transport = httpx.MockTransport(servers.handle)
    app = build_app(
        make_settings(database_url), clock=clock, transport=transport, resolver=resolver
    )
    h = Harness(app, clock, resolver, servers, DeliveryEngine(_svc(app)))
    h.svc.rng = lambda: 0.5  # jitter factor exactly 1.0 unless a test overrides it
    try:
        yield h
    finally:
        await h.engine.cancel_all()
        for c in h.clients:
            await c.aclose()
        await h.svc.sender.aclose()


def _svc(app: FastAPI) -> Services:
    svc: Services = app.state.services
    return svc
