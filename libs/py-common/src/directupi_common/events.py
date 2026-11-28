"""Event envelope (docs/01 §4). The JSON Schema twin of this model arrives with task M0.5.

Subjects are `<test|live>.<event_type>`, e.g. `live.order.paid`.
"""

from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from directupi_common.clock import Clock, SystemClock, ensure_utc
from directupi_common.ids import IdGenerator, is_valid_id

EVENT_TYPE_PATTERN = r"^[a-z][a-z_]*(\.[a-z][a-z_]*)+$"
SERVICE_NAME_PATTERN = r"^[a-z][a-z0-9-]{1,62}$"


def _check_id(prefix: str) -> AfterValidator:
    def check(value: str) -> str:
        if not is_valid_id(value, prefix):
            raise ValueError(f"must be a {prefix}_ ID")
        return value

    return AfterValidator(check)


class EventEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    event_id: Annotated[str, _check_id("evt")]
    event_type: Annotated[str, Field(pattern=EVENT_TYPE_PATTERN)]
    schema_version: Annotated[int, Field(ge=1)]
    # Not strict: arrives as an ISO-8601 string from JSON. Every other field stays strict (no
    # "false" -> False).
    occurred_at: Annotated[AwareDatetime, Field(strict=False), AfterValidator(ensure_utc)]
    producer: Annotated[str, Field(pattern=SERVICE_NAME_PATTERN)]
    merchant_id: Annotated[str, _check_id("mer")] | None
    livemode: bool
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any]

    @property
    def subject(self) -> str:
        return f"{'live' if self.livemode else 'test'}.{self.event_type}"

    def to_json(self) -> str:
        return self.model_dump_json()


def new_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    producer: str,
    livemode: bool,
    merchant_id: str | None,
    ids: IdGenerator,
    clock: Clock | None = None,
    correlation_id: str | None = None,
    causation_id: str | None = None,
    schema_version: int = 1,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=ids.new("evt"),
        event_type=event_type,
        schema_version=schema_version,
        occurred_at=(clock or SystemClock()).now(),
        producer=producer,
        merchant_id=merchant_id,
        livemode=livemode,
        correlation_id=correlation_id,
        causation_id=causation_id,
        payload=payload,
    )
