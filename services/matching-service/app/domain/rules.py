"""The matching algorithm (matching spec §3), as a pure function so every branch is table- and
property-tested. `decide` never confirms from anything but a verified credit; every doubt becomes
a review case."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

TrustTier = Literal["bank_verified", "provider_verified", "device_observed", "simulated"]
WINDOW_BEFORE = timedelta(minutes=1)
WINDOW_AFTER = timedelta(minutes=30)
WAIT_FOR_ORDER = timedelta(minutes=10)
LOOKUP_GRACE = timedelta(minutes=10)
LOOKUP_TIERS = frozenset({"bank_verified", "provider_verified", "simulated"})
DEFAULT_AUTO_CAP_PAISE = 10_000_000  # ₹1,00,000
DEVICE_CAP_PAISE = 200_000  # ₹2,000
MAKER_CHECKER_THRESHOLD_PAISE = 5_000_000  # ₹50,000


class Reason(StrEnum):
    UNMATCHED = "unmatched_credit"
    AMBIGUOUS = "ambiguous"
    AMOUNT_MISMATCH = "amount_mismatch"
    LATE = "late_payment"
    DUPLICATE = "duplicate_credit"
    NEEDS_APPROVAL = "needs_approval"
    SECURITY_REVIEW = "security_review"
    CANCELLED_BUT_PAID = "cancelled_but_paid"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class Credit:
    credit_id: str
    merchant_id: str
    livemode: bool
    trust_tier: TrustTier
    utr: str
    amount_paise: int
    reference_tr: str | None
    credited_at: datetime
    observed_at: datetime
    lookup_confirmed: bool
    payee_mismatch: bool = False
    conflict: bool = False


@dataclass(frozen=True)
class OrderView:
    order_id: str
    merchant_id: str
    livemode: bool
    tr: str
    payable_amount_paise: int
    created_at: datetime
    expires_at: datetime
    status: str  # order-service status as last seen
    matched: bool  # a match already exists for this order


@dataclass(frozen=True)
class Caps:
    auto_confirm_paise: int = DEFAULT_AUTO_CAP_PAISE
    device_paise: int = DEVICE_CAP_PAISE


@dataclass(frozen=True)
class Decision:
    kind: Literal["confirm", "review", "wait"]
    reason: Reason | None = None
    order_id: str | None = None
    method: Literal["reference", "unique_amount"] | None = None


_OPEN = frozenset({"created", "awaiting_payment", "confirming"})


def _candidates(credit: Credit, orders: list[OrderView]) -> tuple[list[OrderView], str | None]:
    mine = [
        o for o in orders if o.merchant_id == credit.merchant_id and o.livemode == credit.livemode
    ]
    if credit.reference_tr is not None:
        return [o for o in mine if o.tr == credit.reference_tr], "reference"
    in_window = [
        o
        for o in mine
        if o.status in _OPEN
        and not o.matched
        and o.payable_amount_paise == credit.amount_paise
        and o.created_at - WINDOW_BEFORE <= credit.credited_at <= o.expires_at + WINDOW_AFTER
    ]
    return in_window, "unique_amount"


def _trust_gate(credit: Credit, caps: Caps) -> Reason | None:  # noqa: PLR0911
    """None means the credit may auto-confirm."""
    if credit.payee_mismatch:
        return Reason.SECURITY_REVIEW
    if credit.conflict:
        return Reason.CONFLICT
    if credit.trust_tier in ("bank_verified", "provider_verified"):
        if not credit.lookup_confirmed:
            return Reason.NEEDS_APPROVAL
        return None if credit.amount_paise <= caps.auto_confirm_paise else Reason.NEEDS_APPROVAL
    if credit.trust_tier == "device_observed":
        limit = min(caps.device_paise, DEVICE_CAP_PAISE)
        return None if credit.amount_paise <= limit else Reason.NEEDS_APPROVAL
    # simulated: test mode only, and only once the simulated lookup has confirmed it
    if credit.livemode:
        return Reason.SECURITY_REVIEW
    return None if credit.lookup_confirmed else Reason.NEEDS_APPROVAL


def decide(  # noqa: PLR0911 - one exit per rule, in the spec's order
    credit: Credit,
    orders: list[OrderView],
    *,
    utr_already_matched: bool,
    caps: Caps,
    now: datetime,
) -> Decision:
    candidates, method = _candidates(credit, orders)
    single = candidates[0].order_id if len(candidates) == 1 else None
    if credit.payee_mismatch:  # never let a payment to the wrong VPA look like an order payment
        return Decision("review", Reason.SECURITY_REVIEW, single)
    if utr_already_matched:
        return Decision("review", Reason.DUPLICATE, single)
    if not candidates:
        if credit.reference_tr is not None and now - credit.observed_at < WAIT_FOR_ORDER:
            return Decision("wait")  # the order event may not have arrived yet
        return Decision("review", Reason.UNMATCHED)
    if len(candidates) > 1:
        return Decision("review", Reason.AMBIGUOUS)
    order = candidates[0]

    def review(reason: Reason) -> Decision:
        return Decision("review", reason, order.order_id, None)

    if order.matched:
        return review(Reason.DUPLICATE)  # a second payment for an order that is already paid
    if credit.amount_paise != order.payable_amount_paise:
        return review(Reason.AMOUNT_MISMATCH)
    if credit.credited_at > order.expires_at:
        return review(Reason.LATE)
    if order.status == "cancelled":
        return review(Reason.CANCELLED_BUT_PAID)
    if order.status not in _OPEN:
        return review(Reason.LATE if order.status == "expired" else Reason.DUPLICATE)
    gate = _trust_gate(credit, caps)
    if gate is not None:
        return review(gate)
    return Decision("confirm", None, order.order_id, method)  # type: ignore[arg-type]


def needs_second_approver(amount_paise: int) -> bool:
    return amount_paise >= MAKER_CHECKER_THRESHOLD_PAISE


def lookup_deferred_until(
    credit: Credit, first_seen_at: datetime, now: datetime
) -> datetime | None:
    """Lookup grace: a credit whose source can be looked up (bank, provider, simulator) arrives
    first from a callback (`lookup_confirmed=false`) and again once the status lookup has
    confirmed it. Until then, or until `LOOKUP_GRACE` after we first saw it, no case is opened.
    Returns the deadline while the credit is deferred, else None (run `decide`, which turns an
    unconfirmed credit into `needs_approval`). Flagged credits (`payee_mismatch`, `conflict`) and
    live-mode simulated credits are never deferred: they need a human immediately."""
    if credit.trust_tier not in LOOKUP_TIERS or credit.lookup_confirmed:
        return None
    if credit.payee_mismatch or credit.conflict:
        return None
    if credit.trust_tier == "simulated" and credit.livemode:
        return None
    deadline = first_seen_at + LOOKUP_GRACE
    return deadline if now < deadline else None
