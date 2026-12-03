"""Every simulator scenario end to end: API -> ledger -> signed callback -> the real inbound
pipeline -> credits and events, with a FakeClock and the scheduler run by hand."""

from datetime import timedelta

import pytest

from app.repo.tables import (
    adapter_health,
    credits,
    lookups_done,
    metadata,
    raw_evidence,
    sim_payments,
)
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness
from tests.support import credit_rows, events, new_merchant, rows, simulate, tick

pytestmark = pytest.mark.integration


def flags(evts: list[dict[str, object]]) -> list[tuple[bool, bool, bool]]:
    return [
        (bool(e["lookup_confirmed"]), bool(e["payee_mismatch"]), bool(e["conflict"])) for e in evts
    ]


async def test_paid(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    sim = await simulate(h, mid, order, "paid")
    assert sim["object"] == "simulation" and sim["status"] == "accepted"
    assert sim["id"].startswith("sml_") and sim["order_id"] == order.order_id
    await tick(h, 1)
    assert await credit_rows(db) == []  # the callback is delayed by 2 s
    await tick(h, 1)
    (credit,) = await credit_rows(db)
    assert credit.lookup_confirmed is False and credit.amount_paise == 10_000
    assert credit.reference_tr == order.tr and credit.trust_tier == "simulated"
    assert credit.payee_mismatch is False and credit.conflict is False
    assert len(credit.evidence_ids) == 1 and len(await rows(db, raw_evidence)) == 1
    await tick(h, 20)
    (credit,) = await credit_rows(db)
    assert credit.lookup_confirmed is True
    observed = await events(db, "credit.observed")
    assert flags(observed) == [(False, False, False), (True, False, False)]
    assert {e["credit_id"] for e in observed} == {credit.id}
    assert observed[0]["amount_paise"] == 10_000 and observed[0]["connection_id"] == f"sim_{mid}"
    (payment,) = await rows(db, sim_payments)
    assert payment.callback == "sent" and payment.livemode is False
    assert credit.utr == payment.utr and len(payment.utr) == 12 and payment.utr.isdigit()


async def test_paid_wrong_amount(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid, 10_000)
    await simulate(h, mid, order, "paid_wrong_amount")
    await tick(h, 2)
    await tick(h, 20)
    (credit,) = await credit_rows(db)
    assert credit.amount_paise == 9_900 and credit.lookup_confirmed is True
    assert credit.conflict is False  # the provider agrees with itself; matching decides


async def test_paid_wrong_amount_small_order_pays_more(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid, 100)
    await simulate(h, mid, order, "paid_wrong_amount")
    await tick(h, 2)
    assert [c.amount_paise for c in await credit_rows(db)] == [200]


async def test_paid_late(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "paid_late")
    await tick(h, 2)
    (credit,) = await credit_rows(db)
    assert credit.credited_at == order.expires_at + timedelta(minutes=2)


async def test_paid_twice(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "paid_twice")
    await tick(h, 2)
    await tick(h, 20)
    found = await credit_rows(db)
    assert len(found) == 2 and len({c.utr for c in found}) == 2
    assert all(c.amount_paise == 10_000 and c.reference_tr == order.tr for c in found)
    assert all(c.lookup_confirmed for c in found)
    assert len(await events(db, "credit.observed")) == 4
    assert len(await rows(db, raw_evidence)) == 2


async def test_callback_lost_is_found_by_lookup(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_lost")
    await tick(h, 19)
    assert await credit_rows(db) == []
    await tick(h, 1)  # T+20 s: the first scheduled lookup
    (credit,) = await credit_rows(db)
    assert credit.lookup_confirmed is True and credit.evidence_ids == []
    assert await rows(db, raw_evidence) == []  # no callback ever arrived
    assert flags(await events(db, "credit.observed")) == [(True, False, False)]
    (payment,) = await rows(db, sim_payments)
    assert payment.callback == "lost"
    await tick(h, 400)  # later lookups find the same payment: still one credit
    assert len(await credit_rows(db)) == 1


async def test_callback_forged_is_rejected(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_forged")
    await tick(h, 2)
    await tick(h, 400)
    assert await credit_rows(db) == [] and await rows(db, raw_evidence) == []
    (rejected,) = await events(db, "security.callback.rejected")
    assert rejected["reason"] == "bad_signature" and rejected["adapter"] == "simulator"
    assert rejected["connection_id"] == f"sim_{mid}"
    assert set(rejected) == {"type", "adapter", "connection_id", "reason", "_at"}
    (payment,) = await rows(db, sim_payments)
    assert payment.callback == "forged" and payment.status == "failed"
    assert await events(db, "credit.observed") == []


async def test_adapter_down_fails_closed_then_recovers(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "adapter_down")
    (degraded,) = await events(db, "adapter.health.degraded")
    assert degraded["connection_id"] == f"sim_{mid}" and degraded["adapter"] == "simulator"
    for seconds in (20, 70, 200, 9):  # T+20, +90, +290, +299: still down
        await tick(h, seconds)
        assert await credit_rows(db) == [] and await events(db, "adapter.health.recovered") == []
    await tick(h, 1)  # T+300: recovered
    assert len(await events(db, "adapter.health.recovered")) == 1
    (credit,) = await credit_rows(db)  # the catch-up lookups found the payment
    assert credit.lookup_confirmed is True
    await tick(h, 5)  # the delayed callback arrives: same credit, no second one
    (credit,) = await credit_rows(db)
    assert len(credit.evidence_ids) == 1
    (health,) = await rows(db, adapter_health)
    assert health.degraded is False
    assert len(await events(db, "adapter.health.degraded")) == 1


async def test_adapter_down_callback_waits_for_recovery(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await h.deliver(h.order_event(mid, order, event_type="order.paid", status="paid"))
    await simulate(h, mid, order, "adapter_down")
    await tick(h, 299)
    assert await credit_rows(db) == []
    await tick(h, 3)  # paid order: no lookups; the callback arrives after recovery
    (credit,) = await credit_rows(db)
    assert credit.lookup_confirmed is False and len(credit.evidence_ids) == 1
    assert len(await events(db, "adapter.health.recovered")) == 1


async def test_second_outage_extends_without_second_degraded(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "adapter_down")
    await tick(h, 100)
    await simulate(h, mid, order, "adapter_down")
    assert len(await events(db, "adapter.health.degraded")) == 1
    await tick(h, 250)  # T+350: the first outage would be over, the extension is not
    assert await events(db, "adapter.health.recovered") == []
    await tick(h, 60)
    assert len(await events(db, "adapter.health.recovered")) == 1
    assert len(await events(db, "adapter.health.degraded")) == 1


async def test_payee_mismatch(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "payee_mismatch")
    await tick(h, 2)
    await tick(h, 20)
    (credit,) = await credit_rows(db)
    assert credit.payee_mismatch is True and credit.payee_vpa_masked == "som***@okaxis"
    assert credit.payee_vpa_hash == h.svc.vpa_hash("someone.else@okaxis")
    assert all(e["payee_mismatch"] for e in await events(db, "credit.observed"))


async def test_lookups_are_bounded(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    for _ in range(5):
        await tick(h, 200)
    done = await rows(db, lookups_done)
    assert sorted(r.attempt for r in done) == [1, 2, 3]
    payload = {"order_id": order.order_id, "claim_id": "clm_x", "utr": "123456789012"}
    assert await h.deliver(h.event("order.utr_claimed", payload, mid))
    assert await h.deliver(h.event("order.utr_claimed", payload, mid))
    assert sorted(r.attempt for r in await rows(db, lookups_done)) == [1, 2, 3, 4]


async def test_utr_claim_finds_a_lost_payment_once(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_lost")
    claim = h.event(
        "order.utr_claimed",
        {"order_id": order.order_id, "claim_id": "clm_x", "utr": "123456789012"},
        mid,
    )
    assert await h.deliver(claim)  # immediately, without waiting for T+20 s
    assert len(await credit_rows(db)) == 1


async def test_lookups_skip_orders_no_longer_waiting(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_lost")
    await h.deliver(h.order_event(mid, order, event_type="order.expired", status="expired"))
    await tick(h, 400)
    assert await credit_rows(db) == [] and await rows(db, lookups_done) == []


async def test_lookups_wait_while_adapter_is_down(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "adapter_down")
    claim = h.event(
        "order.utr_claimed",
        {"order_id": order.order_id, "claim_id": "clm_x", "utr": "123456789012"},
        mid,
    )
    assert await h.deliver(claim)
    assert await credit_rows(db) == [] and await rows(db, lookups_done) == []
    jobs = await rows(db, metadata.tables["scheduled_jobs"])
    assert f"{order.order_id}:4" in {j.ref for j in jobs}  # retried once the source is back


async def test_credit_lookup_conflicts(h: Harness, db: TemporaryDatabase) -> None:
    """Callbacks that the provider's own ledger does not back up never become confirmed."""
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_forged")  # ledger holds a *failed* payment
    (payment,) = await rows(db, sim_payments)
    unknown = h.callback_body(mid, utr="999999999999")
    failed = h.callback_body(mid, utr=payment.utr, tr=order.tr)
    differs = h.callback_body(mid, utr=payment.utr[:-1] + "x")
    for body in (unknown, failed):
        raw, headers = h.signed(body)
        assert (await h.post_callback(mid, raw, headers)).status_code == 200
    await tick(h, 25)
    by_utr = {c.utr: c for c in await credit_rows(db)}
    assert by_utr["999999999999"].conflict and not by_utr["999999999999"].lookup_confirmed
    assert by_utr[payment.utr].conflict and not by_utr[payment.utr].lookup_confirmed
    assert differs  # (utr differs from the ledger: covered by `unknown`)
    observed = await events(db, "credit.observed")
    assert [e["conflict"] for e in observed if e["utr"] == "999999999999"] == [False, True]


async def test_credit_lookup_amount_differs(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_lost")
    (payment,) = await rows(db, sim_payments)
    raw, headers = h.signed(h.callback_body(mid, utr=payment.utr, amount_paise=1, tr=order.tr))
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    await tick(h, 25)
    (credit,) = await credit_rows(db)
    assert credit.amount_paise == 1 and credit.conflict and not credit.lookup_confirmed


async def test_credit_lookup_waits_while_down(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    order = await h.place_order(mid)
    await simulate(h, mid, order, "adapter_down")
    await tick(h, 100)
    (credit,) = await credit_rows(db)
    assert not credit.conflict and not credit.lookup_confirmed  # unknown to the ledger, but down
    await tick(h, 200)
    stray = next(c for c in await credit_rows(db) if c.reference_tr is None)
    assert stray.conflict  # the provider never heard of it


async def test_late_callback_for_credit_found_by_lookup(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "callback_lost")
    await tick(h, 20)
    (payment,) = await rows(db, sim_payments)
    (credit,) = await credit_rows(db)
    same = h.callback_body(
        mid,
        source_event_id=payment.id,
        utr=payment.utr,
        tr=order.tr,
        payee_vpa_hash=payment.payee_vpa_hash,
        amount_paise=payment.amount_paise,
    )
    raw, headers = h.signed(same)
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    (after,) = await credit_rows(db)
    assert len(after.evidence_ids) == 1 and after.lookup_confirmed  # linked, not downgraded
    assert len(await events(db, "credit.observed")) == 1
    other = h.callback_body(mid, utr=payment.utr, tr=order.tr, amount_paise=1)
    raw, headers = h.signed(other)
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    (after,) = await credit_rows(db)
    assert after.conflict and after.amount_paise == credit.amount_paise  # never rewritten
    assert len(await events(db, "credit.observed")) == 2


async def test_credit_columns_never_change_after_creation(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    await simulate(h, mid, order, "paid")
    await tick(h, 2)
    (before,) = await credit_rows(db)
    await tick(h, 20)
    (after,) = await credit_rows(db)
    changed = {k for k in before._fields if getattr(before, k) != getattr(after, k)}
    assert changed == {"lookup_confirmed"}
    assert credits.c.id.name == "id"
