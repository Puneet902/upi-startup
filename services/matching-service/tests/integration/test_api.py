"""Attention queue, matches and resolve flows (matching spec §2, §7)."""

from typing import Any

import pytest

from directupi_common.web import assert_routes_have_policy
from tests.helpers import IDS, Harness, mer, new_tr

pytestmark = pytest.mark.integration
BIG = 5_000_000
JUST_UNDER = 4_999_999


async def unmatched(
    h: Harness, m: str, amount: int = 45_000, **kw: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """An unmatched credit (no order in sight) and its case."""
    c = await h.credit(m, amount_paise=amount, reference_tr=new_tr(), **kw)
    h.clock.advance(minutes=11)
    await h.retries()
    rows = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=c["credit_id"])
    return c, {"id": rows[0].id}


async def resolve(h: Harness, m: str, case_id: str, body: dict[str, Any], **hk: Any) -> Any:
    return await h.client().post(
        f"/attention/{case_id}/resolve", json=body, headers=h.headers(m, **hk)
    )


async def test_every_route_has_a_policy(h: Harness) -> None:
    assert_routes_have_policy(h.app)


async def test_list_filters_and_paginates(h: Harness) -> None:
    m = mer()
    for _ in range(3):
        await unmatched(h, m)
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"], amount_paise=1000)  # amount_mismatch
    c = h.client()
    hdr = h.headers(m, role="finance")
    r = await c.get("/attention", params={"limit": 2}, headers=hdr)
    body = r.json()
    assert r.status_code == 200 and len(body["data"]) == 2 and body["has_more"]
    page2 = (
        await c.get(
            "/attention", params={"limit": 2, "starting_after": body["next_cursor"]}, headers=hdr
        )
    ).json()
    assert len(page2["data"]) == 2 and not page2["has_more"] and page2["next_cursor"] is None
    ids = [x["id"] for x in body["data"] + page2["data"]]
    assert len(set(ids)) == 4 and ids == sorted(ids, reverse=True)
    only = (await c.get("/attention", params={"reason": "amount_mismatch"}, headers=hdr)).json()
    assert [x["reason"] for x in only["data"]] == ["amount_mismatch"]
    first = only["data"][0]
    assert first["order_id"] == o["order_id"] and first["utr"] and first["payer_vpa_masked"]
    assert (await c.get("/attention", params={"status": "resolved"}, headers=hdr)).json()[
        "data"
    ] == []
    for bad in ({"limit": 0}, {"limit": 101}, {"reason": "nope"}, {"status": "x"}):
        assert (await c.get("/attention", params=bad, headers=hdr)).status_code == 400
    assert (
        await c.get("/attention", params={"starting_after": "cas_x"}, headers=hdr)
    ).status_code == 400


async def test_role_scope_tenant_and_mode_rules_on_reads(h: Harness) -> None:
    a, b = mer(), mer()
    _, case = await unmatched(h, a)
    c = h.client()
    assert (await c.get("/attention", headers=h.headers(a, role="viewer"))).status_code == 403
    assert (await c.get("/attention")).status_code == 401
    assert (await c.get("/attention", headers=h.headers(b))).json()["data"] == []
    assert (await c.get("/attention", headers=h.headers(a, livemode=True))).json()["data"] == []
    # API keys: scope required, open cases only, own tenant and mode
    key = h.headers(a, actor="key", scopes=["attention:read"])
    assert [x["id"] for x in (await c.get("/attention-cases", headers=key)).json()["data"]] == [
        case["id"]
    ]
    assert (await c.get("/attention-cases", headers=h.headers(a, actor="key"))).status_code == 403
    other = h.headers(b, actor="key", scopes=["attention:read"])
    assert (await c.get("/attention-cases", headers=other)).json()["data"] == []
    # a dashboard user token (merchant-less tokens are refused)


