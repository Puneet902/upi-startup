"""Login throttling, session lifetime and one-time tokens (identity spec §3). Pure functions."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

# --- login throttling ---
LOCK_AFTER_FAILURES = 10
LOCK_DURATION = timedelta(minutes=15)
FAILURE_WINDOW = timedelta(minutes=15)
FREE_ATTEMPTS = 3  # then the account must wait 2^(n-3) s between attempts, capped
MAX_DELAY = timedelta(seconds=30)
IP_FAILURE_LIMIT = 50  # failed logins per IP per FAILURE_WINDOW, across all accounts


@dataclass(frozen=True, slots=True)
class Throttle:
    allowed: bool
    retry_after: int = 0  # seconds
    locked: bool = False


def check_login_allowed(
    now: datetime,
    *,
    locked_until: datetime | None,
    recent_failures: int,
    last_failure_at: datetime | None,
    ip_recent_failures: int,
) -> Throttle:
    if locked_until is not None and locked_until > now:
        return Throttle(False, int((locked_until - now).total_seconds()) + 1, locked=True)
    if ip_recent_failures >= IP_FAILURE_LIMIT:
        return Throttle(False, int(FAILURE_WINDOW.total_seconds()))
    if recent_failures >= FREE_ATTEMPTS and last_failure_at is not None:
        delay = min(timedelta(seconds=2 ** (recent_failures - FREE_ATTEMPTS)), MAX_DELAY)
        ready = last_failure_at + delay
        if ready > now:
            return Throttle(False, int((ready - now).total_seconds()) + 1)
    return Throttle(True)


def should_lock(recent_failures_including_this: int) -> bool:
    return recent_failures_including_this >= LOCK_AFTER_FAILURES


# --- sessions ---
SESSION_ABSOLUTE = timedelta(hours=12)
SESSION_IDLE = timedelta(minutes=30)
STEP_UP_WINDOW = timedelta(minutes=10)
CHALLENGE_TTL = timedelta(minutes=5)
CHALLENGE_MAX_ATTEMPTS = 5
SESSION_COOKIE = "__Host-du_session"
CSRF_COOKIE = "__Host-du_csrf"
CSRF_HEADER = "x-csrf-token"

_UA_FAMILIES = (
    ("edge", re.compile(r"\bEdg(e|A|iOS)?/")),
    ("opera", re.compile(r"\bOPR/")),
    ("samsung", re.compile(r"\bSamsungBrowser/")),
    ("chrome", re.compile(r"\b(Chrome|CriOS)/")),
    ("firefox", re.compile(r"\b(Firefox|FxiOS)/")),
    ("safari", re.compile(r"\bSafari/")),
)


def ua_family(user_agent: str | None) -> str:
    """Coarse browser family. Sessions are bound to it: a stolen cookie replayed from another
    browser family is rejected (identity spec §3)."""
    ua = user_agent or ""
    for name, pattern in _UA_FAMILIES:
        if pattern.search(ua):
            return name
    return "other"


def session_valid(
    now: datetime, *, expires_at: datetime, last_seen_at: datetime, revoked: bool
) -> bool:
    return not revoked and now < expires_at and now - last_seen_at < SESSION_IDLE


def has_recent_2fa(now: datetime, mfa_at: datetime | None) -> bool:
    return mfa_at is not None and now - mfa_at <= STEP_UP_WINDOW


# --- opaque tokens (sessions, challenges, email links, invites) ---
TOKEN_BYTES = 32
EMAIL_VERIFY_TTL = timedelta(hours=24)
PASSWORD_RESET_TTL = timedelta(minutes=30)
INVITE_TTL = timedelta(days=7)


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> str:
    """Tokens are 256-bit random, so an unsalted SHA-256 makes a stolen table useless."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(pepper: bytes, session_hash: str) -> str:
    """Double-submit token bound to the session: an attacker who can set cookies still can't forge
    it."""
    return hmac.new(pepper, f"csrf:{session_hash}".encode(), hashlib.sha256).hexdigest()


def lookup_hash(pepper: bytes, value: str) -> str:
    """Keyed hash for PII lookups (email, IP): equality search without storing the value."""
    return hmac.new(pepper, value.encode(), hashlib.sha256).hexdigest()


def normalise_email(email: str) -> str:
    return email.strip().casefold()
