"""Test-only settings and an HTTP harness that drives identity-service like the dashboard would.
Every secret here is generated per test run; nothing is a real credential."""

import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from app.adapters.email import MemoryEmailSender, SentEmail, Template
from app.domain import totp
from app.main import build_app
from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import FakeClock

ORIGIN = "https://dashboard.test"
RP_ID = "dashboard.test"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
PASSWORD = "plain long passphrase for tests"
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _secret() -> SecretStr:
    return SecretStr(secrets.token_urlsafe(32))


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "service_name": SERVICE_NAME,
        "environment": "test",
        "database_url": SecretStr(database_url),
        "lookup_pepper": _secret(),
        "api_key_pepper": _secret(),
        "field_key": _secret(),
        "edge_service_token": _secret(),
        "notify_service_token": _secret(),
        "dashboard_origin": ORIGIN,
        "webauthn_rp_id": RP_ID,
        "argon2_memory_kib": 1024,
        "argon2_time_cost": 1,
    }
    values.update(overrides)
    return Settings(**values)


def token_from(mail: SentEmail) -> str:
    match = re.search(r"#token=([A-Za-z0-9_\-]+)", mail.params.get("link", ""))
    assert match, mail
    return match.group(1)


@dataclass
class Account:
    email: str
    totp_secret: str
    recovery_codes: list[str]
    merchant_id: str
    user_id: str


@dataclass
class Harness:
    app: FastAPI
    settings: Settings
    clock: FakeClock
    mail: MemoryEmailSender
    clients: list[httpx.AsyncClient] = field(default_factory=list)

    def client(self, user_agent: str = CHROME, origin: str | None = ORIGIN) -> httpx.AsyncClient:
        headers = {"user-agent": user_agent}
        if origin:
            headers["origin"] = origin
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.7", 1234)),
            base_url="https://identity.test",
            headers=headers,
        )
        self.clients.append(c)
        return c

    def last_mail(self, to: str, template: Template | None = None) -> SentEmail:
        for m in reversed(self.mail.outbox):
            if m.to == to and (template is None or m.template == template):
                return m
        raise AssertionError(f"no mail to {to} ({template})")

    def code(self, secret: str, offset: int = 0) -> str:
        return totp.code_at(secret, totp.step_of(self.clock.now()) + offset)

    async def signup(
        self, c: httpx.AsyncClient, email: str | None = None, *, verify: bool = True
    ) -> str:
        email = email or f"u{secrets.token_hex(4)}@example.com"
        r = await c.post(
            "/signup", json={"email": email, "password": PASSWORD, "business_name": "Sri Coaching"}
        )
        assert r.status_code == 202, r.text
        if verify:
            token = token_from(self.last_mail(email, Template.VERIFY_EMAIL))
            assert (await c.post("/email/verify", json={"token": token})).status_code == 200
        return email

    async def login_password(
        self, c: httpx.AsyncClient, email: str, password: str = PASSWORD
    ) -> dict[str, Any]:
        r = await c.post("/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        body: dict[str, Any] = r.json()
        return body

    async def enroll(self, c: httpx.AsyncClient, email: str | None = None) -> Account:
        """Sign up (if no email given), log in, enrol TOTP: the client ends up with a session."""
        email = email or await self.signup(c)
        challenge = (await self.login_password(c, email))["challenge"]
        enrolled = (await c.post("/login/2fa/totp/enroll", json={"challenge": challenge})).json()
        self.clock.advance(seconds=30)
        r = await c.post(
            "/login/2fa/totp/confirm",
            json={"challenge": challenge, "code": self.code(enrolled["secret"])},
        )
        assert r.status_code == 200, r.text
        me = (await c.get("/me")).json()
        return Account(
            email, enrolled["secret"], r.json()["recovery_codes"], me["merchant_id"], me["user_id"]
        )

    async def login(self, c: httpx.AsyncClient, account: Account) -> None:
        self.clock.advance(seconds=30)  # a fresh TOTP step (codes are single-use)
        challenge = (await self.login_password(c, account.email))["challenge"]
        r = await c.post(
            "/login/2fa",
            json={"challenge": challenge, "method": "totp", "code": self.code(account.totp_secret)},
        )
        assert r.status_code == 200, r.text

    async def step_up(self, c: httpx.AsyncClient, account: Account) -> None:
        self.clock.advance(seconds=30)
        r = await c.post(
            "/2fa/step-up",
            json={"method": "totp", "code": self.code(account.totp_secret)},
            headers=csrf(c),
        )
        assert r.status_code == 200, r.text


def csrf(c: httpx.AsyncClient) -> dict[str, str]:
    return {"x-csrf-token": c.cookies.get("__Host-du_csrf") or ""}


@asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[None]:
    async with app.router.lifespan_context(app):
        yield


def build(database_url: str, **overrides: Any) -> Harness:
    clock, mail = FakeClock(T0), MemoryEmailSender()
    settings = make_settings(database_url, **overrides)
    return Harness(build_app(settings, email=mail, clock=clock), settings, clock, mail)
