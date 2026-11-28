"""Keeps `EventEnvelope` and `contracts/events/envelope.json` in step: same fields and verdicts."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from directupi_common.clock import FakeClock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import SequentialIdGenerator

REPO = Path(__file__).resolve().parents[4]
SCHEMA = json.loads((REPO / "contracts" / "events" / "envelope.json").read_text("utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
CLOCK = FakeClock(datetime(2026, 11, 28, 10, 0, tzinfo=UTC))


def _wire(**overrides: Any) -> dict[str, Any]:
    event = new_event(
        "order.paid",
        {"order_id": "ord_x"},
        producer="order-service",
        livemode=True,
        merchant_id="mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
        ids=SequentialIdGenerator(CLOCK),
        clock=CLOCK,
    )
    data: dict[str, Any] = json.loads(event.to_json())
    data.update(overrides)
    return data


def test_same_field_names() -> None:
    assert set(SCHEMA["properties"]) == set(EventEnvelope.model_fields)
    required = {n for n, f in EventEnvelope.model_fields.items() if f.is_required()}
    assert set(SCHEMA["required"]) == required


def test_valid_event_passes_both() -> None:
    data = _wire()
    VALIDATOR.validate(data)
    EventEnvelope.model_validate_json(json.dumps(data))
    VALIDATOR.validate(_wire(merchant_id=None))


@pytest.mark.parametrize(
    "overrides",
    [
        {"livemode": "true"},
        {"event_id": "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"},
        {"event_type": "OrderPaid"},
        {"schema_version": 0},
        {"producer": "Order Service"},
        {"merchant_id": "nope"},
        {"payload": []},
        {"surprise": 1},
    ],
)
def test_invalid_event_rejected_by_both(overrides: dict[str, Any]) -> None:
    data = _wire(**overrides)
    assert list(VALIDATOR.iter_errors(data)), "schema accepted it"
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate_json(json.dumps(data))
