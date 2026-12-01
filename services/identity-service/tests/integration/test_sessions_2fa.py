"""M1.2: second factors, sessions, CSRF, step-up, passkeys, recovery codes."""

import pytest
from sqlalchemy import select

from app.adapters.email import Template
from app.repo.tables import metadata
from directupi_common.testing import TemporaryDatabase
from tests.helpers import CHROME, FIREFOX, ORIGIN, RP_ID, Harness, csrf
from tests.softkey import SoftAuthenticator

pytestmark = pytest.mark.integration
outbox = metadata.tables["outbox"]


async def test_totp_login_and_replay_rejected(h: Harness) -> None:
    a = h.client()
    account = await h.enroll(a)
    b = h.client()
    h.clock.advance(seconds=30)
    challenge = (await h.login_password(b, account.email))["challenge"]
    code = h.code(account.totp_secret)
    ok = await b.post("/login/2fa", json={"challenge": challenge, "method": "totp", "code": code})
    assert ok.status_code == 200
    c = h.client()
    challenge2 = (await h.login_password(c, account.email))["challenge"]
    replay = await c.post(
        "/login/2fa", json={"challenge": challenge2, "method": "totp", "code": code}
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "invalid_second_factor"


async def test_challenge_is_single_use_limited_and_expires(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    h.clock.advance(seconds=30)
    challenge = (await h.login_password(c, account.email))["challenge"]
    for _ in range(5):
        r = await c.post(
            "/login/2fa", json={"challenge": challenge, "method": "totp", "code": "000000"}
        )
        assert r.status_code == 401
    right = h.code(account.totp_secret)
    exhausted = await c.post(
        "/login/2fa", json={"challenge": challenge, "method": "totp", "code": right}
    )
    assert exhausted.status_code == 401  # 5 wrong attempts burn the challenge

    challenge = (await h.login_password(c, account.email))["challenge"]
    h.clock.advance(minutes=5, seconds=1)
    late = await c.post(
        "/login/2fa",
        json={"challenge": challenge, "method": "totp", "code": h.code(account.totp_secret)},
    )
    assert late.status_code == 401


async def test_recovery_code_works_once(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    code = account.recovery_codes[0]
    for expected in (200, 401):
        challenge = (await h.login_password(h.client(), account.email))["challenge"]
        r = await h.client().post(
            "/login/2fa", json={"challenge": challenge, "method": "recovery", "code": code.upper()}
        )
        assert r.status_code == expected


async def test_enrolment_only_once(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    challenge = (await h.login_password(c, account.email))["challenge"]
    r = await c.post("/login/2fa/totp/enroll", json={"challenge": challenge})
    assert r.status_code == 401  # can't replace an existing factor through the login flow


async def test_csrf_and_origin_required_on_unsafe_methods(h: Harness) -> None:
    c = h.client()
    await h.enroll(c)
    assert (await c.post("/logout")).json()["error"]["code"] == "csrf_failed"
    wrong = await c.post("/logout", headers={"x-csrf-token": "0" * 64})
    assert wrong.json()["error"]["code"] == "csrf_failed"
    evil = await c.post("/logout", headers={**csrf(c), "origin": "https://evil.example"})
    assert evil.json()["error"]["code"] == "csrf_failed"
    assert (await c.get("/me")).status_code == 200  # safe methods need no token


async def test_session_cookie_attributes(h: Harness) -> None:
    c = h.client()
    challenge = (await h.login_password(c, await h.signup(c)))["challenge"]
    secret = (await c.post("/login/2fa/totp/enroll", json={"challenge": challenge})).json()[
        "secret"
    ]
    h.clock.advance(seconds=30)
    r = await c.post(
        "/login/2fa/totp/confirm", json={"challenge": challenge, "code": h.code(secret)}
    )
    cookies = r.headers.get_list("set-cookie")
    session = next(v for v in cookies if v.startswith("__Host-du_session="))
    for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attr.lower() in session.lower()
    assert "domain=" not in session.lower()
    token = next(v for v in cookies if v.startswith("__Host-du_csrf="))
    assert "httponly" not in token.lower()


async def test_idle_and_absolute_timeouts(h: Harness) -> None:
    c = h.client()
    await h.enroll(c)
    h.clock.advance(minutes=29)
    assert (await c.get("/me")).status_code == 200  # activity refreshes the idle timer
    h.clock.advance(minutes=29)
    assert (await c.get("/me")).status_code == 200
    h.clock.advance(minutes=31)
    assert (await c.get("/me")).status_code == 401

    d = h.client()
    await h.enroll(d)
    for _ in range(25):  # keep it busy for > 12 h
        h.clock.advance(minutes=29)
        if (await d.get("/me")).status_code != 200:
            break
    assert (await d.get("/me")).status_code == 401


async def test_stolen_cookie_from_another_browser_is_rejected(
    h: Harness, db: TemporaryDatabase
) -> None:
    c = h.client(user_agent=CHROME)
    await h.enroll(c)
    thief = h.client(user_agent=FIREFOX)
    thief.cookies.set(
        "__Host-du_session", c.cookies.get("__Host-du_session") or "", domain="identity.test"
    )
    assert (await thief.get("/me")).status_code == 401
    assert (await c.get("/me")).status_code == 401  # the session is revoked, not just refused
    async with db.admin.connect() as conn:
        types: list[str] = list((await conn.execute(select(outbox.c.event_type))).scalars())
    assert "security.session.anomaly" in types


async def test_step_up_window_and_session_rotation(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    body = {"kind": "sk", "name": "server"}
    assert (
        await c.post("/api-keys", json=body, headers=csrf(c))
    ).status_code == 201  # 2FA just happened
    h.clock.advance(minutes=10, seconds=1)
    stale = await c.post("/api-keys", json=body, headers=csrf(c))
    assert stale.status_code == 403
    assert stale.json()["error"]["code"] == "step_up_required"
    old_cookie = c.cookies.get("__Host-du_session")
    bad = await c.post("/2fa/step-up", json={"method": "totp", "code": "000000"}, headers=csrf(c))
    assert bad.status_code == 401
    await h.step_up(c, account)
    assert c.cookies.get("__Host-du_session") != old_cookie  # privilege change rotates the token
    assert (await c.post("/api-keys", json=body, headers=csrf(c))).status_code == 201
    replayed = h.client()
    replayed.cookies.set("__Host-du_session", old_cookie or "", domain="identity.test")
    assert (await replayed.get("/me")).status_code == 401


async def test_passkey_register_login_and_clone_detection(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    key = SoftAuthenticator(rp_id=RP_ID, origin=ORIGIN)
    options = (await c.post("/2fa/webauthn/register/options", headers=csrf(c))).json()["options"]
    assert options["rp"]["id"] == RP_ID
    assert options["authenticatorSelection"]["userVerification"] == "required"
    r = await c.post(
        "/2fa/webauthn/register",
        json={"credential": key.register(options), "name": "YubiKey"},
        headers=csrf(c),
    )
    assert r.status_code == 201, r.text
    assert h.last_mail(account.email).template == Template.TWO_FACTOR_CHANGED

    d = h.client()
    login = await h.login_password(d, account.email)
    assert login["methods"][0] == "webauthn"
    opts = (
        await d.post("/login/2fa/webauthn/options", json={"challenge": login["challenge"]})
    ).json()["options"]
    ok = await d.post(
        "/login/2fa",
        json={
            "challenge": login["challenge"],
            "method": "webauthn",
            "credential": key.assert_(opts),
        },
    )
    assert ok.status_code == 200, ok.text

    e = h.client()
    login = await h.login_password(e, account.email)
    opts = (
        await e.post("/login/2fa/webauthn/options", json={"challenge": login["challenge"]})
    ).json()["options"]
    cloned = key.assert_(opts, count=1)  # counter went backwards: a cloned authenticator
    r = await e.post(
        "/login/2fa",
        json={"challenge": login["challenge"], "method": "webauthn", "credential": cloned},
    )
    assert r.status_code == 401

    f = h.client()
    login = await h.login_password(f, account.email)
    opts = (
        await f.post("/login/2fa/webauthn/options", json={"challenge": login["challenge"]})
    ).json()["options"]
    phished = key.assert_(opts, origin="https://evil.example")
    r = await f.post(
        "/login/2fa",
        json={"challenge": login["challenge"], "method": "webauthn", "credential": phished},
    )
    assert r.status_code == 401


async def test_passkey_step_up_and_factor_removal_rules(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    refused = await c.delete("/2fa/totp", headers=csrf(c))
    assert refused.status_code == 400  # it's the only factor
    key = SoftAuthenticator(rp_id=RP_ID, origin=ORIGIN)
    options = (await c.post("/2fa/webauthn/register/options", headers=csrf(c))).json()["options"]
    cred_id = (
        await c.post(
            "/2fa/webauthn/register",
            json={"credential": key.register(options), "name": "k"},
            headers=csrf(c),
        )
    ).json()["id"]
    h.clock.advance(minutes=11)
    opts = (await c.post("/2fa/step-up/webauthn/options", headers=csrf(c))).json()["options"]
    r = await c.post(
        "/2fa/step-up",
        json={"method": "webauthn", "credential": key.assert_(opts)},
        headers=csrf(c),
    )
    assert r.status_code == 200
    assert (await c.delete("/2fa/totp", headers=csrf(c))).status_code == 200
    me = (await c.get("/me")).json()["two_factor"]
    assert me["totp"] is False and len(me["passkeys"]) == 1
    last = await c.delete(f"/2fa/webauthn/{cred_id}", headers=csrf(c))
    assert last.status_code == 400
    assert account.email


async def test_recovery_codes_regenerate_needs_step_up(h: Harness) -> None:
    c = h.client()
    account = await h.enroll(c)
    h.clock.advance(minutes=11)
    assert (await c.post("/2fa/recovery-codes", headers=csrf(c))).status_code == 403
    await h.step_up(c, account)
    fresh = (await c.post("/2fa/recovery-codes", headers=csrf(c))).json()["recovery_codes"]
    assert len(fresh) == 10 and set(fresh).isdisjoint(account.recovery_codes)
    challenge = (await h.login_password(h.client(), account.email))["challenge"]
    old = await h.client().post(
        "/login/2fa",
        json={"challenge": challenge, "method": "recovery", "code": account.recovery_codes[1]},
    )
    assert old.status_code == 401


async def test_switch_mode_rotates_session(h: Harness) -> None:
    c = h.client()
    await h.enroll(c)
    before = c.cookies.get("__Host-du_session")
    r = await c.post("/session", json={"livemode": True}, headers=csrf(c))
    assert r.json()["livemode"] is True
    assert c.cookies.get("__Host-du_session") != before
    assert (await c.get("/me")).json()["livemode"] is True
    other = await c.post(
        "/session", json={"merchant_id": "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"}, headers=csrf(c)
    )
    assert other.status_code == 404
