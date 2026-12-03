"""Every event verification-service emits must match contracts/events (envelope + payload)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.repo.tables import outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness
from tests.support import new_merchant, simulate, tick

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {
    "credit.observed",
    "adapter.health.degraded",
    "adapter.health.recovered",
    "security.callback.rejected",
}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    for scenario in ("paid", "payee_mismatch", "callback_lost", "callback_forged", "adapter_down"):
        await simulate(h, mid, order, scenario)
    raw, headers = h.signed(h.callback_body(mid, amount_paise=1.5))
    assert (await h.post_callback(mid, raw, headers)).status_code == 400  # a "malformed" event
    for _ in range(4):
        await tick(h, 100)
    async with db.admin.connect() as conn:
        rows = (await conn.execute(select(outbox_table.c.event_type, outbox_table.c.payload))).all()
    assert {r.event_type for r in rows} == EXPECTED
    reasons = {r.payload["payload"]["reason"] for r in rows if r.event_type.startswith("security")}
    assert reasons == {"bad_signature", "malformed"}
    for row in rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        assert envelope["livemode"] is False and envelope["producer"] == "verification-service"
        errors = list(
            _validator(row.event_type, envelope["schema_version"]).iter_errors(envelope["payload"])
        )
        assert not errors, (row.event_type, envelope["payload"], errors[0].message)
    assert "someone.else" not in json.dumps([r.payload for r in rows])  # no clear VPAs
