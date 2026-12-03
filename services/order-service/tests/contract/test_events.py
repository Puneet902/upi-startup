"""Every event order-service emits must match contracts/events (envelope + payload schema)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select, text

from app.jobs import run_expiry
from app.repo.tables import outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, VPA, Harness

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED = {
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
}


def _validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _confirmed(h: Harness, mid: str, order: dict[str, Any], utr: str) -> Any:
    return h.evt(
        "match.confirmed",
        {
            "match_id": IDS.new("mat"),
            "order_id": order["id"],
            "credit_id": IDS.new("crd"),
            "utr": utr,
            "amount_paise": order["payable_amount_paise"],
            "trust_tier": "provider_verified",
            "method": "reference",
            "payer_vpa_masked": "si***@ybl",
            "decided_by": "system",
        },
        mid,
    )


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    mid = await h.provision()
    # paid via confirming
    paid = await h.create_order(mid)
    async with db.admin.connect() as conn:
        tr: Any = (
            await conn.execute(text("SELECT tr FROM orders WHERE id=:i"), {"i": paid["id"]})
        ).scalar_one()
    await h.deliver(h.evt("credit.observed", {"lookup_confirmed": False, "reference_tr": tr}, mid))
    await h.deliver(_confirmed(h, mid, paid, "UTR100000001"))
    # cancelled, then paid anyway
    cancelled = await h.create_order(mid)
    await h.client().post(f"/orders/{cancelled['id']}/cancel", headers=h.headers(mid))
    await h.deliver(_confirmed(h, mid, cancelled, "UTR100000002"))
    # simulation and UTR claim on a live order
    live = await h.create_order(mid)
    c = h.client()
    token = h.token_of(live)
    await c.post(f"/checkout/{token}/simulate", json={"scenario": "paid"})
    await c.post(f"/checkout/{token}/utr-claims", json={"utr": "412345678901"})
    # expired, then paid late
    late = await h.create_order(mid)
    h.clock.advance(seconds=901)
    await run_expiry(h.svc, h.svc.sessions, h.clock)
    await h.deliver(_confirmed(h, mid, late, "UTR100000003"))

    async with db.admin.connect() as conn:
        rows = (await conn.execute(select(outbox_table.c.event_type, outbox_table.c.payload))).all()
    order_rows = [r for r in rows if r.event_type.startswith("order.")]
    assert {r.event_type for r in order_rows} == EXPECTED
    for row in order_rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        errors = list(
            _validator(row.event_type, envelope["schema_version"]).iter_errors(envelope["payload"])
        )
        assert not errors, (row.event_type, envelope["payload"], errors[0].message)
        assert VPA.split("@")[0] not in json.dumps(envelope)  # never the clear VPA
