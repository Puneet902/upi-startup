import json
from typing import Any

import pytest

from app.domain.translate import API_VERSION, PUBLIC_TYPES, public_event
from directupi_common.clock import FakeClock
from directupi_common.events import new_event
from tests.helpers import IDS, T0, new_merchant, order_event

CLEAR_VPA = "sricoaching@icici"
SECRETS_IN_SNAPSHOT = {
    "payee_vpa": CLEAR_VPA,
    "payer_vpa": "someone@ybl",
    "checkout_url": "https://pay.directupi.in/c/TOKEN-SECRET-123",
    "upi_intent_url": f"upi://pay?pa={CLEAR_VPA}&pn=Sri&am=450.00&cu=INR&tr=DU7K2M",
    "qr_svg": "<svg>sricoaching@icici</svg>",
    "checkout_token": "TOKEN-SECRET-123",
    "created_by": "usr_01JD3Z0000000000000000000A",
}


@pytest.mark.parametrize(
    "event_type",
    [
        "order.paid",
        "order.expired",
        "order.cancelled",
        "order.needs_attention",
        "order.late_payment",
    ],
)
def test_order_events_keep_their_type_and_public_shape(event_type: str) -> None:
    env = order_event(event_type, new_merchant(), True, **SECRETS_IN_SNAPSHOT)
    out = public_event(env)
    assert out is not None
    assert (out["id"], out["object"], out["type"], out["livemode"]) == (
        env.event_id,
        "event",
        event_type,
        True,
    )
    assert out["api_version"] == API_VERSION == "2026-12-01"
    assert out["created"] == "2026-12-03T10:00:00Z"
    obj = out["data"]["object"]
    assert obj["object"] == "order"
    assert obj["id"] == env.payload["order_id"]
    assert obj["amount_paise"] == 45000
    assert obj["currency"] == "INR"
    text = json.dumps(out)
    for forbidden in (*SECRETS_IN_SNAPSHOT.values(), "checkout_url", "upi_intent_url", "qr_svg"):
        assert forbidden not in text
    assert "sricoaching" not in text
    assert "payee_vpa_hash" not in text
    assert "DUABCDEFGHIJKL" not in text  # the transaction ref `tr` stays internal


def test_paid_order_carries_the_payment_with_masked_payer() -> None:
    out = public_event(order_event("order.paid", new_merchant()))
    assert out is not None
    obj = out["data"]["object"]
    assert obj["status"] == "paid"
    assert obj["payment"] == {
        "utr": "612345678901",
        "amount_paise": 45000,
        "paid_at": "2026-12-03T10:05:00Z",
        "trust_tier": "provider_verified",
        "payer_vpa_masked": "si***@ybl",
        "match_method": "reference",
    }


def test_unmasked_payer_vpa_is_dropped_not_forwarded() -> None:
    out = public_event(order_event("order.paid", new_merchant(), payer_vpa_masked="someone@ybl"))
    assert out is not None
    assert out["data"]["object"]["payment"]["payer_vpa_masked"] is None
    assert "someone" not in json.dumps(out)


def test_payee_only_as_masked_and_name() -> None:
    out = public_event(
        order_event(
            "order.expired", new_merchant(), payee_vpa_masked="sri***@icici", payee_name="Sri"
        )
    )
    assert out is not None
    assert out["data"]["object"]["payee"] == {"vpa_masked": "sri***@icici", "name": "Sri"}
    out = public_event(order_event("order.expired", new_merchant(), payee_vpa_masked="sri@icici"))
    assert out is not None
    assert (
        out["data"]["object"]["payee"] is None
        or out["data"]["object"]["payee"]["vpa_masked"] is None
    )
    assert "sri@icici" not in json.dumps(out)


def test_tolerates_missing_optional_fields_and_unknown_ones() -> None:
    env = order_event("order.cancelled", new_merchant(), future_field={"a": 1})
    p: dict[str, Any] = dict(env.payload)
    for k in ("reference", "currency"):
        del p[k]
    bare = new_event(
        "order.cancelled",
        p,
        producer="order-service",
        livemode=False,
        merchant_id=env.merchant_id,
        ids=IDS,
        clock=FakeClock(T0),
    )
    out = public_event(bare)
    assert out is not None
    obj = out["data"]["object"]
    assert obj["reference"] is None
    assert obj["currency"] == "INR"
    assert obj["payment"] is None
    assert obj["metadata"] == {}
    assert "future_field" not in json.dumps(out)


def test_needs_attention_exposes_the_reason() -> None:
    out = public_event(order_event("order.needs_attention", new_merchant()))
    assert out is not None
    assert out["data"]["object"]["attention_reason"] == "amount_mismatch"


def test_review_resolved_becomes_attention_case_resolved_without_user_ids() -> None:
    env = new_event(
        "match.review_resolved",
        {
            "case_id": "cas_01JD3Z0000000000000000000A",
            "order_id": "ord_01JD3Z0000000000000000000B",
            "outcome": "paid",
            "match_id": "mat_01JD3Z0000000000000000000C",
            "utr": "612345678901",
            "trust_tier": "bank_verified",
            "payer_vpa_masked": "si***@ybl",
            "resolved_by": "usr_01JD3Z0000000000000000000D",
            "checker_user_id": "usr_01JD3Z0000000000000000000E",
        },
        producer="matching-service",
        livemode=False,
        merchant_id=new_merchant(),
        ids=IDS,
        clock=FakeClock(T0),
    )
    out = public_event(env)
    assert out is not None
    assert out["type"] == "attention_case.resolved"
    assert out["data"]["object"] == {
        "id": "cas_01JD3Z0000000000000000000A",
        "object": "attention_case",
        "livemode": False,
        "order_id": "ord_01JD3Z0000000000000000000B",
        "outcome": "paid",
        "resolved_at": "2026-12-03T10:00:00Z",
    }
    text = json.dumps(out)
    for leaked in ("usr_", "612345678901", "mat_", "payer", "checker"):
        assert leaked not in text


@pytest.mark.parametrize(
    ("internal", "public", "status"),
    [
        ("adapter.health.degraded", "adapter.degraded", "degraded"),
        ("adapter.health.recovered", "adapter.recovered", "healthy"),
    ],
)
def test_adapter_events(internal: str, public: str, status: str) -> None:
    env = new_event(
        internal,
        {
            "connection_id": "con_01JD3Z0000000000000000000A",
            "adapter": "phonepe",
            "reason": "timeout 10.0.0.7",
        },
        producer="verification-service",
        livemode=False,
        merchant_id=new_merchant(),
        ids=IDS,
        clock=FakeClock(T0),
    )
    out = public_event(env)
    assert out is not None
    assert out["type"] == public
    assert out["data"]["object"] == {
        "id": "con_01JD3Z0000000000000000000A",
        "object": "adapter_connection",
        "livemode": False,
        "adapter": "phonepe",
        "status": status,
        "at": "2026-12-03T10:00:00Z",
    }
    assert "10.0.0.7" not in json.dumps(out)  # the internal reason text stays internal


def test_non_public_events_are_ignored() -> None:
    assert public_event(order_event("order.created", new_merchant())) is None
    assert len(PUBLIC_TYPES) == 8
