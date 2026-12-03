"""Matching rules: one table row per branch (matching spec §9), cap boundaries, and the M2 exit
property: across 10,000 random interleavings of orders and credits, nothing is ever confirmed that a
careful human wouldn't call a genuine, complete, on-time payment to the right payee (0 false
paid)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.domain.rules import (
    Caps,
    Credit,
    Decision,
    OrderView,
    Reason,
    decide,
    lookup_deferred_until,
    needs_second_approver,
)

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
MER, OTHER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1", "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T2"


def order(**kw: object) -> OrderView:
    base = {
        "order_id": "ord_1",
        "merchant_id": MER,
        "livemode": True,
        "tr": "DUAAAAAAAAAAAA",
        "payable_amount_paise": 45_000,
        "created_at": NOW - timedelta(minutes=5),
        "expires_at": NOW + timedelta(minutes=10),
        "status": "awaiting_payment",
        "matched": False,
    }
    base.update(kw)
    return OrderView(**base)  # type: ignore[arg-type]


def credit(**kw: object) -> Credit:
    base = {
        "credit_id": "crd_1",
        "merchant_id": MER,
        "livemode": True,
        "trust_tier": "provider_verified",
        "utr": "612345678901",
        "amount_paise": 45_000,
        "reference_tr": "DUAAAAAAAAAAAA",
        "credited_at": NOW,
        "observed_at": NOW,
        "lookup_confirmed": True,
    }
    base.update(kw)
    return Credit(**base)  # type: ignore[arg-type]


def run(
    c: Credit, orders: list[OrderView] | None = None, *, dup: bool = False, caps: Caps | None = None
) -> Decision:
    return decide(
        c,
        [order()] if orders is None else orders,
        utr_already_matched=dup,
        caps=caps or Caps(),
        now=NOW,
    )


@pytest.mark.parametrize(
    ("c", "orders", "dup", "expected"),
    [
        (credit(), None, False, Decision("confirm", None, "ord_1", "reference")),
        (
            credit(reference_tr=None),
            None,
            False,
            Decision("confirm", None, "ord_1", "unique_amount"),
        ),
        (
            credit(reference_tr="DUZZZZZZZZZZZZ", observed_at=NOW - timedelta(minutes=11)),
            None,
            False,
            Decision("review", Reason.UNMATCHED),
        ),
        (
            credit(reference_tr="DUZZZZZZZZZZZZ"),
            None,
            False,
            Decision("wait"),
        ),  # order may not be known yet
        (
            credit(reference_tr=None),
            [order(), order(order_id="ord_2", tr="DUBBBBBBBBBBBB")],
            False,
            Decision("review", Reason.AMBIGUOUS),
        ),
        (
            credit(amount_paise=44_900),
            None,
            False,
            Decision("review", Reason.AMOUNT_MISMATCH, "ord_1"),
        ),
        (
            credit(credited_at=NOW + timedelta(minutes=11)),
            None,
            False,
            Decision("review", Reason.LATE, "ord_1"),
        ),
        (credit(), None, True, Decision("review", Reason.DUPLICATE, "ord_1")),
        (
            credit(),
            [order(matched=True, status="paid")],
            False,
            Decision("review", Reason.DUPLICATE, "ord_1"),
        ),
        (
            credit(payee_mismatch=True),
            None,
            False,
            Decision("review", Reason.SECURITY_REVIEW, "ord_1"),
        ),
        (credit(conflict=True), None, False, Decision("review", Reason.CONFLICT, "ord_1")),
        (
            credit(lookup_confirmed=False),
            None,
            False,
            Decision("review", Reason.NEEDS_APPROVAL, "ord_1"),
        ),
        (
            credit(),
            [order(status="cancelled")],
            False,
            Decision("review", Reason.CANCELLED_BUT_PAID, "ord_1"),
        ),
        (credit(), [order(status="expired")], False, Decision("review", Reason.LATE, "ord_1")),
        (
            credit(merchant_id=OTHER, observed_at=NOW - timedelta(hours=1)),
            None,
            False,
            Decision("review", Reason.UNMATCHED),
        ),
        (
            credit(livemode=False, observed_at=NOW - timedelta(hours=1)),
            None,
            False,
            Decision("review", Reason.UNMATCHED),
        ),  # test credits never touch live orders
    ],
)
def test_branches(c: Credit, orders: list[OrderView] | None, dup: bool, expected: Decision) -> None:
    assert run(c, orders, dup=dup) == expected


@pytest.mark.parametrize(
    ("amount", "confirmed"), [(199_999, True), (200_000, True), (200_001, False)]
)  # ₹1,999.99 / ₹2,000.00 / ₹2,000.01
def test_device_cap_boundary(amount: int, confirmed: bool) -> None:
    c = credit(trust_tier="device_observed", amount_paise=amount, lookup_confirmed=False)
    d = run(c, [order(payable_amount_paise=amount)])
    assert (d.kind == "confirm") is confirmed


def test_merchant_can_lower_device_cap_but_not_raise() -> None:
    c = credit(trust_tier="device_observed", amount_paise=150_000)
    assert (
        run(c, [order(payable_amount_paise=150_000)], caps=Caps(device_paise=100_000)).kind
        == "review"
    )
    big = credit(trust_tier="device_observed", amount_paise=300_000)
    assert (
        run(big, [order(payable_amount_paise=300_000)], caps=Caps(device_paise=900_000)).kind
        == "review"
    )


def test_auto_cap_boundary() -> None:
    caps = Caps(auto_confirm_paise=10_000_000)
    assert (
        run(
            credit(amount_paise=10_000_000), [order(payable_amount_paise=10_000_000)], caps=caps
        ).kind
        == "confirm"
    )
    d = run(credit(amount_paise=10_000_001), [order(payable_amount_paise=10_000_001)], caps=caps)
    assert d.reason == Reason.NEEDS_APPROVAL


def test_simulated_only_in_test_mode() -> None:
    sim = credit(trust_tier="simulated", livemode=False)
    assert run(sim, [order(livemode=False)]).kind == "confirm"
    assert run(replace(sim, livemode=True), [order()]).reason == Reason.SECURITY_REVIEW


def test_unique_amount_window_and_closed_orders() -> None:
    c = credit(
        reference_tr=None,
        credited_at=NOW + timedelta(minutes=45),
        observed_at=NOW - timedelta(hours=1),
    )
    assert run(c).reason == Reason.UNMATCHED  # beyond expires_at + 30 min
    c2 = credit(reference_tr=None, observed_at=NOW - timedelta(hours=1))
    assert run(c2, [order(matched=True)]).reason == Reason.UNMATCHED


def test_maker_checker_threshold() -> None:
    assert not needs_second_approver(4_999_999) and needs_second_approver(5_000_000)


# --- M2 exit criterion: 0 false paid over 10,000 random runs ---

TIERS = ["bank_verified", "provider_verified", "device_observed", "simulated"]
MERCHANTS = [MER, OTHER]


@st.composite
def worlds(draw: st.DrawFn) -> tuple[list[OrderView], list[Credit], Caps]:
    n_orders = draw(st.integers(1, 6))
    orders = []
    for i in range(n_orders):
        created = NOW - timedelta(minutes=draw(st.integers(0, 120)))
        orders.append(
            OrderView(
                order_id=f"ord_{i}",
                merchant_id=draw(st.sampled_from(MERCHANTS)),
                livemode=draw(st.booleans()),
                tr=f"DU{i:012d}",
                payable_amount_paise=draw(
                    st.sampled_from([100, 45_000, 45_001, 199_999, 200_001, 10_000_001])
                ),
                created_at=created,
                expires_at=created + timedelta(minutes=draw(st.integers(2, 60))),
                status=draw(
                    st.sampled_from(
                        [
                            "awaiting_payment",
                            "awaiting_payment",
                            "confirming",
                            "expired",
                            "cancelled",
                        ]
                    )
                ),
                matched=False,
            )
        )
    credits = []
    for j in range(draw(st.integers(1, 10))):
        target = draw(st.sampled_from(orders))
        credits.append(
            Credit(
                credit_id=f"crd_{j}",
                merchant_id=draw(st.sampled_from([target.merchant_id, *MERCHANTS])),
                livemode=draw(st.sampled_from([target.livemode, not target.livemode])),
                trust_tier=draw(st.sampled_from(TIERS)),
                utr=f"6{draw(st.integers(0, 4)):011d}",  # few UTRs: many repeats
                amount_paise=draw(
                    st.sampled_from(
                        [target.payable_amount_paise, target.payable_amount_paise - 1, 45_000]
                    )
                ),
                reference_tr=draw(st.sampled_from([target.tr, None, "DUNOSUCHORDER0"])),
                credited_at=target.created_at + timedelta(minutes=draw(st.integers(-5, 90))),
                observed_at=NOW - timedelta(minutes=draw(st.integers(0, 30))),
                lookup_confirmed=draw(st.booleans()),
                payee_mismatch=draw(st.booleans()),
                conflict=draw(st.booleans()),
            )
        )
    caps = Caps(
        auto_confirm_paise=draw(st.sampled_from([200_000, 10_000_000])),
        device_paise=draw(st.sampled_from([100_000, 200_000])),
    )
    return orders, credits, caps


def genuine(c: Credit, o: OrderView, caps: Caps) -> bool:
    """An independent statement of when money may be called 'paid' without a human."""
    if (c.merchant_id, c.livemode) != (o.merchant_id, o.livemode) or c.payee_mismatch or c.conflict:
        return False
    if c.amount_paise != o.payable_amount_paise or c.credited_at > o.expires_at:
        return False
    if o.status not in ("created", "awaiting_payment", "confirming"):
        return False
    if c.trust_tier in ("bank_verified", "provider_verified"):
        return c.lookup_confirmed and c.amount_paise <= caps.auto_confirm_paise
    if c.trust_tier == "device_observed":
        return c.amount_paise <= min(caps.device_paise, 200_000)
    return not c.livemode and c.lookup_confirmed


@settings(max_examples=10_000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(worlds())
def test_zero_false_paid(world: tuple[list[OrderView], list[Credit], Caps]) -> None:
    orders, credits, caps = world
    by_id = {o.order_id: o for o in orders}
    used_utrs: dict[tuple[str, bool, str], str] = {}
    confirmed: dict[str, str] = {}
    for c in credits:
        d = decide(
            c,
            list(by_id.values()),
            utr_already_matched=(c.merchant_id, c.livemode, c.utr) in used_utrs,
            caps=caps,
            now=NOW,
        )
        if d.kind != "confirm":
            continue
        assert d.order_id is not None
        o = by_id[d.order_id]
        assert genuine(c, o, caps), (c, o)
        if c.reference_tr is not None:
            assert c.reference_tr == o.tr
        assert d.order_id not in confirmed, "an order was confirmed twice"
        key = (c.merchant_id, c.livemode, c.utr)
        assert key not in used_utrs, "a UTR confirmed two orders"
        used_utrs[key] = d.order_id
        confirmed[d.order_id] = c.credit_id
        by_id[d.order_id] = replace(o, matched=True, status="paid")


# --- lookup grace (M2.4) ---
SEEN = NOW - timedelta(minutes=3)


@pytest.mark.parametrize("tier", ["bank_verified", "provider_verified", "simulated"])
def test_unconfirmed_lookup_tier_is_deferred_until_ten_minutes_after_first_seen(tier: str) -> None:
    c = credit(trust_tier=tier, lookup_confirmed=False, livemode=False)
    assert lookup_deferred_until(c, SEEN, NOW) == SEEN + timedelta(minutes=10)


def test_deferral_ends_at_the_deadline() -> None:
    c = credit(lookup_confirmed=False)
    assert lookup_deferred_until(c, SEEN, SEEN + timedelta(minutes=10)) is None
    assert lookup_deferred_until(c, SEEN, SEEN + timedelta(minutes=10, seconds=-1)) is not None


@pytest.mark.parametrize(
    "kw",
    [
        {"lookup_confirmed": True},
        {"trust_tier": "device_observed", "lookup_confirmed": False},
        {"lookup_confirmed": False, "payee_mismatch": True},
        {"lookup_confirmed": False, "conflict": True},
        {"trust_tier": "simulated", "lookup_confirmed": False, "livemode": True},
    ],
)
def test_nothing_else_is_deferred(kw: dict[str, object]) -> None:
    assert lookup_deferred_until(credit(**kw), SEEN, NOW) is None


def test_after_the_grace_an_unconfirmed_credit_needs_approval_never_confirms() -> None:
    c = credit(lookup_confirmed=False)
    assert lookup_deferred_until(c, SEEN, NOW + timedelta(minutes=8)) is None
    assert run(c) == Decision("review", Reason.NEEDS_APPROVAL, "ord_1")
