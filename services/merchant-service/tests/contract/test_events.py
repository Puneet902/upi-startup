"""Every event merchant-service emits must match contracts/events (envelope + payload schema)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.repo.tables import outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {
    "merchant.created",
    "merchant.updated",
    "merchant.settings.updated",
    "payee.added",
    "payee.activated",
    "payee.removed",
}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    mid = await h.signup()
    c = h.client()
    hdr = h.headers(mid)
    await c.patch("/merchant", json={"mcc": "8299"}, headers=hdr)
    await c.patch("/settings", json={"allowed_domains": ["shop.example"]}, headers=hdr)
    pid = (
        await c.post("/payees", json={"vpa": "sri.coaching@icici", "name": "Sri"}, headers=hdr)
    ).json()["id"]
    await c.post(f"/payees/{pid}/activate", headers=hdr)
    await c.delete(f"/payees/{pid}", headers=hdr)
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
        assert "sri.coaching" not in json.dumps(envelope)  # never the clear VPA
