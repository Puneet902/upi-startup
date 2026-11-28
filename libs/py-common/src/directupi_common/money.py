"""Money helpers. Money is always integer paise (CLAUDE.md invariant 3): never float, never Decimal.

Range limits (e.g. order min/max) belong to the owning service, not here.
"""

import re

_RUPEE_RE = re.compile(r"(0|[1-9][0-9]*)(?:\.([0-9]{1,2}))?", re.ASCII)
_MAX_RUPEE_STR_LEN = 20
_THOUSANDS = 3  # last group
_LAKH_GROUP = 2  # groups above thousands


class MoneyError(ValueError):
    """A value is not a valid amount of money."""


def require_paise(value: object, *, allow_zero: bool = False) -> int:
    """Return `value` if it is a positive int number of paise, else raise MoneyError.

    Floats, Decimals, strings and bools are rejected outright, even if they look whole.
    """
    if type(value) is not int:
        raise MoneyError(f"amount must be an integer number of paise, got {type(value).__name__}")
    if value < 0 or (value == 0 and not allow_zero):
        raise MoneyError(
            "amount must be greater than zero" if not allow_zero else "amount must not be negative"
        )
    return value


def paise_to_rupee_str(paise: int) -> str:
    """45007 -> "450.07". Used for the UPI intent `am` parameter and adapter payloads."""
    p = require_paise(paise)
    return f"{p // 100}.{p % 100:02d}"


def rupee_str_to_paise(text: str) -> int:
    """Parse a plain rupee string ("450", "450.7", "450.07") into paise without touching floats.

    Rejects signs, exponents, separators, whitespace, non-ASCII digits, >2 decimals, zero.
    """
    if not isinstance(text, str):
        raise MoneyError("rupee amount must be a string")
    if len(text) > _MAX_RUPEE_STR_LEN:
        raise MoneyError("rupee amount is too long")
    match = _RUPEE_RE.fullmatch(text)
    if match is None:
        raise MoneyError("rupee amount must look like 450 or 450.07")
    whole, frac = match.group(1), match.group(2) or ""
    paise = int(whole) * 100 + int(frac.ljust(2, "0"))
    return require_paise(paise)


def format_inr(paise: int) -> str:
    """45007 -> "₹450.07"; 10000000 -> "₹1,00,000.00" (Indian grouping)."""
    p = require_paise(paise)
    rupees, rem = divmod(p, 100)
    digits = str(rupees)
    if len(digits) > _THOUSANDS:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > _LAKH_GROUP:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join([*groups, tail])
    return f"₹{digits}.{rem:02d}"
