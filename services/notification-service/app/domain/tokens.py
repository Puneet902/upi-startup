"""Signed unsubscribe tokens: `<payload>.<mac>`, payload = base64url(user_id|category|expiry).
HMAC-SHA256 under `unsubscribe_key`, compared in constant time. Only the switchable categories can
be unsubscribed; a token for `security` is never issued or accepted."""

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.render import SWITCHABLE

TOKEN_TTL = timedelta(days=30)
MAX_TOKEN_LEN = 512


class TokenError(ValueError):
    """Tampered, expired, malformed or for a category that cannot be unsubscribed."""


@dataclass(frozen=True)
class Unsubscribe:
    user_id: str
    category: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(key: bytes, payload: str) -> str:
    return _b64(hmac.new(key, b"unsubscribe-v1|" + payload.encode(), hashlib.sha256).digest())


def make_token(key: bytes, user_id: str, category: str, now: datetime) -> str:
    if category not in SWITCHABLE:
        raise TokenError("this category cannot be unsubscribed")
    if "|" in user_id:
        raise TokenError("invalid user id")
    expiry = int((now + TOKEN_TTL).timestamp())
    payload = _b64(f"{user_id}|{category}|{expiry}".encode())
    return f"{payload}.{_mac(key, payload)}"


def read_token(key: bytes, token: str, now: datetime) -> Unsubscribe:
    if len(token) > MAX_TOKEN_LEN or token.count(".") != 1:
        raise TokenError("malformed")
    payload, mac = token.split(".")
    if not hmac.compare_digest(mac.encode(), _mac(key, payload).encode()):
        raise TokenError("bad signature")
    try:
        user_id, category, expiry = _unb64(payload).decode().split("|")
        expires = int(expiry)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise TokenError("malformed") from None
    if now.timestamp() >= expires:
        raise TokenError("expired")
    if category not in SWITCHABLE:
        raise TokenError("this category cannot be unsubscribed")
    return Unsubscribe(user_id, category)
