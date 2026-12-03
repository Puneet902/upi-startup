"""Every trigger, deferral, waiting, duplicates, projections, concurrency (brief M2.4)."""

import asyncio
import random
from datetime import timedelta
from typing import Any

import pytest

from app.domain import rules
from app.domain.rules import Decision
from app.events import handlers
from tests.helpers import (
    IDS,
    Harness,
    credit_payload,
    event,
    mer,
    new_tr,
    new_utr,
    order_payload,
)

pytestmark = pytest.mark.integration


async def matches(h: Harness) -> list[Any]:
    return await h.rows("SELECT * FROM matches")


async def cases(h: Harness, reason: str | None = None) -> list[Any]:
    if reason:
        return await h.rows("SELECT * FROM attention_cases WHERE reason = :r", r=reason)
    return await h.rows("SELECT * FROM attention_cases")


async def test_reference_credit_confirms_the_order_once(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"])
    [row] = await matches(h)
    assert (row.order_id, row.credit_id, row.method, row.decided_by) == (
        o["order_id"],
        c["credit_id"],
        "reference",
        "auto",
    )
    [ev] = await h.emitted("match.confirmed")
    assert ev["match_id"] == row.id and ev["amount_paise"] == 45_000
    assert "pa****" in ev["payer_vpa_masked"]
    # the same credit again (new event id) never matches twice
    assert await h.deliver(event("credit.observed", c, m, at=h.clock.now()))
    assert len(await matches(h)) == 1 and await cases(h) == []


async def test_unique_amount_credit_confirms(h: Harness) -> None:
    m = mer()
    o = await h.order(m, payable_amount_paise=45_123, amount_paise=45_000)
    await h.credit(m, amount_paise=45_123)
    [row] = await matches(h)
    assert (row.order_id, row.method) == (o["order_id"], "unique_amount")


async def test_two_open_orders_same_amount_is_ambiguous(h: Harness) -> None:
    m = mer()
    await h.order(m)
    await h.order(m)
    await h.credit(m)
    assert await matches(h) == []
    [case] = await cases(h, "ambiguous")
    assert case.status == "open" and case.amount_paise == 45_000
    [ev] = await h.emitted("match.review_required")
    assert ev["case_id"] == case.id and ev["reason"] == "ambiguous"


async def test_amount_mismatch_and_late_open_cases_not_matches(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"], amount_paise=40_000)
    assert len(await cases(h, "amount_mismatch")) == 1
    o2 = await h.order(m, expires_at="2026-12-03T09:00:00Z")
    await h.credit(m, reference_tr=o2["tr"])
    assert len(await cases(h, "late_payment")) == 1
    assert await matches(h) == []


async def test_credit_before_order_waits_then_confirms_on_order_event(h: Harness) -> None:
    m = mer()
    tr = new_tr()
    c = await h.credit(m, reference_tr=tr)
    assert await matches(h) == [] and await cases(h) == []
    assert len(await h.rows("SELECT 1 FROM scheduled_jobs WHERE kind = 'retry_credit'")) == 1
    o = await h.order(m, kind="order.created", tr=tr, status="created")
    [row] = await matches(h)
    assert (row.order_id, row.credit_id) == (o["order_id"], c["credit_id"])
    assert await h.rows("SELECT 1 FROM scheduled_jobs") == []


async def test_waiting_credit_becomes_unmatched_case_after_ten_minutes(h: Harness) -> None:
    m = mer()
    await h.credit(m, reference_tr=new_tr())
    h.clock.advance(minutes=9, seconds=59)
    assert await h.retries() == 0
    h.clock.advance(seconds=2)
    assert await h.retries() == 1
    [case] = await cases(h, "unmatched_credit")
    assert case.order_id is None and await matches(h) == []
    assert await h.rows("SELECT 1 FROM scheduled_jobs") == []


async def test_waiting_unique_amount_credit_matches_when_order_arrives(h: Harness) -> None:
    m = mer()
    # not yet confirmed by lookup: deferred, no case; the order arrives before the lookup does
    c = credit_payload(lookup_confirmed=False, amount_paise=45_077)
    await h.deliver(event("credit.observed", c, m, at=h.clock.now()))
    await h.order(m, kind="order.created", payable_amount_paise=45_077)
    assert await matches(h) == []  # still deferred
    await h.deliver(event("credit.observed", {**c, "lookup_confirmed": True}, m, at=h.clock.now()))
    assert len(await matches(h)) == 1


async def test_deferral_then_confirm_on_lookup(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"], lookup_confirmed=False)
    assert await matches(h) == [] and await cases(h) == []
    [job] = await h.rows("SELECT due_at FROM scheduled_jobs")
    assert job.due_at == h.clock.now().replace(minute=10)  # first_seen + 10 min
    await h.deliver(event("credit.observed", {**c, "lookup_confirmed": True}, m, at=h.clock.now()))
    assert len(await matches(h)) == 1 and await cases(h) == []
    assert await h.rows("SELECT 1 FROM scheduled_jobs") == []


async def test_deferral_timeout_needs_approval(h: Harness) -> None:
    m = mer()
    o = await h.order(m, expires_at="2026-12-03T11:00:00Z")
    await h.credit(m, reference_tr=o["tr"], lookup_confirmed=False)
    h.clock.advance(minutes=10, seconds=1)
    assert await h.retries() == 1
    [case] = await cases(h, "needs_approval")
    assert case.order_id == o["order_id"] and await matches(h) == []


async def test_device_credit_within_and_over_cap(h: Harness) -> None:
    m = mer()
    o = await h.order(m, payable_amount_paise=200_000, amount_paise=200_000)
    await h.credit(m, trust_tier="device_observed", reference_tr=o["tr"], amount_paise=200_001)
    assert len(await cases(h, "amount_mismatch")) == 1
    o2 = await h.order(m, payable_amount_paise=200_001, amount_paise=200_001)
    await h.credit(m, trust_tier="device_observed", reference_tr=o2["tr"], amount_paise=200_001)
    assert len(await cases(h, "needs_approval")) == 1
    o3 = await h.order(m, payable_amount_paise=200_000, amount_paise=200_000)
    await h.credit(m, trust_tier="device_observed", reference_tr=o3["tr"], amount_paise=200_000)
    assert [r.order_id for r in await matches(h)] == [o3["order_id"]]


async def test_duplicate_utr_never_confirms_a_second_order(h: Harness) -> None:
    m = mer()
    o1, o2 = await h.order(m), await h.order(m)
    utr = new_utr()
    await h.credit(m, utr=utr, reference_tr=o1["tr"])
    await h.credit(m, utr=utr, reference_tr=o2["tr"])
    assert len(await matches(h)) == 1
    [case] = await cases(h, "duplicate_credit")
    assert case.order_id == o2["order_id"]


async def test_second_payment_for_a_paid_order_is_a_duplicate_case(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"])
    await h.credit(m, reference_tr=o["tr"])
    assert len(await matches(h)) == 1 and len(await cases(h, "duplicate_credit")) == 1


async def test_cap_from_settings_is_applied_and_older_versions_ignored(h: Harness) -> None:
    m = mer()
    base = {"auto_confirm_cap_paise": 40_000, "device_cap_paise": 0, "version": 2}
    await h.deliver(event("merchant.settings.updated", base, m, producer="merchant-service"))
    await h.deliver(
        event(
            "merchant.settings.updated",
            {**base, "auto_confirm_cap_paise": 10_000_000, "version": 1},
            m,
            producer="merchant-service",
        )
    )
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"])
    assert await matches(h) == [] and len(await cases(h, "needs_approval")) == 1


async def test_flags_only_move_forward_and_conflicting_values_flag_a_conflict(h: Harness) -> None:
    m = mer()
    c = credit_payload(lookup_confirmed=True)
    await h.deliver(event("credit.observed", c, m, at=h.clock.now()))
    await h.deliver(event("credit.observed", {**c, "lookup_confirmed": False}, m, at=h.clock.now()))
    [row] = await h.rows("SELECT lookup_confirmed, conflict FROM credits_view")
    assert row.lookup_confirmed and not row.conflict
    await h.deliver(event("credit.observed", {**c, "amount_paise": 1}, m, at=h.clock.now()))
    [row] = await h.rows("SELECT amount_paise, conflict FROM credits_view")
    assert row.amount_paise == 45_000 and row.conflict


async def test_conflict_before_a_match_is_a_conflict_case_never_a_match(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"], conflict=True)
    assert await matches(h) == [] and len(await cases(h, "conflict")) == 1


async def test_payee_mismatch_after_match_opens_a_review_but_keeps_the_match(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"])
    await h.deliver(event("credit.observed", {**c, "payee_mismatch": True}, m, at=h.clock.now()))
    await h.deliver(event("credit.observed", {**c, "conflict": True}, m, at=h.clock.now()))
    await h.deliver(event("credit.observed", {**c, "conflict": True}, m, at=h.clock.now()))
    assert len(await matches(h)) == 1
    assert len(await cases(h, "security_review")) == 1 and len(await cases(h, "conflict")) == 1
    assert all(r.order_id == o["order_id"] for r in await cases(h))


async def test_order_refusing_our_confirmation_opens_cancelled_but_paid(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"])
    snap = {**o, "status": "needs_attention", "previous_status": "cancelled"}
    for reason in ("cancelled_but_paid", "cancelled_but_paid", "late_payment"):
        await h.deliver(
            event(
                "order.needs_attention",
                {**snap, "reason": reason},
                m,
                producer="order-service",
                at=h.clock.now(),
            )
        )
    [cb] = await cases(h, "cancelled_but_paid")
    assert (cb.order_id, cb.credit_id) == (o["order_id"], c["credit_id"])
    assert len(await cases(h, "late_payment")) == 1 and len(await matches(h)) == 1


async def test_order_needs_attention_without_a_match_or_other_reason_opens_nothing(
    h: Harness,
) -> None:
    m = mer()
    o = order_payload(status="needs_attention")
    for reason in ("cancelled_but_paid", "needs_approval"):
        await h.deliver(
            event(
                "order.needs_attention",
                {**o, "reason": reason},
                m,
                producer="order-service",
                at=h.clock.now(),
            )
        )
    assert await cases(h) == []
    [view] = await h.rows("SELECT status FROM orders_view")
    assert view.status == "needs_attention"


async def test_older_order_snapshot_never_overwrites_a_newer_one(h: Harness) -> None:
    m = mer()
    o = order_payload()
    new = {**o, "status": "cancelled"}
    await h.deliver(event("order.cancelled", new, m, at=h.clock.now(), producer="order-service"))
    old_at = h.clock.now() - timedelta(hours=1)
    await h.deliver(event("order.created", o, m, at=old_at, producer="order-service"))
    [view] = await h.rows("SELECT status FROM orders_view")
    assert view.status == "cancelled"
    # a cancelled order that already got a credit: cancelled_but_paid case, never a match
    await h.credit(m, reference_tr=o["tr"])
    assert await matches(h) == [] and len(await cases(h, "cancelled_but_paid")) == 1


async def test_utr_claim_never_confirms_and_records_outcome(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    utr = new_utr()
    claim = {"order_id": o["order_id"], "claim_id": IDS.new("clm"), "utr": utr}
    await h.deliver(event("order.utr_claimed", claim, m, producer="order-service"))
    assert await matches(h) == []
    [row] = await h.rows("SELECT outcome FROM utr_claims")
    assert row.outcome == "no_credit_yet"
    # the credit arrives later, still waiting for its lookup: the claim changes nothing
    c = await h.credit(m, utr=utr, reference_tr=o["tr"], lookup_confirmed=False)
    [row] = await h.rows("SELECT outcome FROM utr_claims")
    assert row.outcome == "found_credit" and await matches(h) == []
    # a repeated claim is idempotent and re-running the waiting credit does not confirm it
    await h.deliver(event("order.utr_claimed", claim, m, producer="order-service"))
    assert await matches(h) == [] and len(await h.rows("SELECT 1 FROM utr_claims")) == 1
    # a claim for a UTR whose credit already exists is recorded found_credit
    claim2 = {"order_id": o["order_id"], "claim_id": IDS.new("clm"), "utr": utr}
    await h.deliver(event("order.utr_claimed", claim2, m, producer="order-service"))
    rows = await h.rows("SELECT outcome FROM utr_claims")
    assert {r.outcome for r in rows} == {"found_credit"}
    # only the lookup confirms
    await h.deliver(event("credit.observed", {**c, "lookup_confirmed": True}, m, at=h.clock.now()))
    assert len(await matches(h)) == 1


async def test_a_claim_with_a_wrong_utr_for_another_credit_confirms_nothing(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    await h.credit(m, utr="999999999999", reference_tr=new_tr(), lookup_confirmed=False)
    claim = {"order_id": o["order_id"], "claim_id": IDS.new("clm"), "utr": "999999999999"}
    await h.deliver(event("order.utr_claimed", claim, m, producer="order-service"))
    assert await matches(h) == []


async def test_tenant_and_mode_are_separate_worlds(h: Harness) -> None:
    a, b = mer(), mer()
    o = await h.order(a)
    # same reference from another merchant, and from live mode: nothing matches
    await h.credit(b, reference_tr=o["tr"])
    await h.credit(a, livemode=True, reference_tr=o["tr"])
    assert await matches(h) == []
    await h.credit(a, reference_tr=o["tr"])
    [row] = await matches(h)
    assert row.merchant_id == a and not row.livemode


async def test_invalid_payload_fails_closed(h: Harness) -> None:
    m = mer()
    bad = credit_payload(amount_paise=0)
    with pytest.raises(ValueError):
        await h.deliver(event("credit.observed", bad, m))
    with pytest.raises(ValueError):
        await h.deliver(event("credit.observed", {**credit_payload(), "payee_mismatch": "no"}, m))
    assert await h.rows("SELECT 1 FROM credits_view") == []


async def test_merchantless_events_are_ignored(h: Harness) -> None:
    from directupi_common.clock import FakeClock
    from directupi_common.events import new_event
    from tests.helpers import T0

    ev = new_event(
        "credit.observed",
        credit_payload(),
        producer="verification-service",
        livemode=False,
        merchant_id=None,
        ids=IDS,
        clock=FakeClock(T0),
    )
    assert await h.deliver(ev)
    assert await h.rows("SELECT 1 FROM credits_view") == []


async def test_unique_violation_never_becomes_a_second_confirmation(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defence in depth: even if decide were wrong, the constraints refuse a second match."""
    m = mer()
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"])
    monkeypatch.setattr(
        rules,
        "decide",
        lambda *a, **k: Decision("confirm", None, o["order_id"], "reference"),
    )
    await h.credit(m, reference_tr=o["tr"])
    assert len(await matches(h)) == 1 and len(await cases(h, "duplicate_credit")) == 1


async def test_missing_credit_and_scheduled_retry_for_decided_credit_are_noops(h: Harness) -> None:
    m = mer()
    o = await h.order(m)
    c = await h.credit(m, reference_tr=o["tr"], lookup_confirmed=False)
    await h.deliver(event("credit.observed", {**c, "lookup_confirmed": True}, m, at=h.clock.now()))
    from app.services import Services  # noqa: F401

    # a job for a credit that does not exist or is already decided does nothing
    from directupi_common.db import TenantContext, tenant_session
    from directupi_common.scheduler import schedule

    async with tenant_session(h.svc.sessions, TenantContext(m, False)) as db:
        await schedule(db, "retry_credit", TenantContext(m, False), IDS.new("crd"), h.clock.now())
        await schedule(db, "retry_credit", TenantContext(m, False), c["credit_id"], h.clock.now())
    assert await h.retries() == 2
    assert len(await matches(h)) == 1 and await cases(h) == []


async def test_waiting_forever_is_impossible_even_with_a_future_observed_at(h: Harness) -> None:
    m = mer()
    await h.credit(m, reference_tr=new_tr(), observed_at="2030-01-01T00:00:00Z")
    h.clock.advance(minutes=10, seconds=1)
    assert await h.retries() == 1
    assert len(await cases(h, "unmatched_credit")) == 1


async def test_hundred_concurrent_deliveries_never_double_confirm(h: Harness) -> None:
    m = mer()
    rng = random.Random(7)  # noqa: S311 - test data, not security
    orders = [await h.order(m) for _ in range(20)]
    utrs = [new_utr() for _ in range(30)]
    events = []
    for _ in range(100):
        o = rng.choice(orders)
        # a mix: pay the order, or reuse a small pool of UTRs across different orders
        events.append(
            event(
                "credit.observed",
                credit_payload(reference_tr=o["tr"], utr=rng.choice(utrs)),
                m,
                at=h.clock.now(),
            )
        )
    results = await asyncio.gather(*(h.deliver(e) for e in events))
    assert all(results)
    rows = await matches(h)
    assert len({r.order_id for r in rows}) == len(rows)
    assert len({r.utr for r in rows}) == len(rows)
    assert len(rows) >= 1
    assert len(await h.emitted("match.confirmed")) == len(rows)
    # every credit ended as a match or in exactly one case
    decided = {r.credit_id for r in rows} | {c.credit_id for c in await cases(h)}
    assert len(decided) == 100


async def test_handlers_cover_every_consumed_event_type() -> None:
    assert set(handlers.HANDLERS) >= {
        "credit.observed",
        "order.created",
        "order.awaiting",
        "order.needs_attention",
        "merchant.settings.updated",
        "order.utr_claimed",
    }