async def test_get_match(h: Harness) -> None:
    a, b = mer(), mer()
    o = await h.order(a)
    await h.credit(a, reference_tr=o["tr"])
    [mat] = await h.emitted("match.confirmed")
    c = h.client()
    r = await c.get(f"/matches/{mat['match_id']}", headers=h.headers(a, role="viewer"))
    assert r.status_code == 200
    got = r.json()
    assert got["order_id"] == o["order_id"] and got["amount_paise"] == 45_000
    assert (
        got["method"] == "reference" and got["decided_by"] == "auto" and got["reversed_at"] is None
    )
    assert (await c.get(f"/matches/{mat['match_id']}", headers=h.headers(b))).status_code == 404
    live = h.headers(a, livemode=True)
    assert (await c.get(f"/matches/{mat['match_id']}", headers=live)).status_code == 404
    assert (await c.get("/matches/not-an-id", headers=h.headers(a))).status_code == 404
    assert (await c.get(f"/matches/{IDS.new('mat')}", headers=h.headers(a))).status_code == 404


async def test_resolve_permissions(h: Harness) -> None:
    a, b = mer(), mer()
    _, case = await unmatched(h, a)
    body = {"decision": "mark_unrelated", "note": "not ours"}
    assert (await resolve(h, a, case["id"], body, role="viewer")).status_code == 403
    assert (await resolve(h, a, case["id"], body, role="developer")).status_code == 403
    r = await resolve(h, a, case["id"], body, mfa=False)
    assert r.status_code == 403 and r.json()["error"]["code"] == "step_up_required"
    assert (await resolve(h, b, case["id"], body)).status_code == 404  # other tenant
    assert (await resolve(h, a, case["id"], body, livemode=True)).status_code == 404  # other mode
    assert (await resolve(h, a, "cas_nope", body)).status_code == 404
    assert (await resolve(h, a, IDS.new("cas"), body)).status_code == 404
    for bad in (
        {"decision": "mark_unrelated"},
        {"decision": "mark_unrelated", "note": ""},
        {"decision": "mark_unrelated", "note": "x" * 501},
        {"decision": "approve", "note": "x"},
        {"decision": "mark_unrelated", "note": "x", "extra": 1},
        {"decision": "confirm_to_order", "note": "x", "order_id": "ord_bad"},
    ):
        assert (await resolve(h, a, case["id"], bad)).status_code == 400
    [row] = await h.rows("SELECT status FROM attention_cases")
    assert row.status == "open"


