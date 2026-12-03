"""Every event matching-service emits must match contracts/events (envelope + payload schema)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.repo.tables import outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness, mer, new_tr

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {"match.confirmed", "match.review_required", "match.review_resolved"}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    m = mer()
    o = await h.order(m)
    await h.credit(m, reference_tr=o["tr"])  # match.confirmed
    await h.credit(m, reference_tr=new_tr())  # waits, then:
    h.clock.advance(minutes=11)
    await h.retries()  # match.review_required
    [case] = await h.rows("SELECT id FROM attention_cases")
    r = await h.client().post(
        f"/attention/{case.id}/resolve",
        json={"decision": "reject", "note": "not ours"},
        headers=h.headers(m),
    )
    assert r.status_code == 200  # match.review_resolved
    paid = await h.order(m, status="needs_attention", kind="order.needs_attention", reason="x")
    c = await h.credit(m, reference_tr=paid["tr"], amount_paise=5)
    [cs] = await h.rows("SELECT id FROM attention_cases WHERE credit_id = :c", c=c["credit_id"])
    r = await h.client().post(
        f"/attention/{cs.id}/resolve",
        json={"decision": "confirm_to_order", "note": "ok"},
        headers=h.headers(m, user_id=IDS.new("usr")),
    )
    assert r.status_code == 200
    async with db.admin.connect() as conn:
        rows = (await conn.execute(select(outbox_table.c.event_type, outbox_table.c.payload))).all()
    assert {r.event_type for r in rows} == EXPECTED
    for row in rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        errors = list(
            _validator(row.event_type, envelope["schema_version"]).iter_errors(envelope["payload"])
        )
        assert not errors, (row.event_type, envelope["payload"], errors[0].message)
        assert "@" not in json.dumps(envelope["payload"]).replace("@icici", "").replace(
            "@okaxis", ""
        )
