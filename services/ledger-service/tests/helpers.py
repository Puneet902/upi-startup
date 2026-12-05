"""Test-only helpers: throwaway keys and settings, a dashboard-user token minter, event builders and
a harness around the real app on a real database. Every secret is generated per run."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text

from app.adapters.anchors import InMemoryAnchorStore
from app.events.handlers import HANDLERS
from app.main import build_app
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner, Role
from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once
from directupi_common.testing import TemporaryDatabase

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0), extra_prefixes=frozenset({"usr", "cas", "pye", "anr"}))
CLEAR_VPA = "ramesh.kumar@okicici"


def make_settings(database_url: str, **overrides: Any) -> Settings:
    return Settings(
        service_name=SERVICE_NAME,
        environment="test",
        database_url=SecretStr(database_url),
        internal_jwks=SecretStr(JWKS),
        s3_bucket="directupi-anchors-test",
        **overrides,
    )


def make_event(
    event_type: str,
    payload: dict[str, Any],
    merchant_id: str | None,
    *,
    livemode: bool = False,
) -> EventEnvelope:
    return new_event(
        event_type,
        payload,
        producer="test-producer",
        livemode=livemode,
        merchant_id=merchant_id,
        ids=IDS,
        clock=FakeClock(T0),
    )


def order_event(
    merchant_id: str, *, event_type: str = "order.paid", livemode: bool = False, amount: int = 49900
) -> EventEnvelope:
    payload: dict[str, Any] = {
        "order_id": IDS.new("ord"),
        "tr": "DU" + IDS.new("req")[-8:],
        "status": "paid",
        "previous_status": "confirming",
        "amount_paise": amount,
        "payable_amount_paise": amount,
        "payee_vpa_hash": "a" * 64,
        "created_at": "2026-12-03T09:50:00Z",
        "expires_at": "2026-12-03T10:20:00Z",
        "match_id": IDS.new("mat"),
        "utr": "412345678901",
        "paid_at": "2026-12-03T10:00:00Z",
        "trust_tier": "provider_verified",
        "payer_vpa_masked": "pay***@okaxis",
        "match_method": "reference",
    }
    return make_event(event_type, payload, merchant_id, livemode=livemode)


@dataclass
class Harness:
    app: FastAPI
    clock: FakeClock
    db: TemporaryDatabase
    store: InMemoryAnchorStore
    clients: list[httpx.AsyncClient] = field(default_factory=list)

    @property
    def svc(self) -> Services:
        svc: Services = self.app.state.services
        return svc

    def headers(
        self,
        merchant_id: str,
        *,
        role: Role = "owner",
        livemode: bool = False,
        actor_type: str = "user",
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        token = signer.mint(
            sub=IDS.new("usr"),
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="user" if actor_type == "user" else "api_key",
            scopes=[],
            audience=SERVICE_NAME,
            role=role if actor_type == "user" else None,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://ledger.test"
        )
        self.clients.append(c)
        return c

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    async def rows(self, sql: str, **params: Any) -> list[Any]:
        """Superuser read (sees every tenant)."""
        async with self.db.admin.connect() as conn:
            return list((await conn.execute(text(sql), params)).all())

    async def admin_exec(self, *statements: str) -> None:
        async with self.db.admin.begin() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))


@asynccontextmanager
async def harness(db: TemporaryDatabase) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    url = db.app_url.render_as_string(hide_password=False)
    app = build_app(make_settings(url), clock=clock)
    store = InMemoryAnchorStore()
    h = Harness(app, clock, db, store)
    h.svc.anchor_store = store
    try:
        yield h
    finally:
        for c in h.clients:
            await c.aclose()
