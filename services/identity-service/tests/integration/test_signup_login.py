"""M1.1: sign-up, email verification, login, lockout, enumeration resistance, password reset."""

import httpx
import pytest
from sqlalchemy import select

from app.adapters.email import Template
from app.repo.tables import metadata, users
from directupi_common.testing import TemporaryDatabase
from tests.helpers import PASSWORD, Harness, csrf, token_from

outbox = metadata.tables["outbox"]

pytestmark = pytest.mark.integration


def _without_request_id(r: httpx.Response) -> dict[str, str]:
    return {k: v for k, v in r.json()["error"].items() if k != "request_id"}


async def test_signup_creates_pending_user_and_event(h: Harness, db: TemporaryDatabase) -> None:
    c = h.client()
    email = await h.signup(c, "Ravi@Example.com", verify=False)
    mail = h.last_mail("ravi@example.com", Template.VERIFY_EMAIL)
    assert "#token=" in mail.body
    async with db.admin.connect() as conn:
        user = (await conn.execute(select(users))).one()
        assert user.status == "pending"
        assert b"ravi@example.com" not in user.email_encrypted  # encrypted at rest
        assert user.password_hash.startswith("$argon2id$")
        events = (await conn.execute(select(outbox.c.event_type, outbox.c.payload))).all()
    assert [e.event_type for e in events] == ["user.created"]
    payload = events[0].payload["payload"]
    # no email/PII in events; the business name seeds the merchant profile (merchant-service)
    assert set(payload) == {"user_id", "merchant_id", "role", "business_name"}
    assert "example.com" not in str(events[0].payload).lower()
    assert email == "Ravi@Example.com"


async def test_duplicate_signup_is_indistinguishable(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c)
    again = await c.post(
        "/signup", json={"email": email, "password": PASSWORD, "business_name": "X"}
    )
    fresh = await c.post(
        "/signup", json={"email": "new@example.com", "password": PASSWORD, "business_name": "X"}
    )
    assert again.status_code == fresh.status_code == 202
    assert again.json() == fresh.json()
    assert h.last_mail(email).template == Template.SIGNUP_EXISTING


async def test_unverified_signup_again_resends_verification(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c, verify=False)
    first = token_from(h.last_mail(email, Template.VERIFY_EMAIL))
    await c.post("/signup", json={"email": email, "password": PASSWORD, "business_name": "X"})
    second = token_from(h.last_mail(email, Template.VERIFY_EMAIL))
    assert first != second
    assert (await c.post("/email/verify", json={"token": second})).status_code == 200


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        (
            {"email": "a@example.com", "password": "short", "business_name": "X"},
            400,
            "weak_password",
        ),
        (
            {"email": "a@example.com", "password": "password1234", "business_name": "X"},
            400,
            "weak_password",
        ),
        (
            {"email": "not-an-email", "password": PASSWORD, "business_name": "X"},
            400,
            "invalid_parameter",
        ),
        (
            {"email": "a@example.com", "password": PASSWORD, "business_name": "X", "role": "owner"},
            400,
            "unknown_field",
        ),
        ({"email": "a@example.com", "password": PASSWORD}, 400, "invalid_parameter"),
    ],
)
async def test_signup_validation(h: Harness, body: dict[str, str], status: int, code: str) -> None:
    r = await h.client().post("/signup", json=body)
    assert r.status_code == status
    assert r.json()["error"]["code"] == code


@pytest.mark.parametrize(
    "origin", [None, "https://evil.example", "https://dashboard.test.evil.example"]
)
async def test_cookie_issuing_routes_require_dashboard_origin(
    h: Harness, origin: str | None
) -> None:
    c = h.client(origin=origin)
    for path, body in [
        ("/signup", {"email": "a@example.com", "password": PASSWORD, "business_name": "X"}),
        ("/login", {"email": "a@example.com", "password": PASSWORD}),
    ]:
        r = await c.post(path, json=body)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "csrf_failed"


async def test_verification_token_single_use_and_expiry(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c, verify=False)
    token = token_from(h.last_mail(email, Template.VERIFY_EMAIL))
    assert (await c.post("/email/verify", json={"token": token})).status_code == 200
    reused = await c.post("/email/verify", json={"token": token})
    assert reused.json()["error"]["code"] == "invalid_token"

    other = await h.signup(c, verify=False)
    late = token_from(h.last_mail(other, Template.VERIFY_EMAIL))
    h.clock.advance(hours=24, seconds=1)
    assert (await c.post("/email/verify", json={"token": late})).json()["error"][
        "code"
    ] == "invalid_token"


