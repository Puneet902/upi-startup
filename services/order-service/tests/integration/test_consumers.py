import logging
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.jobs import run_expiry
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness

pytestmark = pytest.mark.integration


def confirmed(h: Harness, mid: str, order: dict[str, Any], **kw: Any) -> Any:
    payload = {
        "match_id": IDS.new("mat"),
        "order_id": order["id"],
        "credit_id": IDS.new("crd"),
        "utr": "UTR000000001",
        "amount_paise": order["payable_amount_paise"],
        "trust_tier": "provider_verified",
        "method": "reference",
        "payer_vpa_masked": "si***@ybl",
        "decided_by": "system",
        **kw,
    }
    return h.evt("match.confirmed", payload, mid)


async def row(db: TemporaryDatabase, order_id: str) -> Any:
    async with db.admin.connect() as conn:
        return (await conn.execute(text("SELECT * FROM orders WHERE id=:i"), {"i": order_id})).one()


async def events(db: TemporaryDatabase, prefix: str = "order.") -> list[str]:
    async with db.admin.connect() as conn:
        rows = await conn.execute(
            text("SELECT event_type FROM outbox WHERE event_type LIKE :p ORDER BY created_at, id"),
            {"p": prefix + "%"},
        )
        return list(rows.scalars())


class TestMatchConfirmed:
    async def test_awaiting_to_paid(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        h.clock.advance(minutes=3)
        ev = confirmed(h, mid, o)
        assert await h.deliver(ev)
        r = await row(db, o["id"])
        assert (
            r.status == "paid" and r.utr == "UTR000000001" and r.match_id == ev.payload["match_id"]
        )
        assert r.paid_at == h.clock.now() and r.trust_tier == "provider_verified"
        assert r.match_method == "reference" and r.payer_vpa_masked == "si***@ybl"
        got = (await h.client().get(f"/orders/{o['id']}", headers=h.headers(mid, idem=None))).json()
        assert got["status"] == "paid"
        assert got["payment"] == {
            "utr": "UTR000000001",
            "amount_paise": 45000,
            "paid_at": "2026-12-03T10:03:00Z",
            "trust_tier": "provider_verified",
            "payer_vpa_masked": "si***@ybl",
            "match_method": "reference",
        }
        async with db.admin.connect() as conn:
            hist = (
                await conn.execute(
                    text(
                        "SELECT to_status, cause_event_id, actor FROM order_transitions ORDER BY id"
                    )
                )
            ).all()
            assert (hist[-1].to_status, hist[-1].cause_event_id) == ("paid", ev.event_id)
            assert hist[-1].actor == "event:match.confirmed"
            assert (
                await conn.execute(text("SELECT count(*) FROM scheduled_jobs"))
            ).scalar_one() == 0

    async def test_duplicate_delivery_and_redelivered_match_are_noops(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        ev = confirmed(h, mid, o)
        assert await h.deliver(ev) is True
        assert await h.deliver(ev) is False  # inbox
        again = confirmed(h, mid, o, match_id=ev.payload["match_id"])
        assert await h.deliver(again) is True  # same match, new event id: transition is a no-op
        assert (await events(db)).count("order.paid") == 1

    async def test_a_different_match_for_a_paid_order_is_refused(
        self, h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        first = confirmed(h, mid, o)
        await h.deliver(first)
        with caplog.at_level(logging.ERROR):
            await h.deliver(confirmed(h, mid, o, utr="UTR000000002"))
        assert "different match" in caplog.text
        r = await row(db, o["id"])
        assert r.match_id == first.payload["match_id"] and r.utr == "UTR000000001"
        assert (await events(db)).count("order.paid") == 1

    async def test_unknown_order_is_dropped_quietly(
        self, h: Harness, caplog: pytest.LogCaptureFixture
    ) -> None:
        mid = await h.provision()
        with caplog.at_level(logging.WARNING):
            assert await h.deliver(
                confirmed(h, mid, {"id": IDS.new("ord"), "payable_amount_paise": 1})
            )
        assert "unknown order" in caplog.text

    async def test_other_tenants_order_is_not_touched(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        a, b = await h.provision(), await h.provision()
        o = await h.create_order(a)
        await h.deliver(confirmed(h, b, o))  # event carries b's tenant, order belongs to a
        assert (await row(db, o["id"])).status == "awaiting_payment"

    async def test_other_mode_order_is_not_touched(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        await h.provision(mid, livemode=True)
        o = await h.create_order(mid)
        await h.deliver(h.evt("match.confirmed", confirmed(h, mid, o).payload, mid, True))
        assert (await row(db, o["id"])).status == "awaiting_payment"

    async def test_confirming_to_paid(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        tr = (await row(db, o["id"])).tr
        credit = {"lookup_confirmed": False, "reference_tr": tr}
        assert await h.deliver(h.evt("credit.observed", credit, mid))
        assert (await row(db, o["id"])).status == "confirming"
        await h.deliver(confirmed(h, mid, o))
        assert (await row(db, o["id"])).status == "paid"
        assert sorted(await events(db)) == [
            "order.awaiting",
            "order.confirming",
            "order.created",
            "order.paid",
        ]

    async def test_late_payment_goes_to_needs_attention(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        h.clock.advance(seconds=900)
        await run_expiry(h.svc, h.svc.sessions, h.clock)
        await h.deliver(confirmed(h, mid, o))
        r = await row(db, o["id"])
        assert (r.status, r.attention_reason, r.utr, r.match_id) == (
            "needs_attention",
            "late_payment",
            None,
            None,
        )
        types = await events(db)
        assert types.count("order.needs_attention") == types.count("order.late_payment") == 1
        assert "order.paid" not in types

    async def test_cancelled_but_paid(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid))
        await h.deliver(confirmed(h, mid, o))
        r = await row(db, o["id"])
        assert (r.status, r.attention_reason) == ("needs_attention", "cancelled_but_paid")
        types = await events(db)
        assert "order.late_payment" not in types and types.count("order.needs_attention") == 1

    async def test_needs_attention_is_left_for_a_human(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(
            h.evt(
                "match.review_required",
                {
                    "case_id": IDS.new("cas"),
                    "reason": "ambiguous",
                    "order_id": o["id"],
                    "credit_id": None,
                    "amount_paise": None,
                },
                mid,
            )
        )
        await h.deliver(confirmed(h, mid, o))
        assert (await row(db, o["id"])).status == "needs_attention"

    async def test_unique_amount_slot_released_after_paid(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        o = await h.create_order(mid, amount_paise=10_000)
        await h.deliver(confirmed(h, mid, o))
        async with db.admin.connect() as conn:
            job = (await conn.execute(text("SELECT kind, due_at FROM scheduled_jobs"))).one()
        assert job.kind == "release_slot" and job.due_at == h.clock.now() + timedelta(minutes=30)

    async def test_same_utr_cannot_pay_two_orders(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        a, b = await h.create_order(mid), await h.create_order(mid)
        await h.deliver(confirmed(h, mid, a))
        with pytest.raises(Exception, match="orders_utr"):
            await h.deliver(confirmed(h, mid, b))  # DB uniqueness: a UTR confirms one order, ever
        assert (await row(db, b["id"])).status == "awaiting_payment"

    async def test_malformed_event_raises_for_retry(self, h: Harness) -> None:
        mid = await h.provision()
        with pytest.raises(Exception, match="validation"):
            await h.deliver(h.evt("match.confirmed", {"order_id": "x"}, mid))


class TestCreditObserved:
    async def test_only_unconfirmed_credits_for_our_orders_matter(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        a, b = await h.provision(), await h.provision()
        o = await h.create_order(a)
        tr = (await row(db, o["id"])).tr
        await h.deliver(h.evt("credit.observed", {"lookup_confirmed": True, "reference_tr": tr}, a))
        await h.deliver(
            h.evt("credit.observed", {"lookup_confirmed": False, "reference_tr": None}, a)
        )
        await h.deliver(
            h.evt("credit.observed", {"lookup_confirmed": False, "reference_tr": "DUNOPE"}, a)
        )
        await h.deliver(
            h.evt("credit.observed", {"lookup_confirmed": False, "reference_tr": tr}, b)
        )
        assert (await row(db, o["id"])).status == "awaiting_payment"
        credit = {"lookup_confirmed": False, "reference_tr": tr, "extra": "ignored"}
        await h.deliver(h.evt("credit.observed", credit, a))
        await h.deliver(h.evt("credit.observed", credit, a))  # second: already confirming
        assert (await row(db, o["id"])).status == "confirming"
        assert (await events(db)).count("order.confirming") == 1

    async def test_expired_order_is_not_pulled_back_to_confirming(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        h.clock.advance(seconds=900)
        await run_expiry(h.svc, h.svc.sessions, h.clock)
        tr = (await row(db, o["id"])).tr
        await h.deliver(
            h.evt("credit.observed", {"lookup_confirmed": False, "reference_tr": tr}, mid)
        )
        assert (await row(db, o["id"])).status == "expired"


def review(h: Harness, mid: str, order_id: str | None, reason: str = "amount_mismatch") -> Any:
    payload = {
        "case_id": IDS.new("cas"),
        "reason": reason,
        "order_id": order_id,
        "credit_id": None,
        "amount_paise": None,
    }
    return h.evt("match.review_required", payload, mid)


def resolved(h: Harness, mid: str, order_id: str | None, outcome: str, **kw: Any) -> Any:
    payload = {
        "case_id": IDS.new("cas"),
        "order_id": order_id,
        "outcome": outcome,
        "match_id": None,
        "utr": None,
        "trust_tier": None,
        "payer_vpa_masked": None,
        "resolved_by": "usr_1",
        "checker_user_id": None,
        **kw,
    }
    return h.evt("match.review_resolved", payload, mid)


class TestReview:
    async def test_review_required_flags_the_order(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(review(h, mid, o["id"]))
        r = await row(db, o["id"])
        assert (r.status, r.attention_reason) == ("needs_attention", "amount_mismatch")
        await h.deliver(review(h, mid, o["id"], "conflict"))  # already flagged
        assert (await events(db)).count("order.needs_attention") == 1

    async def test_review_required_without_or_with_unknown_order(self, h: Harness) -> None:
        mid = await h.provision()
        assert await h.deliver(review(h, mid, None, "unmatched_credit"))
        assert await h.deliver(review(h, mid, IDS.new("ord")))

    async def test_review_required_never_touches_paid(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(confirmed(h, mid, o))
        await h.deliver(review(h, mid, o["id"], "conflict"))
        assert (await row(db, o["id"])).status == "paid"

    async def test_duplicate_credit_review_never_flags_the_order(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        # The case can overtake match.confirmed (separate consumers per event type): the order must
        # still become paid afterwards.
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(review(h, mid, o["id"], "duplicate_credit"))
        assert (await row(db, o["id"])).status == "awaiting_payment"
        await h.deliver(confirmed(h, mid, o))
        assert (await row(db, o["id"])).status == "paid"

    async def test_resolved_paid(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(review(h, mid, o["id"]))
        evidence = {
            "match_id": IDS.new("mat"),
            "utr": "UTR000000009",
            "trust_tier": "bank_verified",
        }
        await h.deliver(resolved(h, mid, o["id"], "paid", **evidence))
        r = await row(db, o["id"])
        assert (r.status, r.utr, r.match_method, r.trust_tier) == (
            "paid",
            "UTR000000009",
            "manual",
            "bank_verified",
        )
        assert (await events(db)).count("order.paid") == 1

    async def test_resolved_paid_without_evidence_stays_in_attention(
        self, h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(review(h, mid, o["id"]))
        with caplog.at_level(logging.ERROR):
            await h.deliver(resolved(h, mid, o["id"], "paid", match_id=IDS.new("mat")))
        assert "without match evidence" in caplog.text
        assert (await row(db, o["id"])).status == "needs_attention"

    @pytest.mark.parametrize(
        ("outcome", "status"), [("expired", "expired"), ("cancelled", "cancelled")]
    )
    async def test_resolved_expired_or_cancelled(
        self, h: Harness, db: TemporaryDatabase, outcome: str, status: str
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(review(h, mid, o["id"]))
        await h.deliver(resolved(h, mid, o["id"], outcome))
        assert (await row(db, o["id"])).status == status
        assert (await events(db)).count(f"order.{status}") == 1

    async def test_resolution_that_does_not_apply(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        evidence = {
            "match_id": IDS.new("mat"),
            "utr": "UTR000000009",
            "trust_tier": "bank_verified",
        }
        await h.deliver(resolved(h, mid, o["id"], "paid", **evidence))  # not in needs_attention
        await h.deliver(review(h, mid, o["id"]))
        await h.deliver(resolved(h, mid, o["id"], "none"))
        await h.deliver(resolved(h, mid, None, "paid", **evidence))
        await h.deliver(resolved(h, mid, IDS.new("ord"), "paid", **evidence))
        assert (await row(db, o["id"])).status == "needs_attention"
