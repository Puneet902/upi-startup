"""Test-only helpers: throwaway keys and settings, a dashboard-user token minter and a harness.
Every secret here is generated per test run; nothing is a real credential."""

import json
import secrets
from collections.abc import AsyncIterator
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
from directupi_common.auth import InternalJwtSigner, Role
from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0), extra_prefixes=frozenset({"usr"}))


def _secret() -> SecretStr:
    return SecretStr(secrets.token_urlsafe(32))


def make_settings(database_url: str) -> Settings:
    return Settings(
        service_name=SERVICE_NAME,
        environment="test",
        database_url=SecretStr(database_url),
        internal_jwks=SecretStr(JWKS),
        field_key=_secret(),
        vpa_hash_key=_secret(),
        payee_event_key=_secret(),
    )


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
        role: Role = "owner",
        livemode: bool = False,
        mfa: bool = True,
        user_id: str | None = None,
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        now = int(self.clock.now().timestamp())
        token = signer.mint(
            sub=user_id or IDS.new("usr"),
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="user",
            scopes=[],
            audience=SERVICE_NAME,
            role=role,
            mfa_at=now - 60 if mfa else None,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://merchant.test"
        )
        self.clients.append(c)
        return c

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    async def signup(self, business_name: str | None = "Sri Coaching Centre") -> str:
        merchant_id = IDS.new("mer")
        payload: dict[str, Any] = {
            "user_id": IDS.new("usr"),
            "merchant_id": merchant_id,
            "role": "owner",
        }
        if business_name is not None:
            payload["business_name"] = business_name
        assert await self.deliver(user_created(merchant_id, payload))
        return merchant_id


def user_created(merchant_id: str, payload: dict[str, Any]) -> EventEnvelope:
    return new_event(
        "user.created",
        payload,
        producer="identity-service",
        livemode=False,
        merchant_id=merchant_id,
        ids=IDS,
        clock=FakeClock(T0),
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
