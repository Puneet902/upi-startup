"""Test-only helpers: throwaway keys and settings, a token minter, event builders and a harness.
Every secret here is generated per test run; nothing is a real credential."""

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select

from app.events.handlers import HANDLERS, make_retry_handler
from app.main import build_app
from app.repo.matching import RETRY_KIND
from app.repo.tables import outbox_table
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner, Role
from directupi_common.clock import FakeClock, to_wire
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.inbox import process_once
from directupi_common.scheduler import run_due
from directupi_common.testing import TemporaryDatabase

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
SIGNING_KEY = Ed25519PrivateKey.generate()
JWKS = json.dumps({"keys": [InternalJwtSigner(SIGNING_KEY, kid="test").public_jwk()]})
IDS = RandomIdGenerator(FakeClock(T0), extra_prefixes=frozenset({"usr", "cas", "clm"}))
B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def make_settings(database_url: str) -> Settings:
    return Settings(
        service_name=SERVICE_NAME,
        environment="test",
        database_url=SecretStr(database_url),
        internal_jwks=SecretStr(JWKS),
    )


def new_tr() -> str:
    return "DU" + "".join(secrets.choice(B32) for _ in range(12))


def new_utr() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(12))


def mer() -> str:
    return IDS.new("mer")


def order_payload(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "order_id": IDS.new("ord"),
        "tr": new_tr(),
        "status": "awaiting_payment",
        "previous_status": "created",
        "amount_paise": 45_000,
        "payable_amount_paise": 45_000,
        "payee_vpa_hash": "a" * 64,
        "created_at": to_wire(T0 - timedelta(minutes=5)),
        "expires_at": to_wire(T0 + timedelta(minutes=10)),
    }
    base.update(kw)
    return base


def credit_payload(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "credit_id": IDS.new("crd"),
        "connection_id": "con_1",
        "adapter": "phonepe",
        "trust_tier": "provider_verified",
        "utr": new_utr(),
        "amount_paise": 45_000,
        "payee_vpa_hash": "a" * 64,
        "payee_vpa_masked": "sr****@icici",
        "payer_vpa_masked": "pa****@okaxis",
        "reference_tr": None,
        "credited_at": to_wire(T0),
        "observed_at": to_wire(T0),
        "source_event_id": "src_1",
        "lookup_confirmed": True,
        "payee_mismatch": False,
        "conflict": False,
    }
    base.update(kw)
    return base


def event(
    event_type: str,
    payload: dict[str, Any],
    merchant_id: str,
    *,
    livemode: bool = False,
    at: datetime = T0,
    producer: str = "verification-service",
) -> EventEnvelope:
    return new_event(
        event_type,
        payload,
        producer=producer,
        livemode=livemode,
        merchant_id=merchant_id,
        ids=IDS,
        clock=FakeClock(at),
    )


@dataclass
class Harness:
    app: FastAPI
    clock: FakeClock
    db: TemporaryDatabase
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
        scopes: list[str] | None = None,
        actor: str = "user",
    ) -> dict[str, str]:
        signer = InternalJwtSigner(SIGNING_KEY, kid="test", clock=self.clock)
        now = int(self.clock.now().timestamp())
        token = signer.mint(
            sub=user_id or IDS.new("usr"),
            merchant_id=merchant_id,
            livemode=livemode,
            actor_type="user" if actor == "user" else "api_key",
            scopes=scopes or [],
            audience=SERVICE_NAME,
            role=role if actor == "user" else None,
            mfa_at=now - 60 if mfa and actor == "user" else None,
        )
        return {"Authorization": f"Bearer {token}"}

    def client(self) -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://matching.test"
        )
        self.clients.append(c)
        return c

    async def deliver(self, ev: EventEnvelope) -> bool:
        handler = HANDLERS[ev.event_type](self.svc)
        return await process_once(self.svc.sessions, ev, handler, clock=self.clock)

    async def retries(self) -> int:
        return await run_due(
            self.svc.sessions, self.clock, RETRY_KIND, make_retry_handler(self.svc)
        )

    async def rows(self, sql: str, **params: Any) -> list[Any]:
        from sqlalchemy import text

        async with self.db.admin.connect() as conn:
            return list((await conn.execute(text(sql), params)).all())

    async def emitted(self, event_type: str) -> list[dict[str, Any]]:
        async with self.db.admin.connect() as conn:
            rows = (
                await conn.execute(
                    select(outbox_table.c.payload).where(outbox_table.c.event_type == event_type)
                )
            ).all()
        return [r.payload["payload"] for r in rows]

    # convenience deliveries
    async def order(
        self, m: str, *, livemode: bool = False, kind: str = "order.awaiting", **kw: Any
    ) -> dict[str, Any]:
        p = order_payload(**kw)
        await self.deliver(
            event(kind, p, m, livemode=livemode, producer="order-service", at=self.clock.now())
        )
        return p

    async def credit(self, m: str, *, livemode: bool = False, **kw: Any) -> dict[str, Any]:
        p = credit_payload(**kw)
        await self.deliver(event("credit.observed", p, m, livemode=livemode, at=self.clock.now()))
        return p


@asynccontextmanager
async def harness(db: TemporaryDatabase) -> AsyncIterator[Harness]:
    clock = FakeClock(T0)
    url = db.app_url.render_as_string(hide_password=False)
    h = Harness(build_app(make_settings(url), clock=clock), clock, db)
    try:
        yield h
    finally:
        for c in h.clients:
            await c.aclose()
