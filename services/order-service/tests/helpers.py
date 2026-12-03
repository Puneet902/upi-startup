"""Test-only helpers: throwaway keys and settings, a token minter, event builders and a harness.
Every secret here is generated per test run; nothing is a real credential."""

import base64
import json
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from pydantic import SecretStr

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
IDS = RandomIdGenerator(FakeClock(T0), extra_prefixes=frozenset({"pye", "cas", "clm"}))
VPA = "sri.coaching@icici"
RW = ("orders:write", "orders:read")


def _secret() -> SecretStr:
    return SecretStr(secrets.token_urlsafe(32))


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "service_name": SERVICE_NAME,
        "environment": "test",
        "database_url": SecretStr(database_url),
        "internal_jwks": SecretStr(JWKS),
        "field_key": _secret(),
        "payee_event_key": _secret(),
        "checkout_base_url": "https://pay.test",
    }
    return Settings(**{**values, **overrides})


@dataclass
class Harness:
    app: FastAPI
    clock: FakeClock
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
        scopes: Sequence[str] = RW,
        idem: str | None = "auto",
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
        out = {"Authorization": f"Bearer {token}"}
        if idem is not None:
            out["Idempotency-Key"] = secrets.token_hex(8) if idem == "auto" else idem
        return out

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://order.test"
        )
        self.clients.append(c)
        return c

    def evt(
        self,
        event_type: str,
        payload: dict[str, Any],
        merchant_id: str,
        livemode: bool = False,
        *,
        at: datetime | None = None,
    ) -> EventEnvelope:
        return new_event(
            event_type,
            payload,
            producer="test-producer",
            livemode=livemode,
            merchant_id=merchant_id,
            ids=IDS,
            clock=FakeClock(at or self.clock.now()),
        )

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    async def provision(
        self,
        merchant_id: str | None = None,
        *,
        livemode: bool = False,
        status: str = "active",
        matching_mode: str = "reference",
        domains: Sequence[str] = ("shop.example",),
        vpa: str = VPA,
        name: str = "Sri Coaching Centre",
        mcc: str | None = "8299",
        max_order_paise: int = 10_000_000,
        expiry: int = 900,
    ) -> str:
        """Deliver what merchant-service would: profile, settings and an active payee."""
        mid = merchant_id or IDS.new("mer")
        await self.deliver(
            self.evt(
                "merchant.created",
                {"display_name": "Sri Coaching", "mcc": mcc, "status": status, "version": 1},
                mid,
                livemode,
            )
        )
        await self.deliver(
            self.evt(
                "merchant.settings.updated",
                {
                    "auto_confirm_cap_paise": 10_000_000,
                    "device_cap_paise": 200_000,
                    "order_expiry_seconds": expiry,
                    "max_order_paise": max_order_paise,
                    "matching_mode": matching_mode,
                    "allowed_domains": list(domains),
                    "version": 1,
                },
                mid,
                livemode,
            )
        )
        await self.activate_payee(mid, livemode, vpa=vpa, name=name)
        return mid

    async def activate_payee(
        self,
        mid: str,
        livemode: bool = False,
        *,
        vpa: str = VPA,
        name: str = "Sri Coaching Centre",
        replaced: str | None = None,
        payee_id: str | None = None,
        at: datetime | None = None,
    ) -> str:
        pid = payee_id or IDS.new("pye")
        blob = self.svc.event_encryptor.encrypt(vpa.encode(), aad=f"payee.vpa:{pid}")
        await self.deliver(
            self.evt(
                "payee.activated",
                {
                    "payee_id": pid,
                    "vpa_encrypted": base64.b64encode(blob).decode(),
                    "vpa_hash": "ab" * 32,
                    "vpa_masked": vpa[:3] + "***@" + vpa.split("@")[1],
                    "name": name,
                    "replaced_payee_id": replaced,
                },
                mid,
                livemode,
                at=at,
            )
        )
        return pid

    async def create_order(
        self, mid: str, *, livemode: bool = False, **overrides: Any
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "amount_paise": 45000,
            "reference": "INV-" + secrets.token_hex(4),
            **overrides,
        }
        r = await self.client().post(
            "/orders", json=body, headers=self.headers(mid, livemode=livemode)
        )
        assert r.status_code == 201, r.text
        out: dict[str, Any] = r.json()
        return out

    def token_of(self, order: dict[str, Any]) -> str:
        return str(order["checkout_url"]).rsplit("/", 1)[1]


@asynccontextmanager
async def harness(database_url: str, **overrides: Any) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    h = Harness(build_app(make_settings(database_url, **overrides), clock=clock), clock)
    try:
        yield h
    finally:
        for c in h.clients:
            await c.aclose()
