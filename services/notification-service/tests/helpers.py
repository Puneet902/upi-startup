"""Test-only helpers: throwaway keys and settings, a fake recipient directory, a dashboard-user
token minter and a harness that drives events and the scheduled jobs. Every secret is generated
per test run; nothing here is a real credential."""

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

from app import jobs
from app.adapters.directory import DirectoryError, Recipient
from app.adapters.mailer import MemoryMailer
from app.events.handlers import HANDLERS
from app.main import build_app
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner, Role
from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once
from directupi_common.settings import check_secret_strength

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0), extra_prefixes=frozenset({"usr"}))


def _secret() -> SecretStr:
    while True:  # random text can look like a placeholder ("todo"...): draw again
        candidate = SecretStr(secrets.token_urlsafe(32))
        try:
            return check_secret_strength(candidate)
        except ValueError:
            continue


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "service_name": SERVICE_NAME,
        "environment": "test",
        "database_url": SecretStr(database_url),
        "internal_jwks": SecretStr(JWKS),
        "notify_service_token": _secret(),
        "unsubscribe_key": _secret(),
        "unsubscribe_base_url": "https://notify.test",
    }
    values.update(overrides)
    return Settings(**values)


@dataclass
class FakeDirectory:
    """Stands in for identity-service: members per merchant, can be switched off."""

    members: dict[str, list[Recipient]] = field(default_factory=dict)
    down: bool = False
    calls: int = 0

    async def recipients(self, merchant_id: str, roles: Sequence[str]) -> list[Recipient]:
        self.calls += 1
        if self.down:
            raise DirectoryError("down")
        return [m for m in self.members.get(merchant_id, []) if m.role in roles]

    def add(self, merchant_id: str, role: str, email: str | None = None) -> Recipient:
        person = Recipient(
            IDS.new("usr"), email or f"{role}.{secrets.token_hex(3)}@example.com", role
        )
        self.members.setdefault(merchant_id, []).append(person)
        return person


@dataclass
class Harness:
    app: FastAPI
    clock: FakeClock
    directory: FakeDirectory
    mailer: MemoryMailer
    clients: list[httpx.AsyncClient] = field(default_factory=list)

    @property
    def svc(self) -> Services:
        svc: Services = self.app.state.services
        return svc

    def headers(
        self, merchant_id: str, *, role: Role = "owner", livemode: bool = False, user_id: str
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        token = signer.mint(
            sub=user_id,
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="user",
            scopes=[],
            audience=SERVICE_NAME,
            role=role,
            mfa_at=None,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://notify.test"
        )
        self.clients.append(c)
        return c

    async def deliver(self, event: EventEnvelope) -> bool:
        handler = HANDLERS[event.event_type](self.svc)
        return await process_once(self.svc.sessions, event, handler, clock=self.clock)

    def event(
        self,
        event_type: str,
        payload: dict[str, Any],
        merchant_id: str,
        *,
        livemode: bool = False,
    ) -> EventEnvelope:
        return new_event(
            event_type,
            payload,
            producer="test",
            livemode=livemode,
            merchant_id=merchant_id,
            ids=IDS,
            clock=self.clock,
        )

    async def tick(self) -> None:
        """One pass of every scheduled job, in the worker's order."""
        s, f, c = self.svc, self.svc.sessions, self.clock
        await jobs.run_flush(f, c, s)
        await jobs.run_adapter_alerts(f, c, s)
        await jobs.run_expand(f, c, s)
        await jobs.run_send(f, c, s)

    async def settle(self) -> None:
        for _ in range(3):  # flush -> expand -> send chains need a few passes
            await self.tick()

    async def advance(self, **delta: float) -> None:
        self.clock.advance(**delta)
        await self.settle()


@asynccontextmanager
async def harness(database_url: str) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    directory, mailer = FakeDirectory(), MemoryMailer()
    h = Harness(
        build_app(make_settings(database_url), clock=clock, directory=directory, mailer=mailer),
        clock,
        directory,
        mailer,
    )
    try:
        yield h
    finally:
        for c in h.clients:
            await c.aclose()
