"""Merchant rules (merchant spec §3): payee lifecycle, cooling period, settings bounds. Pure logic.

Payee lifecycle: `pending_verification` → `verified` → `active` → `retired` (replaced by another
active payee) or `removed`. At most one payee is active per merchant and mode; it is the only VPA
orders can use. In test mode verification is instant and there is no cooling period (no money
moves). In live mode verification needs a connected adapter (M6) and activation waits 24 hours from
the moment the payee was added, so a hijacked account cannot redirect money immediately.
"""

import re
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator

from directupi_common.vpa import VpaError, normalise_vpa

COOLING_PERIOD = timedelta(hours=24)
PLATFORM_AUTO_CAP_PAISE = 10_000_000  # ₹1,00,000 (matching spec)
PLATFORM_DEVICE_CAP_PAISE = 200_000  # ₹2,000
PLATFORM_MAX_ORDER_PAISE = 10_000_000  # raised per merchant only with risk approval (M5)
MAX_ALLOWED_DOMAINS = 20
TEST_PAYEE_HANDLE = "simulator"  # not a real PSP handle: a test QR can never be paid for real
_DOMAIN_RE = re.compile(
    r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.ASCII
)
_GSTIN_RE = r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"


class PayeeStatus(StrEnum):
    PENDING = "pending_verification"
    VERIFIED = "verified"
    ACTIVE = "active"
    RETIRED = "retired"
    REMOVED = "removed"


class MerchantStatus(StrEnum):
    PENDING_KYC = "pending_kyc"
    ACTIVE = "active"
    RESTRICTED = "restricted"
    SUSPENDED = "suspended"
    CLOSED = "closed"


def can_create_orders(status: str, livemode: bool) -> bool:
    """Status gating matrix (spec §3): only `active` merchants take live orders; test mode works
    from sign-up (T0, docs/09 §1) unless the merchant is suspended or closed."""
    if livemode:
        return status == MerchantStatus.ACTIVE
    return status in (MerchantStatus.PENDING_KYC, MerchantStatus.ACTIVE, MerchantStatus.RESTRICTED)


def initial_payee_status(livemode: bool) -> PayeeStatus:
    return PayeeStatus.PENDING if livemode else PayeeStatus.VERIFIED


def active_from(added_at: datetime, livemode: bool) -> datetime:
    return added_at + COOLING_PERIOD if livemode else added_at


class ActivationError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_activation(status: str, activatable_at: datetime, now: datetime) -> None:
    if status not in (PayeeStatus.VERIFIED, PayeeStatus.RETIRED):
        raise ActivationError("payee_not_verified")
    if now < activatable_at:
        raise ActivationError("payee_cooling_period")


def sandbox_payee_vpa(merchant_id: str) -> str:
    """The VPA a new merchant's test mode starts with: unique per merchant, unpayable for real."""
    return f"test.{merchant_id.removeprefix('mer_').lower()}@{TEST_PAYEE_HANDLE}"


def normalise_domain(raw: str) -> str:
    domain = raw.strip().lower().rstrip(".")
    if not _DOMAIN_RE.fullmatch(domain):
        raise ValueError(f"not a hostname: {raw!r}")
    return domain


Name = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]


class AddPayee(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vpa: Annotated[str, StringConstraints(max_length=255)]
    name: Name

    @field_validator("vpa")
    @classmethod
    def _vpa(cls, v: str) -> str:
        try:
            vpa = normalise_vpa(v)
        except VpaError as exc:
            raise ValueError(str(exc)) from None
        if vpa.endswith("@" + TEST_PAYEE_HANDLE):
            raise ValueError("reserved UPI handle")
        return vpa


class UpdateMerchant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: Name | None = None
    legal_name: Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)] | None = (
        None
    )
    mcc: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")] | None = None
    gstin: Annotated[str, StringConstraints(pattern=_GSTIN_RE)] | None = None
    support_email: (
        Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
        | None
    ) = None
    support_phone: Annotated[str, StringConstraints(pattern=r"^\+?[0-9]{8,15}$")] | None = None


class UpdateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_confirm_cap_paise: (
        Annotated[StrictInt, Field(ge=100, le=PLATFORM_AUTO_CAP_PAISE)] | None
    ) = None
    device_cap_paise: Annotated[StrictInt, Field(ge=0, le=PLATFORM_DEVICE_CAP_PAISE)] | None = None
    order_expiry_seconds: Annotated[StrictInt, Field(ge=120, le=86_400)] | None = None
    max_order_paise: Annotated[StrictInt, Field(ge=100, le=PLATFORM_MAX_ORDER_PAISE)] | None = None
    allowed_domains: Annotated[list[str], Field(max_length=MAX_ALLOWED_DOMAINS)] | None = None

    @field_validator("allowed_domains")
    @classmethod
    def _domains(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else sorted({normalise_domain(d) for d in v})
