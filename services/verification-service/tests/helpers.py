"""Test-only helpers: throwaway keys and settings, a token minter and a harness. Every secret is
generated per run; nothing here is a real credential."""

import json
import secrets
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from pydantic import SecretStr

from app import jobs
from app.adapters.simulator import connection_id_for
from app.domain import signing
from app.events.handlers import HANDLERS
from app.main import build_app
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner
from directupi_common.clock import FakeClock, to_wire
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once
from directupi_common.scheduler import run_due

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0))
SIMULATOR_SECRET = secrets.token_urlsafe(32)
TR_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
VPA_HASH_KEY = secrets.token_urlsafe(32)


def make_settings(database_url: str) -> Settings:
    return Settings(
        service_name=SERVICE_NAME,
        environment="test",
        database_url=SecretStr(database_url),
        internal_jwks=SecretStr(JWKS),
        field_key=SecretStr(secrets.token_urlsafe(32)),
        vpa_hash_key=SecretStr(VPA_HASH_KEY),
        simulator_secret=SecretStr(SIMULATOR_SECRET),
    )


@dataclass(frozen=True)
class Order:
    order_id: str
    tr: str
    payable: int
    payee_hash: str
    created_at: datetime
    expires_at: datetime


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
        scopes: list[str] | None = None,
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        token = signer.mint(
            sub=IDS.new("key"),
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="api_key",
            scopes=["simulations:write"] if scopes is None else scopes,
            audience=SERVICE_NAME,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://verification.test"
        )
        self.clients.append(c)
        return c

    def event(
        self,
        event_type: str,
        payload: dict[str, Any],
        merchant_id: str,
        *,
        livemode: bool = False,
        at: datetime | None = None,
    ) -> EventEnvelope:
        return new_event(
            event_type,
            payload,
            producer="order-service",
            livemode=livemode,
            merchant_id=merchant_id,
            ids=IDS,
            clock=FakeClock(at or self.clock.now()),
        )

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    def order_event(
        self,
        merchant_id: str,
        order: Order,
        *,
        event_type: str = "order.awaiting",
        status: str = "awaiting_payment",
        livemode: bool = False,
        at: datetime | None = None,
    ) -> EventEnvelope:
        payload = {
            "order_id": order.order_id,
            "tr": order.tr,
            "status": status,
            "previous_status": None,
            "amount_paise": order.payable,
            "payable_amount_paise": order.payable,
            "payee_vpa_hash": order.payee_hash,
            "created_at": to_wire(order.created_at),
            "expires_at": to_wire(order.expires_at),
        }
        return self.event(event_type, payload, merchant_id, livemode=livemode, at=at)

    def new_order(self, payable: int = 10_000, *, payee: str = "test.abc@simulator") -> Order:
        now = self.clock.now()
        return Order(
            IDS.new("ord"),
            "DU" + "".join(secrets.choice(TR_ALPHABET) for _ in range(12)),
            payable,
            self.svc.vpa_hash(payee),
            now,
            now + timedelta(minutes=15),
        )

    async def place_order(
        self, merchant_id: str, payable: int = 10_000, *, livemode: bool = False
    ) -> Order:
        """order.created then order.awaiting, as order-service emits them."""
        order = self.new_order(payable)
        created = self.order_event(
            merchant_id,
            order,
            event_type="order.created",
            status="created",
            livemode=livemode,
        )
        assert await self.deliver(created)
        assert await self.deliver(self.order_event(merchant_id, order, livemode=livemode))
        return order

    async def run(self, kind: str) -> int:
        return await run_due(
            self.svc.sessions, self.clock, kind, jobs.HANDLERS[kind](self.svc), limit=100
        )

    async def run_all(self) -> int:
        total = 0
        for kind in jobs.HANDLERS:
            total += await self.run(kind)
        return total

    # --- crafted callbacks (what a provider would POST) ---

    def callback_body(self, merchant_id: str, **changes: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "source_event_id": IDS.new("key"),
            "merchant_id": merchant_id,
            "livemode": False,
            "utr": f"{secrets.randbelow(10**12):012d}",
            "amount_paise": 10_000,
            "payee_vpa_hash": self.svc.vpa_hash("test.abc@simulator"),
            "payee_vpa_masked": "tes***@simulator",
            "payer_vpa_masked": "pay***@okaxis",
            "tr": None,
            "credited_at": to_wire(self.clock.now()),
        }
        return {**body, **changes}

    def signed(
        self,
        body: Mapping[str, Any] | bytes,
        *,
        at: datetime | None = None,
        secret: bytes | None = None,
    ) -> tuple[bytes, dict[str, str]]:
        raw = (
            body
            if isinstance(body, bytes)
            else json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        )
        t = int((at or self.clock.now()).timestamp())
        header = signing.sign(secret or self.svc.simulator_secret, t, raw)
        return raw, {"content-type": "application/json", signing.HEADER_NAME: header}

    async def post_callback(
        self, merchant_id: str, raw: bytes, headers: Mapping[str, str]
    ) -> httpx.Response:
        return await self.client().post(
            f"/callbacks/simulator/{connection_id_for(merchant_id)}",
            content=raw,
            headers=dict(headers),
        )


@asynccontextmanager
async def harness(database_url: str) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    h = Harness(build_app(make_settings(database_url), clock=clock), clock)
    try:
        yield h
    finally:
        for c in h.clients:
            await c.aclose()
