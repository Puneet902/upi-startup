"""Pure rules: UTR normalisation, the strict callback schema, simulation scenarios. No I/O."""

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from directupi_common.clock import ensure_utc
from directupi_common.ids import is_valid_id

UTR_PATTERN = r"^[A-Z0-9]{6,35}$"  # contracts/events/credit.observed
TR_PATTERN = r"^DU[A-Z2-7]{12}$"
VPA_HASH_PATTERN = r"^[0-9a-f]{64}$"
SOURCE_EVENT_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
MAX_AMOUNT_PAISE = 1_000_000_000_000
SIM_PAYEE_MASKED = "tes***@simulator"  # what merchant-service's sandbox payee masks to
OTHER_PAYEE_VPA = "someone.else@okaxis"
PAYER_MASKED = "pay***@okaxis"
LATE_BY = timedelta(minutes=2)
AMOUNT_DELTA_PAISE = 100
SIM_ADAPTER: Literal["simulator"] = "simulator"


def normalise_utr(raw: str) -> str:
    """Strip all whitespace, uppercase. (12-digit RRN checking happens where an adapter needs it;
    the simulator issues 12 digits, the contract allows 6-35 alphanumerics.)"""
    return "".join(raw.split()).upper()


def _utr(value: str) -> str:
    utr = normalise_utr(value)
    if not re.fullmatch(UTR_PATTERN, utr, re.ASCII):
        raise ValueError("utr is not 6-35 letters/digits")
    return utr


def _merchant(value: str) -> str:
    if not is_valid_id(value, "mer"):
        raise ValueError("merchant_id must be a mer_ ID")
    return value


Utr = Annotated[str, AfterValidator(_utr)]
Masked = Annotated[str, Field(min_length=1, max_length=300)]


class CallbackBody(BaseModel):
    """What the simulator posts. Strict: unknown fields, floats and numeric strings are errors."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_event_id: Annotated[str, Field(pattern=SOURCE_EVENT_PATTERN)]
    merchant_id: Annotated[str, AfterValidator(_merchant)]
    livemode: Literal[False]  # the simulator never serves live mode
    utr: Utr
    amount_paise: Annotated[int, Field(ge=1, le=MAX_AMOUNT_PAISE)]
    payee_vpa_hash: Annotated[str, Field(pattern=VPA_HASH_PATTERN)]
    payee_vpa_masked: Masked
    payer_vpa_masked: Masked | None
    tr: Annotated[str, Field(pattern=TR_PATTERN)] | None
    # ISO-8601 string from JSON: the one field that is not strict.
    credited_at: Annotated[AwareDatetime, Field(strict=False), AfterValidator(ensure_utc)]


class LedgerBody(CallbackBody):
    """A provider-ledger row as a status lookup returns it (callbacks carry no status)."""

    status: Literal["success", "failed"] = "success"


class Scenario(StrEnum):
    PAID = "paid"
    PAID_WRONG_AMOUNT = "paid_wrong_amount"
    PAID_LATE = "paid_late"
    PAID_TWICE = "paid_twice"
    CALLBACK_LOST = "callback_lost"
    CALLBACK_FORGED = "callback_forged"
    ADAPTER_DOWN = "adapter_down"
    PAYEE_MISMATCH = "payee_mismatch"


@dataclass(frozen=True)
class OrderFacts:
    order_id: str
    tr: str
    payable_amount_paise: int
    payee_vpa_hash: str
    expires_at: datetime


@dataclass(frozen=True)
class PaymentPlan:
    """One row of the provider ledger the simulator is about to write."""

    amount_paise: int
    payee_vpa_hash: str
    payee_vpa_masked: str
    credited_at: datetime
    status: Literal["success", "failed"]
    callback: Literal["pending", "lost", "forged"]


def wrong_amount(payable: int) -> int:
    return (
        payable - AMOUNT_DELTA_PAISE
        if payable > AMOUNT_DELTA_PAISE
        else payable + AMOUNT_DELTA_PAISE
    )


def plan_payments(  # noqa: PLR0911 - one return per scenario
    scenario: Scenario, order: OrderFacts, *, now: datetime, other_payee_hash: str
) -> list[PaymentPlan]:
    """What the fake bank records for `scenario`. All amounts are integer paise."""
    right = PaymentPlan(
        amount_paise=order.payable_amount_paise,
        payee_vpa_hash=order.payee_vpa_hash,
        payee_vpa_masked=SIM_PAYEE_MASKED,
        credited_at=ensure_utc(now),
        status="success",
        callback="pending",
    )
    match scenario:
        case Scenario.PAID | Scenario.ADAPTER_DOWN:
            return [right]
        case Scenario.PAID_WRONG_AMOUNT:
            return [replace(right, amount_paise=wrong_amount(order.payable_amount_paise))]
        case Scenario.PAID_LATE:
            return [replace(right, credited_at=ensure_utc(order.expires_at) + LATE_BY)]
        case Scenario.PAID_TWICE:
            return [right, right]
        case Scenario.CALLBACK_LOST:
            return [replace(right, callback="lost")]
        case Scenario.CALLBACK_FORGED:
            # No real payment: the ledger records a failed row so lookups can never confirm it.
            return [replace(right, status="failed", callback="forged")]
        case Scenario.PAYEE_MISMATCH:
            return [
                replace(right, payee_vpa_hash=other_payee_hash, payee_vpa_masked="som***@okaxis")
            ]