async def test_login_requires_verified_email(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c, verify=False)
    r = await c.post("/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "email_not_verified"


async def test_wrong_password_and_unknown_email_look_the_same(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c)
    wrong = await c.post("/login", json={"email": email, "password": "wrong but long enough"})
    unknown = await c.post(
        "/login", json={"email": "ghost@example.com", "password": "wrong but long enough"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert _without_request_id(wrong) == _without_request_id(unknown)


async def test_first_login_requires_2fa_enrolment(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c)
    body = await h.login_password(c, email)
    assert body["next"] == "enroll_2fa" and body["methods"] == []
    assert (await c.get("/me")).status_code == 401  # no session until 2FA is set up
    account = await h.enroll(c, email)
    assert len(account.recovery_codes) == 10
    me = (await c.get("/me")).json()
    assert me["role"] == "owner" and me["livemode"] is False
    assert me["two_factor"]["totp"] is True
    assert c.cookies.get("__Host-du_session")


async def test_progressive_delay_then_lockout_with_one_email(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c)
    bad = {"email": email, "password": "definitely not the password"}
    for _ in range(3):
        assert (await c.post("/login", json=bad)).status_code == 401
    throttled = await c.post("/login", json=bad)
    assert throttled.status_code == 429
    assert throttled.headers["retry-after"] == "2"
    statuses = []
    for _ in range(7):
        h.clock.advance(seconds=31)
        statuses.append((await c.post("/login", json=bad)).status_code)
    assert statuses == [401] * 7  # 10 failures in total
    locked = [m for m in h.mail.outbox if m.template == Template.ACCOUNT_LOCKED]
    assert len(locked) == 1
    h.clock.advance(seconds=31)
    still = await c.post("/login", json={"email": email, "password": PASSWORD})  # correct password
    assert still.status_code == 429  # locked for 15 minutes even with the right password
    h.clock.advance(minutes=15)
    assert (await c.post("/login", json={"email": email, "password": PASSWORD})).status_code == 200


async def test_lockout_applies_to_unknown_emails_identically(h: Harness) -> None:
    c = h.client()
    bad = {"email": "ghost@example.com", "password": "definitely not the password"}
    codes = []
    for _ in range(11):
        codes.append((await c.post("/login", json=bad)).status_code)
        h.clock.advance(seconds=31)
    assert codes[:10] == [401] * 10 and codes[10] == 429
    assert not [m for m in h.mail.outbox if m.template == Template.ACCOUNT_LOCKED]


async def test_password_reset(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    unknown = await c.post("/password/reset/request", json={"email": "ghost@example.com"})
    known = await c.post("/password/reset/request", json={"email": account.email})
    assert unknown.status_code == known.status_code == 202 and unknown.json() == known.json()
    token = token_from(h.last_mail(account.email, Template.PASSWORD_RESET))
    weak = await c.post(
        "/password/reset/confirm", json={"token": token, "password": "password1234"}
    )
    assert weak.json()["error"]["code"] == "weak_password"
    new_password = "a different long passphrase"
    ok = await c.post("/password/reset/confirm", json={"token": token, "password": new_password})
    assert ok.status_code == 200
    assert h.last_mail(account.email).template == Template.PASSWORD_CHANGED
    assert (await c.get("/me")).status_code == 401  # all sessions revoked
    again = await c.post("/password/reset/confirm", json={"token": token, "password": new_password})
    assert again.json()["error"]["code"] == "invalid_token"
    old = await c.post("/login", json={"email": account.email, "password": PASSWORD})
    assert old.status_code == 401
    assert (await h.login_password(c, account.email, new_password))["next"] == "verify_2fa"


async def test_reset_link_expires(h: Harness) -> None:
    c = h.client()
    email = await h.signup(c)
    await c.post("/password/reset/request", json={"email": email})
    token = token_from(h.last_mail(email, Template.PASSWORD_RESET))
    h.clock.advance(minutes=31)
    r = await c.post(
        "/password/reset/confirm", json={"token": token, "password": "another long passphrase"}
    )
    assert r.json()["error"]["code"] == "invalid_token"


async def test_logout_and_revoke_all(h: Harness) -> None:
    a, b = h.client(), h.client()
    account = await h.enroll(a)
    await h.login(b, account)
    assert (await b.get("/me")).status_code == 200
    assert (await a.post("/logout", headers=csrf(a))).status_code == 200
    assert (await a.get("/me")).status_code == 401
    assert (await b.get("/me")).status_code == 200
    r = await b.post("/sessions/revoke-all", headers=csrf(b))
    assert r.json() == {"revoked": 1}
    assert (await b.get("/me")).status_code == 401