async def test_confirm_unmatched_credit_to_an_order(h: Harness) -> None:
    m = mer()
    c, case = await unmatched(h, m)
    o = await h.order(
        m, status="needs_attention", kind="order.needs_attention", reason="unmatched_credit"
    )
    user = IDS.new("usr")
    r = await resolve(
        h,
        m,
        case["id"],
        {"decision": "confirm_to_order", "order_id": o["order_id"], "note": "ok"},
        user_id=user,
        role="finance",
    )
    assert r.status_code == 200 and r.json()["status"] == "resolved"
    [mat] = await h.rows("SELECT * FROM matches")
    assert (mat.method, mat.decided_by, mat.order_id) == ("manual", user, o["order_id"])
    [ev] = await h.emitted("match.review_resolved")
    assert ev["outcome"] == "paid" and ev["match_id"] == mat.id and ev["utr"] == c["utr"]
    assert ev["resolved_by"] == user and ev["checker_user_id"] is None
    assert ev["payer_vpa_masked"] == c["payer_vpa_masked"]
    again = await resolve(h, m, case["id"], {"decision": "reject", "note": "x"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "case_not_open"


async def test_confirm_needs_an_order_that_exists_in_this_tenant_and_mode(h: Harness) -> None:
    a, b = mer(), mer()
    _, case = await unmatched(h, a)
    other = await h.order(b)
    live = await h.order(a, livemode=True)
    for oid in (other["order_id"], live["order_id"], IDS.new("ord")):
        r = await resolve(
            h, a, case["id"], {"decision": "confirm_to_order", "order_id": oid, "note": "x"}
        )
        assert r.status_code == 404
    r = await resolve(h, a, case["id"], {"decision": "confirm_to_order", "note": "x"})
    assert r.status_code == 400
    r = await resolve(
        h,
        a,
        case["id"],
        {"decision": "reject", "note": "x", "order_outcome": "expired"}
        | {"decision": "mark_unrelated"},
    )
    assert r.status_code == 400  # order_outcome belongs to reject only
    assert await h.rows("SELECT 1 FROM matches") == []


async def test_a_utr_or_order_already_matched_cannot_be_confirmed_again(h: Harness) -> None:
    m = mer()
    o1, o2 = await h.order(m), await h.order(m)
    utr = "123123123123"
    await h.credit(m, utr=utr, reference_tr=o1["tr"])  # auto-confirmed to o1
    dup = await h.credit(m, utr=utr, reference_tr=o2["tr"])  # duplicate case
    [case] = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=dup["credit_id"])
    r = await resolve(h, m, case.id, {"decision": "confirm_to_order", "note": "x"})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "This payment is already matched to another order."
    # the order side: a different credit, an order that is already matched
    c3, case3 = await unmatched(h, m)
    r = await resolve(
        h, m, case3["id"], {"decision": "confirm_to_order", "order_id": o1["order_id"], "note": "x"}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "case_not_open"
    assert len(await h.rows("SELECT 1 FROM matches")) == 1
    assert c3["credit_id"]


async def test_maker_checker_boundary(h: Harness) -> None:
    m = mer()
    maker, checker = IDS.new("usr"), IDS.new("usr")
    for amount, two_step in ((JUST_UNDER, False), (BIG, True)):
        c, case = await unmatched(h, m, amount=amount)
        o = await h.order(m, status="needs_attention", kind="order.needs_attention", reason="x")
        body = {"decision": "confirm_to_order", "order_id": o["order_id"], "note": "checked"}
        r = await resolve(h, m, case["id"], body, user_id=maker)
        assert r.status_code == 200
        if not two_step:
            assert r.json()["status"] == "resolved"
            [ev] = await h.emitted("match.review_resolved")
            assert ev["checker_user_id"] is None
            continue
        assert r.json()["status"] == "pending_checker" and r.json()["maker_user_id"] == maker
        assert len(await h.emitted("match.review_resolved")) == 1  # nothing new
        assert len(await h.rows("SELECT 1 FROM matches")) == 1  # only the first case's
        same = await resolve(h, m, case["id"], body, user_id=maker)
        assert same.status_code == 409 and same.json()["error"]["code"] == "maker_checker_same_user"
        wrong = await resolve(h, m, case["id"], {**body, "decision": "reject"}, user_id=checker)
        assert wrong.status_code == 400
        wrong_order = await resolve(
            h, m, case["id"], {**body, "order_id": IDS.new("ord")}, user_id=checker
        )
        assert wrong_order.status_code == 400
        done = await resolve(h, m, case["id"], body, user_id=checker, role="admin")
        assert done.status_code == 200 and done.json()["status"] == "resolved"
        assert done.json()["checker_user_id"] == checker
        evs = await h.emitted("match.review_resolved")
        paid = next(e for e in evs if e["case_id"] == case["id"])
        assert (paid["resolved_by"], paid["checker_user_id"], paid["outcome"]) == (
            maker,
            checker,
            "paid",
        )
        [mat] = await h.rows("SELECT decided_by, utr FROM matches WHERE utr = :u", u=c["utr"])
        assert mat.decided_by == maker and mat.utr == c["utr"]
        again = await resolve(h, m, case["id"], body, user_id=checker)
        assert again.status_code == 409


async def test_pending_checker_conflicts_are_rechecked_at_completion(h: Harness) -> None:
    m = mer()
    c, case = await unmatched(h, m, amount=BIG)
    o = await h.order(m)
    body = {"decision": "confirm_to_order", "order_id": o["order_id"], "note": "x"}
    assert (await resolve(h, m, case["id"], body)).json()["status"] == "pending_checker"
    # meanwhile the order is paid by another credit
    await h.credit(m, reference_tr=o["tr"])
    r = await resolve(h, m, case["id"], body, user_id=IDS.new("usr"))
    assert r.status_code == 409
    assert c["credit_id"]


async def test_reject_and_mark_unrelated_outcomes(h: Harness) -> None:
    m = mer()
    # case without an order: outcome none
    _, case = await unmatched(h, m)
    r = await resolve(h, m, case["id"], {"decision": "reject", "note": "bogus"})
    assert r.status_code == 200
    [ev] = await h.emitted("match.review_resolved")
    assert ev["outcome"] == "none" and ev["order_id"] is None and ev["match_id"] is None
    # case with an order in needs_attention: outcome expired by default, cancelled on request
    for outcome, expected in ((None, "expired"), ("cancelled", "cancelled")):
        o = await h.order(m)
        c = await h.credit(m, reference_tr=o["tr"], amount_paise=100)
        [cs] = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=c["credit_id"])
        await h.order(
            m,
            kind="order.needs_attention",
            **{**o, "status": "needs_attention", "reason": "amount_mismatch"},
        )
        body: dict[str, Any] = {"decision": "reject", "note": "no"}
        if outcome:
            body["order_outcome"] = outcome
        assert (await resolve(h, m, cs.id, body)).status_code == 200
        evs = [e for e in await h.emitted("match.review_resolved") if e["case_id"] == cs.id]
        assert evs[0]["outcome"] == expected and evs[0]["order_id"] == o["order_id"]
    # an order not in needs_attention (still awaiting) is left alone
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"], amount_paise=100)
    [cs] = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=c["credit_id"])
    r = await resolve(h, m, cs.id, {"decision": "mark_unrelated", "note": "n"})
    assert r.status_code == 200
    evs = [e for e in await h.emitted("match.review_resolved") if e["case_id"] == cs.id]
    assert evs[0]["outcome"] == "none"
    assert await h.rows("SELECT 1 FROM matches") == []


