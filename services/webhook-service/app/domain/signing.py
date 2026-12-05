"""`DirectUPI-Signature: t=<unix>,v1=<hex>[,v1=<hex>]` (docs/04 §4).

`v1` = hex HMAC-SHA256(secret, f"{t}.{raw_body}"), keyed with the whole `whsec_...` string as
UTF-8. While a rolled secret is still valid every delivery carries one `v1` per secret (new first).
Shared vectors for the SDKs: contracts/webhooks/signature-vectors.json.
"""

import hashlib
import hmac
import secrets
from collections.abc import Sequence

# A public prefix, not a secret.
SECRET_PREFIX = "whsec_"  # noqa: S105  # nosec B105
TOLERANCE_SECONDS = 300


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)  # 32 random bytes


def sign(secret: str, timestamp: int, body: bytes) -> str:
    message = str(timestamp).encode() + b"." + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signature_header(secrets_new_first: Sequence[str], timestamp: int, body: bytes) -> str:
    if not secrets_new_first:
        raise ValueError("at least one signing secret is required")
    parts = [f"t={timestamp}", *(f"v1={sign(s, timestamp, body)}" for s in secrets_new_first)]
    return ",".join(parts)


def parse_header(header: str) -> tuple[int, list[str]] | None:
    timestamp: int | None = None
    signatures: list[str] = []
    for item in header.split(","):
        key, sep, value = item.strip().partition("=")
        if not sep:
            return None
        if key == "t" and value.isascii() and value.isdigit():
            timestamp = int(value)
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify(
    header: str,
    body: bytes,
    secrets_to_try: Sequence[str],
    *,
    now: int,
    tolerance: int = TOLERANCE_SECONDS,
) -> bool:
    """What an SDK does: any `v1` matching any secret, and |now - t| <= tolerance."""
    parsed = parse_header(header)
    if parsed is None:
        return False
    timestamp, signatures = parsed
    if abs(now - timestamp) > tolerance:
        return False
    ok = False
    for secret in secrets_to_try:
        expected = sign(secret, timestamp, body)
        for candidate in signatures:
            ok |= hmac.compare_digest(expected, candidate)
    return ok
