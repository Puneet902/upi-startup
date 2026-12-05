"""Internal events -> public webhook events (docs/04 §4).

Everything is built from an explicit allow-list of fields, never by copying the internal payload,
so a clear payee VPA, the checkout token, the intent URL or a user id cannot leak even if an
upstream snapshot carries them. Missing optional snapshot fields are tolerated; unknown fields are
ignored. The public order object deliberately omits `checkout_url`, `upi_intent_url` and `qr_svg`:
merchants fetch `GET /v1/orders/{id}` for display fields.
"""

from collections.abc import Callable
from typing import Any

from directupi_common.clock import to_wire
from directupi_common.events import EventEnvelope

API_VERSION = "2026-12-01"
PUBLIC_TYPES = (
    "order.paid",
    "order.expired",
    "order.cancelled",
    "order.needs_attention",
    "order.late_payment",
    "attention_case.resolved",
    "adapter.degraded",
    "adapter.recovered",
)
TEST_EVENT_TYPE = "webhook_endpoint.test"


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _masked(value: object) -> str | None:
    """A masked VPA as upstream sent it, or None. A value that looks like a clear VPA (no `*`) is
    dropped rather than forwarded."""
    text = _str(value)
    return text if text is not None and "*" in text else None


def order_object(env: EventEnvelope) -> dict[str, Any]:
    p = env.payload
    payee: dict[str, Any] | None = None
    masked, name = _masked(p.get("payee_vpa_masked")), _str(p.get("payee_name"))
    if masked is not None or name is not None:
        payee = {"vpa_masked": masked, "name": name}
    payment: dict[str, Any] | None = None
    if p.get("paid_at") is not None:
        payment = {
            "utr": _str(p.get("utr")),
            "amount_paise": p.get("payable_amount_paise"),
            "paid_at": _str(p.get("paid_at")),
            "trust_tier": _str(p.get("trust_tier")),
            "payer_vpa_masked": _masked(p.get("payer_vpa_masked")),
            "match_method": _str(p.get("match_method")),
        }
    obj: dict[str, Any] = {
        "id": p.get("order_id"),
        "object": "order",
        "livemode": env.livemode,
        "status": _str(p.get("status")),
        "reference": _str(p.get("reference")),
        "description": _str(p.get("description")),
        "amount_paise": p.get("amount_paise"),
        "payable_amount_paise": p.get("payable_amount_paise"),
        "currency": _str(p.get("currency")) or "INR",
        "payee": payee,
        "expires_at": _str(p.get("expires_at")),
        "payment": payment,
        "metadata": p["metadata"] if isinstance(p.get("metadata"), dict) else {},
        "created_at": _str(p.get("created_at")),
    }
    if env.event_type == "order.needs_attention":
        obj["attention_reason"] = _str(p.get("reason"))
    return obj


def case_object(env: EventEnvelope) -> dict[str, Any]:
    p = env.payload
    return {
        "id": p.get("case_id"),
        "object": "attention_case",
        "livemode": env.livemode,
        "order_id": _str(p.get("order_id")),
        "outcome": _str(p.get("outcome")),
        "resolved_at": to_wire(env.occurred_at),
    }


def adapter_object(env: EventEnvelope, status: str) -> dict[str, Any]:
    p = env.payload
    return {
        "id": p.get("connection_id"),
        "object": "adapter_connection",
        "livemode": env.livemode,
        "adapter": _str(p.get("adapter")),
        "status": status,
        "at": to_wire(env.occurred_at),
    }


def _order_type(env: EventEnvelope) -> tuple[str, dict[str, Any]]:
    return env.event_type, order_object(env)


def _case(env: EventEnvelope) -> tuple[str, dict[str, Any]]:
    return "attention_case.resolved", case_object(env)


def _degraded(env: EventEnvelope) -> tuple[str, dict[str, Any]]:
    return "adapter.degraded", adapter_object(env, "degraded")


def _recovered(env: EventEnvelope) -> tuple[str, dict[str, Any]]:
    return "adapter.recovered", adapter_object(env, "healthy")


TRANSLATORS: dict[str, Callable[[EventEnvelope], tuple[str, dict[str, Any]]]] = {
    "order.paid": _order_type,
    "order.expired": _order_type,
    "order.cancelled": _order_type,
    "order.needs_attention": _order_type,
    "order.late_payment": _order_type,
    "match.review_resolved": _case,
    "adapter.health.degraded": _degraded,
    "adapter.health.recovered": _recovered,
}


def public_event(env: EventEnvelope) -> dict[str, Any] | None:
    """The merchant-facing envelope for `env`, or None if it is not a public event type."""
    translator = TRANSLATORS.get(env.event_type)
    if translator is None:
        return None
    public_type, obj = translator(env)
    return {
        "id": env.event_id,
        "object": "event",
        "type": public_type,
        "created": to_wire(env.occurred_at),
        "livemode": env.livemode,
        "api_version": API_VERSION,
        "data": {"object": obj},
    }
