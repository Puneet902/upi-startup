"""Order state machine (docs/05 §3). The same table is enforced again by a database trigger
(migration 0001).

`paid` is terminal: nothing leaves it, ever.
"""

from enum import StrEnum


class Status(StrEnum):
    CREATED = "created"
    AWAITING = "awaiting_payment"
    CONFIRMING = "confirming"
    PAID = "paid"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    NEEDS_ATTENTION = "needs_attention"


S = Status
ALLOWED: dict[Status, frozenset[Status]] = {
    S.CREATED: frozenset({S.AWAITING, S.EXPIRED, S.CANCELLED}),
    S.AWAITING: frozenset({S.CONFIRMING, S.PAID, S.NEEDS_ATTENTION, S.EXPIRED, S.CANCELLED}),
    S.CONFIRMING: frozenset({S.PAID, S.NEEDS_ATTENTION}),
    S.EXPIRED: frozenset({S.NEEDS_ATTENTION}),
    S.CANCELLED: frozenset({S.NEEDS_ATTENTION}),
    S.NEEDS_ATTENTION: frozenset({S.PAID, S.EXPIRED, S.CANCELLED}),
    S.PAID: frozenset(),
}
TERMINAL = frozenset({S.PAID})


class IllegalTransition(Exception):
    def __init__(self, frm: Status, to: Status) -> None:
        super().__init__(f"illegal order transition {frm} -> {to}")
        self.frm, self.to = frm, to


def can(frm: Status, to: Status) -> bool:
    return to in ALLOWED[frm]


def check(frm: Status, to: Status) -> None:
    if not can(frm, to):
        raise IllegalTransition(frm, to)


def sources_of(to: Status) -> frozenset[Status]:
    """States from which `to` may be entered: used in the conditional UPDATE's WHERE clause."""
    return frozenset(frm for frm, targets in ALLOWED.items() if to in targets)


# --- what each incoming fact does to an order (None = ignore, already applied or not applicable)
# ---


def on_match_confirmed(status: Status) -> tuple[Status, str | None] | None:
    """Returns (new status, attention reason)."""
    if status in (S.AWAITING, S.CONFIRMING):
        return S.PAID, None
    if status == S.CANCELLED:
        return S.NEEDS_ATTENTION, "cancelled_but_paid"
    if status == S.EXPIRED:
        return S.NEEDS_ATTENTION, "late_payment"
    # paid (duplicate delivery), needs_attention (a human decides), created (never confirm)
    return None


def on_review_required(status: Status) -> Status | None:
    if status in (S.AWAITING, S.CONFIRMING, S.EXPIRED, S.CANCELLED):
        return S.NEEDS_ATTENTION
    return None


def on_review_resolved(status: Status, outcome: str) -> Status | None:
    if status != S.NEEDS_ATTENTION or outcome not in ("paid", "expired", "cancelled"):
        return None
    return Status(outcome)


def on_unconfirmed_credit(status: Status) -> Status | None:
    return S.CONFIRMING if status == S.AWAITING else None


def on_expiry(status: Status) -> Status | None:
    """Confirming orders are never expired: a payment is being checked."""
    return S.EXPIRED if status in (S.CREATED, S.AWAITING) else None
