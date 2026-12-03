"""Payloads we consume (contracts/events). Validated at the boundary (CLAUDE.md invariant 9);
unknown fields are tolerated so a producer may add optional ones, but every field we rely on must
be present and correctly typed. A payload that does not validate fails the handler (fail closed)."""

from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from directupi_common.clock import ensure_utc
from directupi_common.ids import is_valid_id

# ISO-8601 strings arrive from JSON, so datetimes are the one field type that is not strict.
Wire = Annotated[AwareDatetime, Field(strict=False), AfterValidator(ensure_utc)]
Paise = Annotated[int, Field(strict=True, ge=1)]
Flag = Annotated[bool, Field(strict=True)]
Text = Annotated[str, Field(strict=True, min_length=1, max_length=300)]
Utr = Annotated[str, Field(strict=True, pattern=r"^[A-Z0-9]{6,35}$")]


def _id(prefix: str) -> AfterValidator:
    def check(value: str) -> str:
        if not is_valid_id(value, prefix):
            raise ValueError(f"must be a {prefix}_ ID")
        return value

    return AfterValidator(check)


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class CreditObserved(_Payload):
    credit_id: Annotated[str, _id("crd")]
    connection_id: Text
    adapter: Text
    trust_tier: Literal["bank_verified", "provider_verified", "device_observed", "simulated"]
    utr: Utr
    amount_paise: Paise
    payee_vpa_hash: Text
    payee_vpa_masked: Text
    payer_vpa_masked: Annotated[str | None, Field(strict=True, max_length=300)]
    reference_tr: Annotated[str | None, Field(strict=True, max_length=64)]
    credited_at: Wire
    observed_at: Wire
    source_event_id: Text
    lookup_confirmed: Flag
    payee_mismatch: Flag
    conflict: Flag


class OrderSnapshot(_Payload):
    order_id: Annotated[str, _id("ord")]
    tr: Annotated[str, Field(strict=True, min_length=1, max_length=64)]
    status: Literal[
        "created",
        "awaiting_payment",
        "confirming",
        "paid",
        "expired",
        "cancelled",
        "needs_attention",
    ]
    amount_paise: Paise
    payable_amount_paise: Paise
    payee_vpa_hash: Text
    created_at: Wire
    expires_at: Wire
    reason: str | None = None  # order.needs_attention only


class SettingsUpdated(_Payload):
    auto_confirm_cap_paise: Paise
    device_cap_paise: Annotated[int, Field(strict=True, ge=0)]
    version: Annotated[int, Field(strict=True, ge=1)]


class UtrClaimed(_Payload):
    order_id: Annotated[str, _id("ord")]
    claim_id: Annotated[str, Field(strict=True, pattern=r"^clm_[0-7][0-9A-HJKMNP-TV-Z]{25}$")]
    utr: Utr


__all__ = [
    "CreditObserved",
    "OrderSnapshot",
    "SettingsUpdated",
    "UtrClaimed",
]
