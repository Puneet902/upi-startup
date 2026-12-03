"""Simulator callback signatures. Header `DirectUPI-Sim-Signature: t=<unix>,v1=<hex>` where v1 =
HMAC-SHA256(secret, f"{t}.{raw_body}"). The signature is checked first (constant time); only then is
the timestamp window applied, so an unauthenticated caller learns nothing about staleness."""

import hashlib
import hmac
import re
from datetime import datetime
from typing import Literal

HEADER_NAME = "directupi-sim-signature"
TOLERANCE_SECONDS = 300
_HEADER_RE = re.compile(r"t=([0-9]{1,12}),v1=([0-9a-f]{64})", re.ASCII)
_MAX_HEADER_LEN = 128
RejectReason = Literal["bad_signature", "stale_timestamp", "malformed"]


class SignatureError(Exception):
    """The callback is not authentic. `reason` is one of the contract's rejection reasons."""

    def __init__(self, reason: RejectReason) -> None:
        super().__init__(reason)
        self.reason: RejectReason = reason


def _mac(secret: bytes, timestamp: int, raw_body: bytes) -> str:
    return hmac.new(secret, f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()


def sign(secret: bytes, timestamp: int, raw_body: bytes) -> str:
    return f"t={timestamp},v1={_mac(secret, timestamp, raw_body)}"


def verify(secret: bytes, header: str | None, raw_body: bytes, now: datetime) -> None:
    """Raise SignatureError unless `header` authenticates `raw_body` within the replay window."""
    if header is None or len(header) > _MAX_HEADER_LEN:
        raise SignatureError("bad_signature")
    match = _HEADER_RE.fullmatch(header)
    if match is None:
        raise SignatureError("bad_signature")
    timestamp = int(match.group(1))
    expected = _mac(secret, timestamp, raw_body).encode()
    if not hmac.compare_digest(expected, match.group(2).encode()):
        raise SignatureError("bad_signature")
    if abs(int(now.timestamp()) - timestamp) > TOLERANCE_SECONDS:
        raise SignatureError("stale_timestamp")
