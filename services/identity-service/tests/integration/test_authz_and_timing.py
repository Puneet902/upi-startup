"""Authorization matrix (docs/10 §3: every route and caller) and login timing (no enumeration)."""

import statistics
import time

import pytest
from fastapi import FastAPI

from directupi_common.testing import TemporaryDatabase
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import PASSWORD, Harness, build, running

pytestmark = pytest.mark.integration

PUBLIC_ORIGIN = ["public+origin"]
SESSION = ["session"]
STEP_UP = ["session+step_up"]
EXPECTED: dict[tuple[str, str], list[str]] = {
    ("GET", "/healthz"): ["public"],
    ("GET", "/readyz"): ["public"],
    ("GET", "/metrics"): ["cluster_internal"],
    ("GET", "/.well-known/jwks.json"): ["public"],
    ("POST", "/signup"): PUBLIC_ORIGIN,
    ("POST", "/email/verify"): PUBLIC_ORIGIN,
    ("POST", "/login"): PUBLIC_ORIGIN,
    ("POST", "/login/2fa"): PUBLIC_ORIGIN,
    ("POST", "/login/2fa/totp/enroll"): PUBLIC_ORIGIN,
    ("POST", "/login/2fa/totp/confirm"): PUBLIC_ORIGIN,
    ("POST", "/login/2fa/webauthn/options"): PUBLIC_ORIGIN,
    ("POST", "/password/reset/request"): PUBLIC_ORIGIN,
    ("POST", "/password/reset/confirm"): PUBLIC_ORIGIN,
    ("POST", "/logout"): SESSION,
    ("POST", "/sessions/revoke-all"): SESSION,
    ("GET", "/me"): SESSION,
    ("POST", "/session"): SESSION,
    ("POST", "/2fa/step-up"): SESSION,
    ("POST", "/2fa/step-up/webauthn/options"): SESSION,
    ("POST", "/2fa/webauthn/register/options"): STEP_UP,
    ("POST", "/2fa/webauthn/register"): STEP_UP,
    ("DELETE", "/2fa/webauthn/{credential_id}"): STEP_UP,
    ("DELETE", "/2fa/totp"): STEP_UP,
    ("POST", "/2fa/recovery-codes"): STEP_UP,
    ("GET", "/team/members"): SESSION,
    ("POST", "/team/members"): ["session:manage_team+step_up"],
    ("PATCH", "/team/members/{user_id}"): ["session:manage_team+step_up"],
    ("DELETE", "/team/members/{user_id}"): ["session:manage_team+step_up"],
    ("DELETE", "/team/invites/{invite_id}"): ["session:manage_team+step_up"],
    ("POST", "/invites/accept"): SESSION,
    ("GET", "/api-keys"): ["session:manage_api_keys"],
    ("POST", "/api-keys"): ["session:manage_api_keys+step_up"],
    ("POST", "/api-keys/{key_id}/roll"): ["session:manage_api_keys+step_up"],
    ("DELETE", "/api-keys/{key_id}"): ["session:manage_api_keys+step_up"],
    ("POST", "/internal/introspect"): ["service:edge-gateway"],
    ("GET", "/internal/recipients"): ["service:notification-service"],
    ("GET", "/internal/whoami"): ["scopes:"],
}


def test_every_route_has_exactly_the_reviewed_policy(h: Harness) -> None:
    app: FastAPI = h.app
    assert_routes_have_policy(app)
    actual = {k: v for k, v in route_policies(app).items() if k[0] != "HEAD"}
    assert (
        actual == EXPECTED
    ), "a route was added or its policy changed: review it and update EXPECTED"


async def test_unauthenticated_calls_to_session_routes_are_refused(h: Harness) -> None:
    c = h.client()
    for (method, path), policy in EXPECTED.items():
        if not policy[0].startswith("session"):
            continue
        concrete = (
            path.replace("{user_id}", "usr_x")
            .replace("{key_id}", "key_x")
            .replace("{invite_id}", "inv_x")
            .replace("{credential_id}", "c")
        )
        r = await c.request(method, concrete, json={})
        assert r.status_code == 401, (method, path, r.status_code)
        assert r.json()["error"]["code"] == "session_invalid"


async def test_login_timing_does_not_reveal_accounts(db: TemporaryDatabase) -> None:
    """Production Argon2 cost; compare median latency for a real account (wrong password) and an
    unknown email. A real difference would be the cost of one Argon2 hash (tens of ms)."""
    harness = build(
        db.app_url.render_as_string(hide_password=False),
        argon2_memory_kib=65536,
        argon2_time_cost=3,
    )
    async with running(harness.app):
        c = harness.client()
        email = await harness.signup(c)

        async def sample(addr: str) -> float:
            harness.clock.advance(minutes=20)  # stay clear of throttling
            start = time.perf_counter()
            r = await c.post("/login", json={"email": addr, "password": PASSWORD + "x"})
            elapsed = time.perf_counter() - start
            assert r.status_code == 401
            return elapsed

        await sample(email)  # warm-up
        known, unknown = [], []
        for _ in range(12):
            known.append(await sample(email))
            unknown.append(await sample("nobody-here@example.com"))
        await c.aclose()
    k, u = statistics.median(known), statistics.median(unknown)
    assert abs(k - u) < 0.5 * min(k, u), (k, u)


async def test_readyz_checks_db_and_migration_head(h: Harness) -> None:
    r = await h.client().get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"] == {"db": "ok", "migrations": "ok"}


async def test_scoped_rejects_unknown_rls_setting(h: Harness) -> None:
    from app.repo.scope import scoped

    with pytest.raises(ValueError, match="unknown RLS settings"):
        async with scoped(h.app.state.services.sessions, tenant="x"):
            pass
