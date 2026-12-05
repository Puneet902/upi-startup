"""Preferences and unsubscribe over HTTP."""

from datetime import timedelta

import pytest

from app.domain.tokens import make_token
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import IDS, T0, Harness

pytestmark = pytest.mark.integration
MID = IDS.new("mer")
ROLES = ("owner", "admin", "developer", "finance", "viewer")


async def test_defaults_patch_and_per_user_isolation(h: Harness) -> None:
    c = h.client()
    me, other = IDS.new("usr"), IDS.new("usr")
    got = await c.get("/notification-preferences", headers=h.headers(MID, user_id=me))
    assert got.json() == {
        "object": "notification_preferences",
        "security": True,
        "attention": True,
        "adapter": True,
        "webhooks": True,
    }
    r = await c.patch(
        "/notification-preferences",
        json={"adapter": False, "security": True},
        headers=h.headers(MID, user_id=me),
    )
    assert r.status_code == 200 and r.json()["adapter"] is False and r.json()["attention"] is True
    r = await c.patch(
        "/notification-preferences", json={"webhooks": False}, headers=h.headers(MID, user_id=me)
    )
    assert r.json()["adapter"] is False and r.json()["webhooks"] is False  # earlier change kept
    r = await c.patch(
        "/notification-preferences", json={"adapter": True}, headers=h.headers(MID, user_id=me)
    )
    assert r.json()["adapter"] is True
    theirs = await c.get("/notification-preferences", headers=h.headers(MID, user_id=other))
    assert theirs.json()["webhooks"] is True  # another person's choices are theirs alone


@pytest.mark.parametrize("role", ROLES)
async def test_every_dashboard_role_may_manage_their_own(h: Harness, role: str) -> None:
    c = h.client()
    hdr = h.headers(MID, role=role, user_id=IDS.new("usr"))  # type: ignore[arg-type]
    assert (await c.get("/notification-preferences", headers=hdr)).status_code == 200
    assert (
        await c.patch("/notification-preferences", json={"attention": False}, headers=hdr)
    ).status_code == 200


async def test_security_cannot_be_disabled_and_input_is_strict(h: Harness) -> None:
    c = h.client()
    hdr = h.headers(MID, user_id=IDS.new("usr"))
    r = await c.patch("/notification-preferences", json={"security": False}, headers=hdr)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"
    assert r.json()["error"]["param"] == "security"
    assert (await c.get("/notification-preferences", headers=hdr)).json()["security"] is True
    r = await c.patch("/notification-preferences", json={"sms": True}, headers=hdr)
    assert r.json()["error"]["code"] == "unknown_field"
    r = await c.patch("/notification-preferences", json={"attention": "maybe"}, headers=hdr)
    assert r.json()["error"]["code"] == "invalid_parameter"


async def test_requires_a_dashboard_token(h: Harness) -> None:
    c = h.client()
    assert (await c.get("/notification-preferences")).status_code == 401
    assert (await c.patch("/notification-preferences", json={})).status_code == 401
    assert (
        await c.get("/notification-preferences", headers={"Authorization": "Bearer junk"})
    ).status_code == 401


async def test_unsubscribe_tokens(h: Harness) -> None:
    c = h.client()
    key, me = h.svc.unsubscribe_key, IDS.new("usr")
    good = make_token(key, me, "webhooks", h.clock.now())
    r = await c.get(f"/unsubscribe/{good}")
    assert r.json() == {"status": "unsubscribed", "category": "webhooks"}
    assert (await c.get(f"/unsubscribe/{good}")).status_code == 200  # idempotent
    prefs = await c.get("/notification-preferences", headers=h.headers(MID, user_id=me))
    assert prefs.json()["webhooks"] is False and prefs.json()["attention"] is True
    payload, mac = good.split(".")
    for bad in (f"{payload}.{mac[::-1]}", f"{payload}x.{mac}", "garbage", good + "."):
        r = await c.get(f"/unsubscribe/{bad}")
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_token", bad
    h.clock.advance(days=31)
    expired = await c.get(f"/unsubscribe/{good}")
    assert expired.status_code == 400 and expired.json()["error"]["code"] == "invalid_token"
    assert T0 + timedelta(days=31) == h.clock.now()


async def test_every_route_has_a_policy(h: Harness) -> None:
    assert_routes_have_policy(h.app)
    policies = {k: v for k, v in route_policies(h.app).items() if k[0] != "HEAD"}
    roles = "roles:admin,developer,finance,owner,viewer"
    assert policies[("GET", "/notification-preferences")] == [roles]
    assert policies[("PATCH", "/notification-preferences")] == [roles]
    assert policies[("GET", "/unsubscribe/{token}")] == ["public"]
