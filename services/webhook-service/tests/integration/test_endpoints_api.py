"""Endpoint management API: validation, SSRF at create/update, secrets, isolation, scopes."""

from typing import Any

import pytest
from sqlalchemy import select, text

from app.repo.tables import deliveries, endpoints
from directupi_common.testing import TemporaryDatabase
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import Harness, new_merchant

pytestmark = pytest.mark.integration
URL = "https://hooks.merchant.example/webhook"


async def test_create_returns_the_secret_once_and_never_again(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    c = h.client()
    r = await c.post(
        "/webhook-endpoints",
        json={"url": URL, "enabled_events": ["order.paid"], "description": "prod"},
        headers=h.headers(mid),
    )
    assert r.status_code == 201
    body = r.json()
    secret = body["secret"]
    assert secret.startswith("whsec_")
    assert len(secret) == len("whsec_") + 43
    assert body["id"].startswith("we_")
    assert (body["object"], body["livemode"], body["status"]) == (
        "webhook_endpoint",
        False,
        "enabled",
    )
    assert body["enabled_events"] == ["order.paid"]
    assert body["description"] == "prod"
    got = await c.get(f"/webhook-endpoints/{body['id']}", headers=h.headers(mid))
    assert got.status_code == 200
    assert "secret" not in got.json()
    assert secret not in got.text
    listed = await c.get("/webhook-endpoints", headers=h.headers(mid))
    assert secret not in listed.text
    assert [e["id"] for e in listed.json()["data"]] == [body["id"]]
    async with db.admin.connect() as conn:
        row = (await conn.execute(select(endpoints.c.secret_encrypted))).one()
    assert secret.encode() not in bytes(row.secret_encrypted)
    assert h.svc.decrypt_secret(body["id"], bytes(row.secret_encrypted)) == secret
    with pytest.raises(Exception, match="cannot decrypt"):
        h.svc.decrypt_secret("we_01JD3Z0000000000000000000A", bytes(row.secret_encrypted))


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://hooks.merchant.example/x", "https_required"),
        ("https://user:pw@hooks.merchant.example/x", "userinfo_or_missing_host"),
        ("https://127.0.0.1/x", "ip_literal"),
        ("https://169.254.169.254/latest/meta-data", "ip_literal"),
        ("https://[::1]/x", "ip_literal"),
        ("https://hooks.merchant.example:8080/x", "port_not_allowed"),
        ("https://localhost/x", "not_a_public_hostname"),
        ("https://hooks.merchant.example/" + "a" * 2100, "url_too_long"),
    ],
)
async def test_create_rejects_bad_urls(h: Harness, url: str, reason: str) -> None:
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": url, "enabled_events": ["*"]},
        headers=h.headers(new_merchant()),
    )
    assert r.status_code == 400
    err = r.json()["error"]
    assert (err["code"], err["param"]) == ("invalid_parameter", "url")
    assert reason in err["message"]


@pytest.mark.parametrize(
    "address",
    [
        "10.1.2.3",
        "192.168.0.7",
        "127.0.0.1",
        "100.64.1.1",
        "169.254.169.254",
        "fd00::1",
        "::ffff:10.0.0.1",
    ],
)
async def test_create_rejects_names_resolving_to_private_space(h: Harness, address: str) -> None:
    h.resolver.set("internal.merchant.example", [address])
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": "https://internal.merchant.example/x", "enabled_events": ["*"]},
        headers=h.headers(new_merchant()),
    )
    assert r.status_code == 400
    assert "blocked_address" in r.json()["error"]["message"]
    assert h.servers.calls == []


async def test_create_rejects_mixed_public_and_private_resolution(h: Harness) -> None:
    h.resolver.set("mixed.merchant.example", ["93.184.216.34", "10.0.0.5"])
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": "https://mixed.merchant.example/x", "enabled_events": ["*"]},
        headers=h.headers(new_merchant()),
    )
    assert r.status_code == 400


async def test_create_rejects_unresolvable_names(h: Harness) -> None:
    h.resolver.set("nxdomain.merchant.example", [])
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": "https://nxdomain.merchant.example/x", "enabled_events": ["*"]},
        headers=h.headers(new_merchant()),
    )
    assert r.status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {"url": URL},
        {"enabled_events": ["*"]},
        {"url": URL, "enabled_events": []},
        {"url": URL, "enabled_events": ["order.created"]},
        {"url": URL, "enabled_events": ["*", "order.paid"]},
        {"url": URL, "enabled_events": ["order.paid", "order.paid"]},
        {"url": URL, "enabled_events": ["*"], "description": "x" * 256},
        {"url": URL, "enabled_events": "order.paid"},
        {"url": URL, "enabled_events": ["*"], "livemode": True},
    ],
)
async def test_create_validates_the_body(h: Harness, body: dict[str, Any]) -> None:
    r = await h.client().post("/webhook-endpoints", json=body, headers=h.headers(new_merchant()))
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] in {"invalid_parameter", "unknown_field"}


