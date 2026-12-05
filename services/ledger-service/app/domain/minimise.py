"""Payload minimisation (ledger spec §3): per event type an explicit allowlist of fields to keep.
Kept: ids, statuses, amounts, masked values, reasons, actor ids, timestamps. Never kept: clear
VPAs, `vpa_encrypted`, emails, phone numbers, names, raw bodies, tokens. The full payload is
represented by `payload_hash` only (see `chain.payload_hash`). Anything not on the list is
dropped, and a string that still looks like a clear VPA / email address is redacted as a second
line of defence."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from directupi_common.events import EventEnvelope

_MAX_STR = 200
_INT_LIMIT = 2**63
_ID_RE = re.compile(r"[a-z]{2,8}_[0-9A-Z]{26}", re.ASCII)
# name@handle where the local part is not masked (masked VPAs contain "*").
_CLEAR_ADDRESS = re.compile(r"[^\s@*]+@[^\s@]+")
REDACTED = "[redacted]"

_ORDER_SNAPSHOT = (
    "order_id",
    "tr",
    "status",
    "previous_status",
    "amount_paise",
    "payable_amount_paise",
    "payee_vpa_hash",
    "created_at",
    "expires_at",
)
_ORDER_EXTRAS: dict[str, tuple[str, ...]] = {
    "order.needs_attention": ("reason",),
    "order.paid": ("match_id", "utr", "paid_at", "trust_tier", "payer_vpa_masked", "match_method"),
}
ORDER_TYPES = (
    "order.created",
    "order.awaiting",
    "order.confirming",
    "order.paid",
    "order.expired",
    "order.cancelled",
    "order.needs_attention",
    "order.late_payment",
    "order.simulation_requested",
    "order.utr_claimed",
)
_MATCH_RESOLVED = (
    "case_id",
    "order_id",
    "outcome",
    "match_id",
    "utr",
    "trust_tier",
    "payer_vpa_masked",
    "resolved_by",
    "checker_user_id",
)


@dataclass(frozen=True)
class Rule:
    fields: tuple[str, ...]
    ref: str  # payload field holding the subject id; "@merchant" = the envelope's merchant_id


RULES: dict[str, Rule] = {
    **{t: Rule(_ORDER_SNAPSHOT + _ORDER_EXTRAS.get(t, ()), "order_id") for t in ORDER_TYPES},
    "order.simulation_requested": Rule(("order_id", "scenario"), "order_id"),
    "order.utr_claimed": Rule(("order_id", "claim_id", "utr"), "order_id"),
    "credit.observed": Rule(
        (
            "credit_id",
            "connection_id",
            "adapter",
            "trust_tier",
            "utr",
            "amount_paise",
            "payee_vpa_hash",
            "payee_vpa_masked",
            "payer_vpa_masked",
            "reference_tr",
            "credited_at",
            "observed_at",
            "source_event_id",
            "lookup_confirmed",
            "payee_mismatch",
            "conflict",
        ),
        "credit_id",
    ),
    "match.confirmed": Rule(
        (
            "match_id",
            "order_id",
            "credit_id",
            "utr",
            "amount_paise",
            "trust_tier",
            "method",
            "payer_vpa_masked",
            "decided_by",
        ),
        "match_id",
    ),
    "match.review_required": Rule(
        ("case_id", "reason", "order_id", "credit_id", "amount_paise"), "case_id"
    ),
    "match.review_resolved": Rule(_MATCH_RESOLVED, "case_id"),
    "payee.added": Rule(("payee_id", "vpa_masked", "status"), "payee_id"),
    "payee.activated": Rule(
        ("payee_id", "vpa_hash", "vpa_masked", "replaced_payee_id"), "payee_id"
    ),
    "payee.removed": Rule(("payee_id", "vpa_hash", "was_active"), "payee_id"),
    "merchant.created": Rule(("mcc", "status", "version"), "@merchant"),
    "merchant.updated": Rule(("mcc", "status", "version"), "@merchant"),
    "user.created": Rule(("user_id", "merchant_id", "role"), "user_id"),
    "user.login.succeeded": Rule(("user_id",), "user_id"),
    "user.login.failed": Rule(("user_id", "locked"), "user_id"),
    "apikey.created": Rule(("key_id", "kind", "created_by"), "key_id"),
    "apikey.revoked": Rule(("key_id", "reason"), "key_id"),
    "apikey.rolled": Rule(("key_id", "new_key_id", "old_key_valid_until"), "key_id"),
    "security.callback.rejected": Rule(("adapter", "connection_id", "reason"), "connection_id"),
    "security.session.anomaly": Rule(("user_id", "reason"), "user_id"),
    "security.two_factor.changed": Rule(("user_id", "change"), "user_id"),
    "webhook.endpoint.disabled": Rule(
        ("merchant_id", "endpoint_id", "reason", "failing_since"), "endpoint_id"
    ),
    "ledger.verification.failed": Rule(
        ("chain", "entries", "first_bad_seq", "anchor_mismatch", "head_mismatch", "verified_at"),
        "chain",
    ),
}

# Which chain(s) record each event type.
LEDGER_TYPES = frozenset(
    {
        *ORDER_TYPES,
        "credit.observed",
        "match.confirmed",
        "match.review_required",
        "match.review_resolved",
        "payee.added",
        "payee.activated",
        "payee.removed",
        "merchant.created",
        "merchant.updated",
    }
)
AUDIT_TYPES = frozenset(
    {
        "user.created",
        "user.login.succeeded",
        "user.login.failed",
        "apikey.created",
        "apikey.revoked",
        "apikey.rolled",
        "security.callback.rejected",
        "security.session.anomaly",
        "security.two_factor.changed",
        "match.review_resolved",
        "payee.added",
        "payee.activated",
        "payee.removed",
        "webhook.endpoint.disabled",
        "ledger.verification.failed",
    }
)
SUBSCRIBED = sorted(LEDGER_TYPES | AUDIT_TYPES)


def _scalar(value: Any) -> tuple[bool, Any]:  # noqa: ANN401 - untrusted JSON
    """(keep, cleaned). Only short strings, integers (never floats), booleans and null survive."""
    if value is None or isinstance(value, bool):
        return True, value
    if isinstance(value, int):
        return (abs(value) < _INT_LIMIT), value
    if isinstance(value, str):
        if len(value) > _MAX_STR or "\x00" in value:
            return False, None
        return True, REDACTED if _CLEAR_ADDRESS.search(value) else value
    return False, None


def _ids_only(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in payload.items()
        if k.endswith("_id") and isinstance(v, str) and _ID_RE.fullmatch(v)
    }


@dataclass(frozen=True)
class Minimised:
    ref_id: str
    payload: dict[str, Any]


def minimise(event: EventEnvelope) -> Minimised:
    """What the ledger keeps of `event`. Unknown types, or a payload whose subject id is missing or
    malformed, keep only id-shaped fields (the payload hash still proves the rest)."""
    rule = RULES.get(event.event_type)
    payload = event.payload
    if rule is None:
        return Minimised(event.event_id, _ids_only(payload))
    ref = event.merchant_id if rule.ref == "@merchant" else payload.get(rule.ref)
    if not isinstance(ref, str) or not ref or not _scalar(ref)[0] or _scalar(ref)[1] == REDACTED:
        return Minimised(event.event_id, _ids_only(payload))
    kept: dict[str, Any] = {}
    for name in rule.fields:
        if name in payload:
            keep, value = _scalar(payload[name])
            if keep:
                kept[name] = value
    return Minimised(ref, kept)
