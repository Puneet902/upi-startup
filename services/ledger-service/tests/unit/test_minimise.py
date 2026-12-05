import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.chain import payload_hash
from app.domain.minimise import (
    AUDIT_TYPES,
    LEDGER_TYPES,
    ORDER_TYPES,
    REDACTED,
    RULES,
    SUBSCRIBED,
    minimise,
)
from tests.helpers import CLEAR_VPA, IDS, make_event

CONTRACTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
MER = IDS.new("mer")


def _schema(event_type: str) -> dict[str, Any] | None:
    path = CONTRACTS / event_type / "v1.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else None


def test_every_contracted_fact_type_is_consumed() -> None:
    contracted = {p.name for p in CONTRACTS.iterdir() if p.is_dir()}
    expected = {
        t
        for t in contracted
        if t.startswith(("order.", "user.", "apikey.", "security."))
        or t in {"credit.observed", "merchant.created", "merchant.updated"}
        or t.startswith(("match.", "payee."))
    }
    assert expected <= set(SUBSCRIBED), expected - set(SUBSCRIBED)
    assert {t for t in contracted if t.startswith("order.")} == set(ORDER_TYPES)
    assert "match.review_resolved" in LEDGER_TYPES & AUDIT_TYPES
    assert {"payee.added", "payee.activated", "payee.removed"} <= LEDGER_TYPES & AUDIT_TYPES
    assert "webhook.endpoint.disabled" in AUDIT_TYPES
    assert "ledger.verification.failed" in AUDIT_TYPES
    assert set(RULES) >= set(SUBSCRIBED)


def test_allowlists_only_name_real_contract_fields_and_never_pii() -> None:
    forbidden = {"vpa_encrypted", "name", "email", "phone", "display_name", "business_name", "vpa"}
    for event_type, rule in RULES.items():
        assert not forbidden & set(rule.fields), event_type
        schema = _schema(event_type)
        if schema is not None:
            assert set(rule.fields) <= set(schema["properties"]), event_type
            if rule.ref != "@merchant":
                assert rule.ref in rule.fields, event_type


def test_payee_activated_drops_encrypted_and_clear_vpa_and_name() -> None:
    pid = IDS.new("pye")
    event = make_event(
        "payee.activated",
        {
            "payee_id": pid,
            "vpa_encrypted": "c2VjcmV0LWJsb2I=",
            "vpa_hash": "b" * 64,
            "vpa_masked": "ram***@okicici",
            "name": "Ramesh Kumar",
            "replaced_payee_id": None,
            "vpa": CLEAR_VPA,
            "contact": {"email": "ramesh@example.com", "phone": "+919876543210"},
        },
        MER,
    )
    kept = minimise(event)
    assert kept.ref_id == pid
    assert kept.payload == {
        "payee_id": pid,
        "vpa_hash": "b" * 64,
        "vpa_masked": "ram***@okicici",
        "replaced_payee_id": None,
    }
    dumped = json.dumps(kept.payload)
    for needle in (CLEAR_VPA, "c2VjcmV0", "Ramesh", "example.com", "98765"):
        assert needle not in dumped


def test_clear_vpa_or_email_in_an_allowed_field_is_redacted() -> None:
    event = make_event(
        "match.confirmed",
        {
            "match_id": IDS.new("mat"),
            "order_id": IDS.new("ord"),
            "credit_id": IDS.new("crd"),
            "utr": "412345678901",
            "amount_paise": 100,
            "trust_tier": "bank_verified",
            "method": "reference",
            "payer_vpa_masked": CLEAR_VPA,  # a producer bug: unmasked
            "decided_by": "ramesh@example.com",
        },
        MER,
    )
    kept = minimise(event)
    assert kept.payload["payer_vpa_masked"] == REDACTED
    assert kept.payload["decided_by"] == REDACTED
    assert kept.payload["amount_paise"] == 100
    assert CLEAR_VPA not in json.dumps(kept.payload)


def test_masked_vpa_is_kept() -> None:
    event = make_event(
        "payee.added",
        {"payee_id": IDS.new("pye"), "vpa_masked": "ab***@icici", "name": "X", "status": "x"},
        MER,
    )
    assert minimise(event).payload["vpa_masked"] == "ab***@icici"


def test_only_plain_scalars_survive() -> None:
    event = make_event(
        "order.created",
        {
            "order_id": IDS.new("ord"),
            "status": "x" * 500,  # too long
            "tr": "has\x00nul",
            "amount_paise": 1.5,  # floats never
            "payable_amount_paise": 2**70,  # beyond BIGINT
            "reason": {"nested": "object"},
            "previous_status": None,
            "expires_at": True,
        },
        MER,
    )
    assert minimise(event).payload == {
        "order_id": event.payload["order_id"],
        "previous_status": None,
        "expires_at": True,
    }


@pytest.mark.parametrize(
    "payload",
    [{}, {"case_id": None, "secret": "s3cr3t", "vpa": CLEAR_VPA}, {"case_id": CLEAR_VPA}],
)
def test_unexpected_shape_keeps_only_ids(payload: dict[str, Any]) -> None:
    event = make_event("match.review_resolved", {**payload, "order_id": IDS.new("ord")}, MER)
    kept = minimise(event)
    assert kept.ref_id == event.event_id
    assert kept.payload == {"order_id": event.payload["order_id"]}


def test_unknown_event_type_keeps_ids_only_and_hash_still_covers_everything() -> None:
    event = make_event("order.brand_new", {"order_id": IDS.new("ord"), "email": "a@b.c"}, MER)
    kept = minimise(event)
    assert kept.payload == {"order_id": event.payload["order_id"]}
    assert payload_hash(event.payload) != payload_hash(kept.payload)


def test_merchant_events_reference_the_merchant() -> None:
    event = make_event(
        "merchant.updated",
        {"display_name": "Sri Coaching", "mcc": "8299", "status": "active", "version": 3},
        MER,
    )
    kept = minimise(event)
    assert kept.ref_id == MER
    assert kept.payload == {"mcc": "8299", "status": "active", "version": 3}
