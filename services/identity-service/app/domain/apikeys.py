"""API key format and storage rules (identity spec §3).

Format: `du_{test|live}_{sk|pk}_{key_id}_{secret}`, where key_id is a `key_` ULID and secret is 32
random bytes in base62 (43 chars). Only HMAC-SHA256(pepper, secret) is stored; lookup is by key_id
and the HMAC is compared in constant time.
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Literal

from directupi_common.ids import is_valid_id

Kind = Literal["sk", "pk"]
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
SECRET_BYTES = 32
SECRET_LEN = 43  # ceil(256 / log2(62))
_KEY_RE = re.compile(r"du_(test|live)_(sk|pk)_(key_[0-9A-Z]{26})_([0-9A-Za-z]{43})", re.ASCII)
MAX_KEY_LEN = 128

# Scopes carried in internal JWTs; edge-gateway maps routes to them (contracts/openapi, M2+).
SECRET_KEY_SCOPES: tuple[str, ...] = (
    "orders:read",
    "orders:write",
    "attention:read",
    "events:read",
    "simulations:write",
    "webhooks:read",
    "webhooks:write",
)
PUBLISHABLE_KEY_SCOPES: tuple[str, ...] = ("orders:status", "checkout:read")


@dataclass(frozen=True, slots=True)
class ParsedKey:
    livemode: bool
    kind: Kind
    key_id: str
    secret: str


def _base62(value: bytes) -> str:
    n = int.from_bytes(value, "big")
    out = []
    for _ in range(SECRET_LEN):
        n, rem = divmod(n, 62)
        out.append(_ALPHABET[rem])
    return "".join(reversed(out))


def new_secret() -> str:
    return _base62(secrets.token_bytes(SECRET_BYTES))


def format_key(livemode: bool, kind: Kind, key_id: str, secret: str) -> str:
    return f"du_{'live' if livemode else 'test'}_{kind}_{key_id}_{secret}"


def parse_key(raw: str) -> ParsedKey | None:
    """None for anything that isn't exactly a well-formed key (never raises on attacker input)."""
    if not isinstance(raw, str) or len(raw) > MAX_KEY_LEN:
        return None
    match = _KEY_RE.fullmatch(raw)
    if match is None or not is_valid_id(match.group(3), "key"):
        return None
    kind: Kind = "sk" if match.group(2) == "sk" else "pk"
    return ParsedKey(match.group(1) == "live", kind, match.group(3), match.group(4))


def secret_hmac(pepper: bytes, secret: str) -> str:
    return hmac.new(pepper, secret.encode(), hashlib.sha256).hexdigest()


def secret_matches(pepper: bytes, secret: str, stored_hmac: str) -> bool:
    return hmac.compare_digest(secret_hmac(pepper, secret), stored_hmac)


def default_scopes(kind: Kind) -> list[str]:
    return list(SECRET_KEY_SCOPES if kind == "sk" else PUBLISHABLE_KEY_SCOPES)


def validate_scopes(kind: Kind, requested: list[str] | None) -> list[str]:
    allowed = default_scopes(kind)
    if requested is None:
        return allowed
    unknown = [s for s in requested if s not in allowed]
    if unknown or not requested:
        raise ValueError("invalid scopes for this key kind")
    return sorted(set(requested))
