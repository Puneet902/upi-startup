"""Every event ledger-service emits must match contracts/events (envelope + payload schema)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from app.jobs import anchor_chains, verify_all
from tests.helpers import IDS, Harness, make_event, order_event
from tests.integration.test_verify import tamper

EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {"ledger.anchor.created", "ledger.verification.failed"}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


@pytest.mark.integration
async def test_all_emitted_events_match_their_contracts(h: Harness) -> None:
    mid = IDS.new("mer")
    await h.deliver(order_event(mid))
    await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, mid))
    await anchor_chains(h.svc)
    await tamper(h, "ledger_entries", "UPDATE ledger_entries SET ref_id = 'x'")
    await tamper(h, "audit_log", "UPDATE audit_log SET ref_id = 'x'")
    await verify_all(h.svc)
    rows = await h.rows("SELECT event_type, payload FROM outbox")
    assert {r.event_type for r in rows} == EXPECTED
    assert len(rows) >= 3  # one anchor batch, two failed chains
    for row in rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        errors = list(
            _validator(row.event_type, envelope["schema_version"]).iter_errors(envelope["payload"])
        )
        assert not errors, (row.event_type, envelope["payload"], errors[0].message)


def test_emitted_contracts_exist_and_are_valid_schemas() -> None:
    for event_type in EXPECTED:
        assert _validator(event_type, 1)
