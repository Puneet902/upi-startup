"""Inbound event payloads we consume. Tolerant of unknown fields (producers may add optional
ones), strict about the ones we use."""

from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from app.domain.rules import TR_PATTERN, VPA_HASH_PATTERN, Scenario
from directupi_common.clock import ensure_utc
from directupi_common.ids import is_valid_id


def _order_id(value: str) -> str:
    if not is_valid_id(value, "ord"):
        raise ValueError("must be an ord_ ID")
    return value


OrderId = Annotated[str, AfterValidator(_order_id)]
Moment = Annotated[AwareDatetime, Field(strict=False), AfterValidator(ensure_utc)]


class OrderSnapshot(BaseModel):
    """The part of every order.* snapshot (order spec §3) verification-service needs."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    order_id: OrderId
    tr: Annotated[str, Field(pattern=TR_PATTERN)]
    status: Annotated[str, Field(min_length=1, max_length=32)]
    payable_amount_paise: Annotated[int, Field(strict=True, ge=1)]
    payee_vpa_hash: Annotated[str, Field(pattern=VPA_HASH_PATTERN)]
    created_at: Moment
    expires_at: Moment


class SimulationRequested(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    order_id: OrderId
    scenario: Scenario


class UtrClaimed(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    order_id: OrderId
