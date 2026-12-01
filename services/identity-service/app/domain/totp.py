"""TOTP (RFC 6238, SHA-1, 6 digits, 30 s) with a ±1 step window and replay protection.

`verify` returns the matched time step; the caller stores it and passes it back as `last_used_step`,
so the same code (or an older one) can never be used twice.
"""

import base64
import hmac
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1
ISSUER = "DirectUPI"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret_b32: str) -> bytes:
    padded = secret_b32 + "=" * (-len(secret_b32) % 8)
    return base64.b32decode(padded, casefold=True)


def code_at(secret_b32: str, step: int) -> str:
    digest = hmac.new(_key(secret_b32), struct.pack(">Q", step), "sha1").digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def step_of(now: datetime) -> int:
    return int(now.timestamp()) // STEP_SECONDS


def verify(secret_b32: str, code: str, now: datetime, *, last_used_step: int | None) -> int | None:
    """The matched step, or None. Rejects codes at or before `last_used_step` (replay)."""
    if len(code) != DIGITS or not code.isdigit():
        return None
    current = step_of(now)
    matched: int | None = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        # Check every step (no early exit) so timing doesn't reveal which one matched.
        if hmac.compare_digest(code_at(secret_b32, step), code) and matched is None:
            matched = step
    if matched is None or (last_used_step is not None and matched <= last_used_step):
        return None
    return matched


def provisioning_uri(secret_b32: str, account_label: str) -> str:
    query = urlencode(
        {"secret": secret_b32, "issuer": ISSUER, "digits": DIGITS, "period": STEP_SECONDS}
    )
    return f"otpauth://totp/{quote(ISSUER)}:{quote(account_label)}?{query}"
