"""`/internal/recipients`: notification-service's own token, verified active members only."""

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import insert, select, update

from app.repo.tables import memberships, users
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Account, Harness
from tests.integration.test_team import _member

pytestmark = pytest.mark.integration


def _notify(h: Harness) -> dict[str, str]:
    return {"x-service-token": h.settings.notify_service_token.get_secret_value()}


def _edge(h: Harness) -> dict[str, str]:
    return {"x-service-token": h.settings.edge_service_token.get_secret_value()}


async def _get(h: Harness, merchant_id: str, roles: str, headers: dict[str, str]) -> Any:
    return await h.client().get(
        "/internal/recipients", params={"merchant_id": merchant_id, "roles": roles}, headers=headers
    )


async def test_returns_requested_roles_only(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    _, admin = await _member(h, owner, acct, "admin")
    _, dev = await _member(h, owner, acct, "developer")
    r = await _get(h, acct.merchant_id, "owner,admin", _notify(h))
    assert r.status_code == 200
    assert {(m["email"], m["role"]) for m in r.json()["data"]} == {
        (acct.email, "owner"),
        (admin.email, "admin"),
    }
    assert all(m["user_id"].startswith("usr_") for m in r.json()["data"])
    only_dev = (await _get(h, acct.merchant_id, "developer", _notify(h))).json()["data"]
    assert [m["email"] for m in only_dev] == [dev.email]


async def test_token_separation_both_ways(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    for headers in (_edge(h), {}, {"x-service-token": "wrong"}):
        r = await _get(h, acct.merchant_id, "owner", headers)
        assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing"
    # The notify token must not open an edge-only route.
    r = await h.client().post(
        "/internal/introspect",
        json={"key": "x", "audience": "identity-service"},
        headers=_notify(h),
    )
    assert r.status_code == 404
    # Through an ingress: refused even with the right token.
    r = await h.client().get(
        "/internal/recipients",
        params={"merchant_id": acct.merchant_id, "roles": "owner"},
        headers={**_notify(h), "x-forwarded-for": "198.51.100.1"},
    )
    assert r.status_code == 404


async def test_validation(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    for mid, roles in ((acct.merchant_id, "root"), (acct.merchant_id, ""), ("bad", "owner")):
        r = await _get(h, mid, roles, _notify(h))
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"


async def test_only_verified_active_members(h: Harness, db: TemporaryDatabase) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    _, disabled = await _member(h, owner, acct, "admin")
    _, _ = await _member(h, owner, acct, "admin")
    pending_client = h.client()
    pending_email = await h.signup(pending_client, verify=False)
    async with db.admin.begin() as conn:
        await conn.execute(
            update(users).where(users.c.id == disabled.user_id).values(status="disabled")
        )
        pending_id: str = (
            await conn.execute(select(users.c.id).where(users.c.status == "pending"))
        ).scalar_one()
        await conn.execute(
            insert(memberships).values(
                merchant_id=acct.merchant_id,
                user_id=pending_id,
                role="admin",
                created_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )
    data = (await _get(h, acct.merchant_id, "admin", _notify(h))).json()["data"]
    emails = {m["email"] for m in data}
    assert disabled.email not in emails and pending_email not in emails
    assert len(data) == 1


async def test_cross_merchant_isolation(h: Harness) -> None:
    a_client, b_client = h.client(), h.client()
    a: Account = await h.enroll(a_client)
    b: Account = await h.enroll(b_client)
    got_a = (await _get(h, a.merchant_id, "owner,admin", _notify(h))).json()["data"]
    got_b = (await _get(h, b.merchant_id, "owner,admin", _notify(h))).json()["data"]
    assert [m["email"] for m in got_a] == [a.email]
    assert [m["email"] for m in got_b] == [b.email]
    unknown = (await _get(h, "mer_" + "0" * 26, "owner", _notify(h))).json()["data"]
    assert unknown == []
