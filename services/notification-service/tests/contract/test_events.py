"""This service emits no events. Every event it consumes must still match the shared contracts (a
producer's valid payload must be handled), and it must tolerate unknown fields."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import func, select

from app.events.handlers import HANDLERS
from app.repo.tables import intents, outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
KEY = IDS.new("mer").replace("mer_", "key_")
PAYEE = IDS.new("mer").replace("mer_", "pye_")
SAMPLES: dict[str, dict[str, Any]] = {
    "payee.added": {
        "payee_id": PAYEE,
        "vpa_masked": "sr***@icici",
        "name": "Sri",
        "status": "verified",
    },
    "payee.activated": {
        "payee_id": PAYEE,
        "vpa_encrypted": "AAAA",
        "vpa_hash": "a" * 64,
        "vpa_masked": "sr***@icici",
        "name": "Sri",
        "replaced_payee_id": None,
    },
    "payee.removed": {"payee_id": PAYEE, "vpa_hash": "a" * 64, "was_active": True},
    "apikey.created": {"key_id": KEY, "kind": "sk", "created_by": IDS.new("usr")},
    "apikey.rolled": {
        "key_id": KEY,
        "new_key_id": KEY,
        "old_key_valid_until": "2026-12-04T10:00:00Z",
    },
    "apikey.revoked": {"key_id": KEY, "reason": "revoked"},
    "security.two_factor.changed": {"user_id": IDS.new("usr"), "change": "totp_enabled"},
    "match.review_required": {
        "case_id": "cas_" + IDS.new("mer")[4:],
        "reason": "ambiguous",
        "order_id": None,
        "credit_id": None,
        "amount_paise": 45007,
    },
    "adapter.health.degraded": {
        "connection_id": "con_1",
        "adapter": "phonepe",
        "reason": "timeout",
    },
    "adapter.health.recovered": {"connection_id": "con_1", "adapter": "phonepe"},
}


def _schema_for(event_type: str) -> Draft202012Validator | None:
    path = EVENTS / event_type / "v1.json"
    if not path.exists():
        return None  # webhook.* contracts belong to webhook-service and are not published yet
    return Draft202012Validator(
        json.loads(path.read_text("utf-8")), format_checker=Draft202012Validator.FORMAT_CHECKER
    )


async def test_valid_producer_payloads_are_handled_and_nothing_is_emitted(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = IDS.new("mer")
    checked = 0
    for event_type, payload in SAMPLES.items():
        validator = _schema_for(event_type)
        assert validator is not None, event_type
        assert not list(validator.iter_errors(payload)), event_type
        event = h.event(event_type, {**payload, "future_field": {"x": 1}}, mid)
        assert not list(ENVELOPE.iter_errors(json.loads(event.to_json())))
        assert await h.deliver(event)
        checked += 1
    assert checked == len(SAMPLES) == len(HANDLERS) - 2  # the two webhook.* handlers: no schema yet
    async with db.admin.connect() as conn:
        assert (
            await conn.execute(select(func.count()).select_from(outbox_table))
        ).scalar_one() == 0
        assert (await conn.execute(select(func.count()).select_from(intents))).scalar_one() >= 7