async def test_body_order_must_not_contradict_the_case_order(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"], amount_paise=100)
    [cs] = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=c["credit_id"])
    other = await h.order(m)
    r = await resolve(
        h, m, cs.id, {"decision": "confirm_to_order", "order_id": other["order_id"], "note": "x"}
    )
    assert r.status_code == 400
    # accepting the underpayment for the case's own order is allowed (merchant decides)
    r = await resolve(h, m, cs.id, {"decision": "confirm_to_order", "note": "short pay ok"})
    assert r.status_code == 200
    [mat] = await h.rows("SELECT order_id, method FROM matches")
    assert mat.order_id == o["order_id"]


async def test_cancelled_but_paid_case_reconfirms_the_same_match(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"])
    snap = {**o, "status": "needs_attention", "reason": "cancelled_but_paid"}
    await h.order(m, kind="order.needs_attention", **snap)
    [cs] = await h.rows("SELECT id FROM attention_cases WHERE reason = 'cancelled_but_paid'")
    r = await resolve(h, m, cs.id, {"decision": "confirm_to_order", "note": "yes paid"})
    assert r.status_code == 200
    [mat] = await h.rows("SELECT id FROM matches")
    ev = (await h.emitted("match.review_resolved"))[0]
    assert ev["match_id"] == mat.id and ev["outcome"] == "paid"
    assert c["credit_id"]


async def test_confirm_a_case_with_no_credit_is_refused(h: Harness) -> None:
    m = mer()
    from sqlalchemy import insert

    from app.repo.tables import attention_cases
    from directupi_common.db import TenantContext, tenant_session

    async with tenant_session(h.svc.sessions, TenantContext(m, False)) as db:
        await db.execute(
            insert(attention_cases).values(
                id=IDS.new("cas"),
                merchant_id=m,
                livemode=False,
                reason="unmatched_credit",
                status="open",
                created_at=h.clock.now(),
            )
        )
    [cs] = await h.rows("SELECT id FROM attention_cases")
    r = await resolve(
        h, m, cs.id, {"decision": "confirm_to_order", "order_id": IDS.new("ord"), "note": "x"}
    )
    assert r.status_code == 400
    r = await resolve(h, m, cs.id, {"decision": "reject", "note": "x"})
    assert r.status_code == 200
    [ev] = await h.emitted("match.review_resolved")
    assert ev["utr"] is None and ev["outcome"] == "none"
