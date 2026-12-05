# ruff: noqa: S608 - test SQL is built from constants and generated ids only
"""Read-only API: roles, tenant and mode isolation, pagination, filters."""

import pytest

from app.domain.chain import ledger_chain
from app.jobs import anchor_chains
from tests.helpers import IDS, Harness, make_event, order_event
from tests.integration.test_verify import tamper

pytestmark = pytest.mark.integration


async def seed(h: Harness, mid: str, n: int = 3, *, livemode: bool = False) -> list[str]:
    ids = []
    for i in range(n):
        e = order_event(mid, livemode=livemode, amount=100 + i)
        await h.deliver(e)
        ids.append(str(e.payload["order_id"]))
    return ids


@pytest.mark.parametrize("path", ["/verify", "/ledger-entries"])
async def test_only_owner_and_finance_users_may_read(h: Harness, path: str) -> None:
    mid = IDS.new("mer")
    c = h.client()
    for role in ("owner", "finance"):
        assert (await c.get(path, headers=h.headers(mid, role=role))).status_code == 200  # type: ignore[arg-type]
    for role in ("admin", "developer", "viewer"):
        r = await c.get(path, headers=h.headers(mid, role=role))  # type: ignore[arg-type]
        assert r.status_code == 403 and r.json()["error"]["code"] == "insufficient_scope"
    api_key = await c.get(path, headers=h.headers(mid, actor_type="api_key"))
    assert api_key.status_code == 403
    assert (await c.get(path)).status_code == 401


async def test_writes_do_not_exist(h: Harness) -> None:
    mid = IDS.new("mer")
    c = h.client()
    for method in ("post", "put", "patch", "delete"):
        r = await getattr(c, method)("/ledger-entries", headers=h.headers(mid))
        assert r.status_code == 404  # no such route: the API cannot change the ledger


async def test_entries_list_is_own_merchant_and_mode_only(h: Harness) -> None:
    a, b = IDS.new("mer"), IDS.new("mer")
    a_orders = await seed(h, a, 3)
    await seed(h, a, 2, livemode=True)
    await seed(h, b, 4)
    c = h.client()
    body = (await c.get("/ledger-entries", headers=h.headers(a))).json()
    assert [e["ref_id"] for e in body["data"]] == a_orders
    assert all(e["livemode"] is False for e in body["data"]) and body["has_more"] is False
    live = (await c.get("/ledger-entries", headers=h.headers(a, livemode=True))).json()
    assert len(live["data"]) == 2 and all(e["livemode"] for e in live["data"])
    other = (await c.get("/ledger-entries", headers=h.headers(b))).json()
    assert len(other["data"]) == 4
    nobody = (await c.get("/ledger-entries", headers=h.headers(IDS.new("mer")))).json()
    assert nobody["data"] == []
    # Another merchant's ref id is simply not there for me.
    foreign = (
        await c.get("/ledger-entries", params={"ref_id": a_orders[0]}, headers=h.headers(b))
    ).json()
    assert foreign["data"] == []


async def test_entry_shape_has_hashes_and_minimised_payload(h: Harness) -> None:
    mid = IDS.new("mer")
    await seed(h, mid, 2)
    data = (await h.client().get("/ledger-entries", headers=h.headers(mid))).json()["data"]
    first, second = data
    assert first["object"] == "ledger_entry" and first["entry_type"] == "order.paid"
    assert first["prev_hash"] == "00" * 32 and second["prev_hash"] == first["entry_hash"]
    assert len(first["payload_hash"]) == 64 and len(first["entry_hash"]) == 64
    assert (
        first["recorded_at"] == "2026-12-03T10:00:00Z" and first["payload"]["amount_paise"] == 100
    )
    assert "vpa_encrypted" not in first["payload"]


async def test_pagination_and_filters(h: Harness) -> None:
    mid = IDS.new("mer")
    await seed(h, mid, 5)
    await h.deliver(make_event("order.expired", {**order_event(mid).payload}, mid))
    c, hdr = h.client(), h.headers(mid)
    page1 = (await c.get("/ledger-entries", params={"limit": 4}, headers=hdr)).json()
    assert len(page1["data"]) == 4 and page1["has_more"] is True
    assert page1["next_cursor"] == str(page1["data"][-1]["seq"])
    page2 = (
        await c.get(
            "/ledger-entries",
            params={"limit": 4, "starting_after": page1["next_cursor"]},
            headers=hdr,
        )
    ).json()
    assert len(page2["data"]) == 2 and page2["has_more"] is False and page2["next_cursor"] is None
    assert page2["data"][0]["seq"] > page1["data"][-1]["seq"]
    expired = (
        await c.get("/ledger-entries", params={"entry_type": "order.expired"}, headers=hdr)
    ).json()
    assert [e["entry_type"] for e in expired["data"]] == ["order.expired"]
    by_ref = (
        await c.get("/ledger-entries", params={"ref_id": page1["data"][2]["ref_id"]}, headers=hdr)
    ).json()
    assert [e["seq"] for e in by_ref["data"]] == [page1["data"][2]["seq"]]


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"limit": "x"}, {"starting_after": -1}]
)
async def test_bad_parameters_are_rejected(h: Harness, params: dict[str, object]) -> None:
    r = await h.client().get("/ledger-entries", params=params, headers=h.headers(IDS.new("mer")))  # type: ignore[arg-type]
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"


async def test_verify_reports_ok_then_the_tampered_entry(h: Harness) -> None:
    mid = IDS.new("mer")
    other = IDS.new("mer")
    await seed(h, mid, 3)
    await seed(h, other, 2)
    c, hdr = h.client(), h.headers(mid)
    empty = (await c.get("/verify", headers=h.headers(IDS.new("mer")))).json()
    assert empty["ok"] is True and empty["entries"] == 0 and empty["last_seq"] is None
    ok = (await c.get("/verify", headers=hdr)).json()
    assert ok["object"] == "ledger_verification" and ok["ok"] is True and ok["entries"] == 3
    assert ok["first_bad_seq"] is None and ok["last_anchor_at"] is None
    await anchor_chains(h.svc)
    anchored = (await c.get("/verify", headers=hdr)).json()
    assert anchored["last_anchor_at"] == "2026-12-03T10:00:00Z" and anchored["ok"] is True
    seqs = [
        r.seq
        for r in await h.rows(
            "SELECT seq FROM ledger_entries WHERE merchant_id = :m ORDER BY seq", m=mid
        )
    ]
    await tamper(
        h, "ledger_entries", f"UPDATE ledger_entries SET ref_id = 'x' WHERE seq = {seqs[1]}"
    )
    bad = (await c.get("/verify", headers=hdr)).json()
    assert bad["ok"] is False and bad["first_bad_seq"] == seqs[1] and bad["entries"] == 1
    # The other merchant's chain is unaffected and its own verify says so.
    assert (await c.get("/verify", headers=h.headers(other))).json()["ok"] is True
    # Test-mode token never sees the live chain (empty, fine) and vice versa.
    live = (await c.get("/verify", headers=h.headers(mid, livemode=True))).json()
    assert live["entries"] == 0 and live["ok"] is True
    assert ledger_chain(mid, False) != ledger_chain(mid, True)
