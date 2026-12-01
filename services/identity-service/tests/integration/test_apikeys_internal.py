"""M1.4: API keys, introspection, internal JWT minting, JWKS and key rotation."""

from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.keys import ROTATE_AFTER
from app.repo.tables import api_keys, metadata
from directupi_common.auth import InternalJwtVerifier, keys_from_jwks
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness, csrf

pytestmark = pytest.mark.integration
outbox = metadata.tables["outbox"]


def _edge(h: Harness) -> dict[str, str]:
    return {"x-service-token": h.settings.edge_service_token.get_secret_value()}


async def _introspect(h: Harness, key: str, audience: str = "identity-service") -> dict[str, Any]:
    r = await h.client().post(
        "/internal/introspect", json={"key": key, "audience": audience}, headers=_edge(h)
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _new_key(h: Harness, c: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    r = await c.post("/api-keys", json={"kind": "sk", "name": "server", **body}, headers=csrf(c))
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def test_create_list_and_secret_shown_once(h: Harness, db: TemporaryDatabase) -> None:
    c = h.client()
    acct = await h.enroll(c)
    key = await _new_key(h, c)
    assert key["secret"].startswith(f"du_test_sk_{key['id']}_")
    assert key["livemode"] is False and "orders:write" in key["scopes"]
    listed = (await c.get("/api-keys")).json()["data"]
    assert [k["id"] for k in listed] == [key["id"]]
    assert "secret" not in listed[0]
    async with db.admin.connect() as conn:
        row = (await conn.execute(select(api_keys))).one()
        events = (await conn.execute(select(outbox.c.event_type, outbox.c.payload))).all()
    secret_part = key["secret"].rsplit("_", 1)[1]
    assert secret_part not in row.secret_hmac and len(row.secret_hmac) == 64
    created = [e for e in events if e.event_type == "apikey.created"]
    assert created and secret_part not in str(created[0].payload)
    assert acct.merchant_id == row.merchant_id


async def test_key_validation_and_live_mode_refused(h: Harness) -> None:
    c = h.client()
    await h.enroll(c)
    pk = await _new_key(h, c, kind="pk")
    assert pk["scopes"] == ["orders:status", "checkout:read"]
    for body in (
        {"kind": "pk", "scopes": ["orders:write"]},
        {"kind": "sk", "ip_allowlist": ["not-an-ip"]},
    ):
        r = await c.post("/api-keys", json={"name": "x", **body}, headers=csrf(c))
        assert r.json()["error"]["code"] == "invalid_parameter"
    restricted = await _new_key(
        h, c, scopes=["orders:read"], ip_allowlist=["203.0.113.0/24", "198.51.100.7"]
    )
    assert restricted["ip_allowlist"] == ["198.51.100.7/32", "203.0.113.0/24"]
    await c.post("/session", json={"livemode": True}, headers=csrf(c))
    live = await c.post("/api-keys", json={"kind": "sk", "name": "x"}, headers=csrf(c))
    assert live.json()["error"]["code"] == "merchant_not_live"  # fails closed until go-live (M5)


async def test_roles_and_step_up_for_keys(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    from tests.integration.test_team import _member

    finance, _ = await _member(h, owner, acct, "finance")
    assert (await finance.get("/api-keys")).status_code == 403
    dev, dev_acct = await _member(h, owner, acct, "developer")
    assert (await dev.get("/api-keys")).status_code == 200
    h.clock.advance(minutes=11)
    assert (await dev.get("/api-keys")).status_code == 200  # listing needs no step-up
    r = await dev.post("/api-keys", json={"kind": "sk", "name": "x"}, headers=csrf(dev))
    assert r.json()["error"]["code"] == "step_up_required"
    await h.step_up(dev, dev_acct)
    assert (
        await dev.post("/api-keys", json={"kind": "sk", "name": "x"}, headers=csrf(dev))
    ).status_code == 201


async def test_introspect_active_key_and_token_verifies_with_jwks(h: Harness) -> None:
    c = h.client()
    acct = await h.enroll(c)
    key = await _new_key(h, c)
    info = await _introspect(h, key["secret"], audience="order-service")
    assert info["active"] is True
    assert (info["key_id"], info["merchant_id"], info["livemode"]) == (
        key["id"],
        acct.merchant_id,
        False,
    )
    jwks = (await h.client().get("/.well-known/jwks.json")).json()
    assert all("d" not in k for k in jwks["keys"])
    verifier = InternalJwtVerifier(keys_from_jwks(jwks), audience="order-service", clock=h.clock)
    claims = verifier.verify(info["token"])
    assert (
        claims.sub == key["id"]
        and claims.actor_type == "api_key"
        and claims.scopes == key["scopes"]
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda k: k[:-1] + ("A" if k[-1] != "A" else "B"),  # wrong secret
        lambda k: k.replace("du_test_", "du_live_"),  # wrong mode
        lambda k: k.replace("_sk_", "_pk_"),  # wrong kind
        lambda k: "du_test_sk_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,  # unknown id
        lambda k: "garbage",
    ],
)
async def test_introspect_rejects_without_leaking(h: Harness, mutate: Any) -> None:
    c = h.client()
    await h.enroll(c)
    key = await _new_key(h, c)
    assert await _introspect(h, mutate(key["secret"])) == {"active": False, "reason": "invalid"}


async def test_revoke_and_roll(h: Harness, db: TemporaryDatabase) -> None:
    c = h.client()
    acct = await h.enroll(c)
    first = await _new_key(h, c)
    rolled = await c.post(f"/api-keys/{first['id']}/roll", json={"grace_hours": 2}, headers=csrf(c))
    second = rolled.json()
    assert rolled.status_code == 201 and second["id"] != first["id"]
    assert (await _introspect(h, first["secret"]))[
        "active"
    ] is True  # still inside the grace period
    h.clock.advance(hours=2)
    assert await _introspect(h, first["secret"]) == {"active": False, "reason": "revoked"}
    await h.login(c, acct)  # the dashboard session idled out during those 2 hours
    third = (
        await c.post(f"/api-keys/{second['id']}/roll", json={"grace_hours": 0}, headers=csrf(c))
    ).json()
    assert (await _introspect(h, second["secret"]))["reason"] == "revoked"
    assert (await c.delete(f"/api-keys/{third['id']}", headers=csrf(c))).status_code == 200
    assert (await _introspect(h, third["secret"]))["reason"] == "revoked"
    assert (await c.delete(f"/api-keys/{third['id']}", headers=csrf(c))).status_code == 404
    bad_grace = await c.post(
        f"/api-keys/{third['id']}/roll", json={"grace_hours": 25}, headers=csrf(c)
    )
    assert bad_grace.status_code == 400
    async with db.admin.connect() as conn:
        types: list[str] = list((await conn.execute(select(outbox.c.event_type))).scalars())
    assert types.count("apikey.revoked") == 2 and types.count("apikey.rolled") == 2


async def test_keys_are_isolated_between_merchants(h: Harness) -> None:
    a, b = h.client(), h.client()
    await h.enroll(a)
    await h.enroll(b)
    key = await _new_key(h, a)
    assert (await b.get("/api-keys")).json()["data"] == []
    assert (await b.delete(f"/api-keys/{key['id']}", headers=csrf(b))).status_code == 404
    assert (
        await b.post(f"/api-keys/{key['id']}/roll", json={}, headers=csrf(b))
    ).status_code == 404


async def test_internal_routes_need_service_token_and_no_proxy(h: Harness) -> None:
    body = {"key": "x", "audience": "identity-service"}
    assert (await h.client().post("/internal/introspect", json=body)).status_code == 404
    wrong = {"x-service-token": "nope"}
    assert (
        await h.client().post("/internal/introspect", json=body, headers=wrong)
    ).status_code == 404
    proxied = {**_edge(h), "x-forwarded-for": "198.51.100.1"}
    assert (
        await h.client().post("/internal/introspect", json=body, headers=proxied)
    ).status_code == 404
    bad_aud = {"key": "x", "audience": "evil-service"}
    r = await h.client().post("/internal/introspect", json=bad_aud, headers=_edge(h))
    assert r.json()["error"]["code"] == "invalid_parameter"


async def test_whoami_accepts_only_identity_audience_tokens(h: Harness) -> None:
    c = h.client()
    acct = await h.enroll(c)
    key = await _new_key(h, c)
    good = (await _introspect(h, key["secret"]))["token"]
    r = await h.client().get("/internal/whoami", headers={"authorization": f"Bearer {good}"})
    assert r.json()["merchant_id"] == acct.merchant_id and r.json()["actor_type"] == "api_key"
    other = (await _introspect(h, key["secret"], audience="order-service"))["token"]
    assert (
        await h.client().get("/internal/whoami", headers={"authorization": f"Bearer {other}"})
    ).status_code == 401
    h.clock.advance(minutes=6)
    assert (
        await h.client().get("/internal/whoami", headers={"authorization": f"Bearer {good}"})
    ).status_code == 401


async def test_signing_key_rotation(h: Harness) -> None:
    c = h.client()
    await h.enroll(c)
    key = await _new_key(h, c)
    keys = h.app.state.services.keys
    before = (await h.client().get("/.well-known/jwks.json")).json()["keys"]
    old_token = (await _introspect(h, key["secret"]))["token"]
    assert await keys.rotate_if_due() is False  # not due yet
    h.clock.advance(days=ROTATE_AFTER.days)
    assert await keys.rotate_if_due() is True
    await keys.load()
    after = (await h.client().get("/.well-known/jwks.json")).json()["keys"]
    assert len(before) == 1 and len(after) == 2
    assert {k["kid"] for k in before} < {k["kid"] for k in after}
    verifier = InternalJwtVerifier(
        keys_from_jwks({"keys": after}), audience="identity-service", clock=h.clock
    )
    new_token = (await _introspect(h, key["secret"]))["token"]
    assert verifier.verify(new_token).sub == key["id"]
    assert old_token != new_token
    h.clock.advance(days=ROTATE_AFTER.days)
    assert await keys.rotate_if_due() is True
    await keys.load()
    third = (await h.client().get("/.well-known/jwks.json")).json()["keys"]
    assert len(third) == 2 and before[0]["kid"] not in {k["kid"] for k in third}  # oldest retired
