"""Every event webhook-service emits must match contracts/events, and the inbound fixtures must
match the upstream contracts they claim to be."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.repo.tables import outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness, new_merchant, order_event

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {"webhook.delivery.failed", "webhook.endpoint.disabled"}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid, "https://hooks.merchant.example/webhook")
    h.servers.status["hooks.merchant.example"] = 500
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    for minutes in (1, 5, 30, 120, 360, 720, 1440):
        h.clock.advance(minutes=minutes)
        await h.pump()  # the last failure emits webhook.delivery.failed
    h.clock.advance(days=3)
    await h.deliver(order_event("order.expired", mid))
    await h.pump()  # three days of failures emit webhook.endpoint.disabled
    async with db.admin.connect() as conn:
        rows = (await conn.execute(select(outbox_table.c.event_type, outbox_table.c.payload))).all()
    assert {r.event_type for r in rows} == EXPECTED
    for row in rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        assert envelope["producer"] == "webhook-service"
        validator = _validator(row.event_type, envelope["schema_version"])
        errors = list(validator.iter_errors(envelope["payload"]))
        assert not errors, (row.event_type, envelope["payload"], errors[0].message)
        assert "hooks.merchant.example" not in json.dumps(envelope)
        assert "whsec_" not in json.dumps(envelope)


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
def test_inbound_fixtures_conform_to_the_upstream_contracts(event_type: str) -> None:
    event = order_event(event_type, new_merchant())
    assert not list(ENVELOPE.iter_errors(json.loads(event.to_json())))
    assert not list(_validator(event_type, 1).iter_errors(event.payload))
