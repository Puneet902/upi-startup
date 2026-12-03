"""Order creation rules (order spec §2, §5): validation, our UPI reference, intent URLs and QR."""

import base64
import ipaddress
import re
import secrets
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

import segno
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator

from directupi_common.money import paise_to_rupee_str

MIN_PAISE = 100
DEFAULT_MAX_PAISE = 10_000_000  # ₹1 lakh default; the DB allows up to 50,000,000 (docs/03)
HARD_MAX_PAISE = 50_000_000
DEFAULT_EXPIRY = 900
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_UNRESERVED = "-_.~"  # percent-encode everything else in UPI parameters


class Customer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(max_length=100, strip_whitespace=True)] | None = None
    phone_last4: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")] | None = None


class CreateOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_paise: StrictInt
    currency: Literal["INR"] = "INR"
    reference: Annotated[
        str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    ]
    description: Annotated[str, StringConstraints(max_length=255)] | None = None
    customer: Customer | None = None
    expires_in_seconds: Annotated[int, Field(ge=120, le=86_400, strict=True)] = DEFAULT_EXPIRY
    metadata: dict[str, Annotated[str, StringConstraints(max_length=500)]] = Field(
        default_factory=dict
    )
    return_url: Annotated[str, StringConstraints(max_length=2000)] | None = None

    @field_validator("metadata")
    @classmethod
    def _metadata(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > 20 or any(not 0 < len(k) <= 40 for k in v):  # noqa: PLR2004
            raise ValueError("metadata: at most 20 keys of 1-40 characters")
        return v


class OrderRuleError(ValueError):
    def __init__(self, code: str, param: str, message: str) -> None:
        super().__init__(message)
        self.code, self.param = code, param


def check_amount(amount_paise: int, max_paise: int = DEFAULT_MAX_PAISE) -> None:
    upper = min(max_paise, HARD_MAX_PAISE)
    if not MIN_PAISE <= amount_paise <= upper:
        raise OrderRuleError(
            "amount_out_of_range",
            "amount_paise",
            f"amount_paise must be between {MIN_PAISE} and {upper}.",
        )


def check_return_url(url: str, allowed_domains: list[str]) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    ok = (
        parts.scheme == "https"
        and host
        and not parts.username
        and not parts.password
        and not _is_ip(host)
        and any(host == d or host.endswith("." + d) for d in allowed_domains)
    )
    if not ok:
        raise OrderRuleError(
            "return_url_not_allowed", "return_url", "return_url must be https on an allowed domain."
        )


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def new_tr() -> str:
    """Our UPI transaction reference: `DU` + 12 base32 characters (60 bits)."""
    return "DU" + "".join(secrets.choice(_B32) for _ in range(12))


def _enc(value: str) -> str:
    return quote(value, safe=_UNRESERVED)


def _note(text: str) -> str:
    cleaned = re.sub(r"[^\w .,/-]", "", text, flags=re.UNICODE).strip()
    return cleaned[:50]


def intent_params(
    *, vpa: str, payee_name: str, payable_paise: int, tr: str, note: str, mcc: str | None = None
) -> list[tuple[str, str]]:
    params = [
        ("pa", vpa),
        ("pn", payee_name[:50]),
        ("am", paise_to_rupee_str(payable_paise)),
        ("cu", "INR"),
        ("tr", tr),
        ("tn", _note(note) or tr),
    ]
    if mcc:
        params.append(("mc", mcc))
    return params


def intent_url(params: list[tuple[str, str]], scheme: str = "upi://pay") -> str:
    return scheme + "?" + "&".join(f"{k}={_enc(v)}" for k, v in params)


APP_SCHEMES = {
    "phonepe": "phonepe://pay",
    "gpay": "tez://upi/pay",
    "paytm": "paytmmp://pay",
}


def app_intents(params: list[tuple[str, str]]) -> dict[str, str]:
    return {app: intent_url(params, scheme) for app, scheme in APP_SCHEMES.items()}


def qr_svg(url: str) -> str:
    """The QR as a raw SVG element (API field `qr_svg`; merchants render it as an image)."""
    svg: str = segno.make(url, error="m").svg_inline(scale=4, border=2)
    return svg


def qr_svg_data_uri(url: str) -> str:
    """The QR as an SVG data URI, rendered with <img> (never injected as markup)."""
    return "data:image/svg+xml;base64," + base64.b64encode(qr_svg(url).encode()).decode()


def as_dict(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(exclude_none=True)


TEST_MODE_OK = frozenset({"pending_kyc", "active", "restricted"})
SUSPENDED = frozenset({"suspended", "closed"})


def merchant_block(status: str, livemode: bool) -> str | None:
    """Error code if a merchant in `status` may not create orders in this mode, else None. Test
    mode is open to every non-suspended merchant; live needs `active`. Unknown statuses are
    refused (fail closed)."""
    if status in SUSPENDED:
        return "merchant_suspended"
    if status == "active" or (not livemode and status in TEST_MODE_OK):
        return None
    return "merchant_not_live"