async def test_unknown_field_gets_its_own_code(h: Harness) -> None:
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": URL, "enabled_events": ["*"], "secret": "mine"},
        headers=h.headers(new_merchant()),
    )
    assert r.json()["error"]["code"] == "unknown_field"


async def test_description_of_255_is_accepted(h: Harness) -> None:
    r = await h.client().post(
        "/webhook-endpoints",
        json={"url": URL, "enabled_events": ["*"], "description": "d" * 255},
        headers=h.headers(new_merchant()),
    )
    assert r.status_code == 201


async def test_at_most_16_endpoints_per_merchant_and_mode(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    for _ in range(16):
        await h.create_endpoint(mid)
    r = await c.post(
        "/webhook-endpoints", json={"url": URL, "enabled_events": ["*"]}, headers=h.headers(mid)
    )
    assert r.status_code == 400
    assert "16" in r.json()["error"]["message"]
    await h.create_endpoint(mid, livemode=True)
    await h.create_endpoint(new_merchant())


async def test_scopes_are_enforced(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid)
    ro = h.headers(mid, scopes=["webhooks:read"])
    assert (await c.get("/webhook-endpoints", headers=ro)).status_code == 200
    for method, path in [
        ("POST", "/webhook-endpoints"),
        ("PATCH", f"/webhook-endpoints/{ep['id']}"),
        ("DELETE", f"/webhook-endpoints/{ep['id']}"),
        ("POST", f"/webhook-endpoints/{ep['id']}/roll-secret"),
        ("POST", f"/webhook-endpoints/{ep['id']}/test"),
        ("POST", "/deliveries/whd_01JD3Z0000000000000000000A/replay"),
    ]:
        r = await c.request(method, path, json={}, headers=ro)
        assert r.status_code == 403, (method, path)
        assert r.json()["error"]["code"] == "insufficient_scope"
    writer_only = h.headers(mid, scopes=["webhooks:write"])
    assert (await c.get("/webhook-endpoints", headers=writer_only)).status_code == 403
    assert (await c.get("/events", headers=ro)).status_code == 403
    only_events = h.headers(mid, scopes=["events:read"])
    assert (await c.get("/events", headers=only_events)).status_code == 200
    assert (await c.get("/webhook-endpoints")).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert (await c.get("/webhook-endpoints", headers=bad)).status_code == 401


def test_every_route_declares_a_policy(h: Harness) -> None:
    assert_routes_have_policy(h.app)
    policies = route_policies(h.app)
    assert policies[("POST", "/webhook-endpoints")] == ["scopes:webhooks:write"]
    assert policies[("GET", "/events")] == ["scopes:events:read"]
    assert policies[("GET", "/deliveries")] == ["scopes:webhooks:read"]


async def test_other_merchants_and_other_modes_get_404_everywhere(h: Harness) -> None:
    a, b, c = new_merchant(), new_merchant(), h.client()
    ep = await h.create_endpoint(a)
    eid = ep["id"]
    delivered = await c.post(f"/webhook-endpoints/{eid}/test", headers=h.headers(a))
    did = delivered.json()["id"]
    for who in (h.headers(b), h.headers(a, livemode=True)):
        for method, path in [
            ("GET", f"/webhook-endpoints/{eid}"),
            ("PATCH", f"/webhook-endpoints/{eid}"),
            ("DELETE", f"/webhook-endpoints/{eid}"),
            ("POST", f"/webhook-endpoints/{eid}/roll-secret"),
            ("POST", f"/webhook-endpoints/{eid}/test"),
            ("POST", f"/deliveries/{did}/replay"),
        ]:
            r = await c.request(method, path, json={}, headers=who)
            assert r.status_code == 404, (method, path)
            assert r.json()["error"]["code"] == "resource_missing"
        assert (await c.get("/webhook-endpoints", headers=who)).json()["data"] == []
        assert (await c.get("/deliveries", headers=who)).json()["data"] == []
    assert (await c.get(f"/webhook-endpoints/{eid}", headers=h.headers(a))).status_code == 200


@pytest.mark.parametrize(
    "bad", ["nope", "we_123", "ord_01JD3Z0000000000000000000A", "whd_01JD3Z0000000000000000000A"]
)
async def test_malformed_or_wrong_prefix_ids_are_404(h: Harness, bad: str) -> None:
    mid, c = new_merchant(), h.client()
    for method, path in [
        ("GET", f"/webhook-endpoints/{bad}"),
        ("PATCH", f"/webhook-endpoints/{bad}"),
        ("DELETE", f"/webhook-endpoints/{bad}"),
        ("POST", f"/webhook-endpoints/{bad}/roll-secret"),
        ("POST", f"/webhook-endpoints/{bad}/test"),
        ("POST", f"/deliveries/{bad}/replay"),
        ("GET", f"/events/{bad}"),
    ]:
        r = await c.request(method, path, json={}, headers=h.headers(mid))
        assert r.status_code == 404, (method, path)


async def test_row_level_security_hides_rows_without_tenant_context(
    h: Harness, db: TemporaryDatabase
) -> None:
    await h.create_endpoint(new_merchant())
    async with db.app.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM endpoints"))).scalar_one() == 0
        assert (await conn.execute(text("SELECT count(*) FROM events"))).scalar_one() == 0
        assert (await conn.execute(text("SELECT count(*) FROM deliveries"))).scalar_one() == 0


async def test_patch_updates_fields_and_revalidates_the_url(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid)
    eid = ep["id"]
    r = await c.patch(
        f"/webhook-endpoints/{eid}",
        json={
            "url": "https://new.merchant.example:8443/h",
            "enabled_events": ["order.paid"],
            "description": "new",
        },
        headers=h.headers(mid),
    )
    assert r.status_code == 200
    assert (r.json()["url"], r.json()["enabled_events"], r.json()["description"]) == (
        "https://new.merchant.example:8443/h",
        ["order.paid"],
        "new",
    )
    assert "secret" not in r.json()
    cleared = await c.patch(
        f"/webhook-endpoints/{eid}", json={"description": None}, headers=h.headers(mid)
    )
    assert cleared.json()["description"] is None
    h.resolver.set("evil.merchant.example", ["10.0.0.1"])
    bodies: list[dict[str, Any]] = [
        {"url": "https://evil.merchant.example/x"},
        {"url": "http://new.merchant.example/x"},
        {"url": None},
        {"enabled_events": []},
        {"enabled_events": None},
        {"disabled": None},
        {"secret": "x"},
    ]
    for body in bodies:
        bad = await c.patch(f"/webhook-endpoints/{eid}", json=body, headers=h.headers(mid))
        assert bad.status_code == 400, body
    still = await c.get(f"/webhook-endpoints/{eid}", headers=h.headers(mid))
    assert still.json()["url"] == "https://new.merchant.example:8443/h"


async def test_disable_and_enable_by_merchant(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid)
    path = f"/webhook-endpoints/{ep['id']}"
    off = await c.patch(path, json={"disabled": True}, headers=h.headers(mid))
    assert (off.json()["status"], off.json()["disabled_reason"]) == (
        "disabled",
        "disabled_by_merchant",
    )
    on = await c.patch(path, json={"disabled": False}, headers=h.headers(mid))
    assert (on.json()["status"], on.json()["disabled_reason"]) == ("enabled", None)


async def test_delete_removes_the_endpoint_and_its_deliveries(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid)
    await c.post(f"/webhook-endpoints/{ep['id']}/test", headers=h.headers(mid))
    r = await c.delete(f"/webhook-endpoints/{ep['id']}", headers=h.headers(mid))
    assert r.json() == {"id": ep["id"], "object": "webhook_endpoint", "deleted": True}
    gone = await c.get(f"/webhook-endpoints/{ep['id']}", headers=h.headers(mid))
    assert gone.status_code == 404
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(deliveries.c.id))).all() == []
        assert (await conn.execute(text("SELECT count(*) FROM delivery_queue"))).scalar_one() == 0


async def test_endpoint_pagination(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    ids = [(await h.create_endpoint(mid))["id"] for _ in range(5)]
    hdr = h.headers(mid)
    first = (await c.get("/webhook-endpoints?limit=2", headers=hdr)).json()
    assert first["has_more"] is True
    assert [e["id"] for e in first["data"]] == sorted(ids, reverse=True)[:2]
    q2 = f"/webhook-endpoints?limit=2&starting_after={first['next_cursor']}"
    second = (await c.get(q2, headers=hdr)).json()
    q3 = f"/webhook-endpoints?limit=2&starting_after={second['next_cursor']}"
    third = (await c.get(q3, headers=hdr)).json()
    assert third["has_more"] is False
    assert third["next_cursor"] is None
    everything = first["data"] + second["data"] + third["data"]
    assert [e["id"] for e in everything] == sorted(ids, reverse=True)
    for q in ("limit=0", "limit=101", "starting_after=bogus", "starting_after=" + "x" * 65):
        assert (await c.get(f"/webhook-endpoints?{q}", headers=hdr)).status_code == 400
