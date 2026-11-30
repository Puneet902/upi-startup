"""Events this service emits must match the shared envelope contract (contracts/events)."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from app.settings import DOMAIN, SERVICE_NAME
from directupi_common.events import new_event
from directupi_common.ids import RandomIdGenerator

REPO = Path(__file__).resolve().parents[4]
ENVELOPE = json.loads((REPO / "contracts" / "events" / "envelope.json").read_text("utf-8"))


def test_note_created_matches_envelope() -> None:
    event = new_event(
        f"{DOMAIN}.note_created",
        {"note_id": "nte_x"},
        producer=SERVICE_NAME,
        livemode=False,
        merchant_id=RandomIdGenerator().new("mer"),
        ids=RandomIdGenerator(),
    )
    Draft202012Validator(ENVELOPE).validate(json.loads(event.to_json()))
