"""Password policy, hashing and breached-password checks (identity spec §3).

- Argon2id m=64 MiB, t=3, p=1 in every real environment; tests may lower the cost but production
cannot (Settings refuses weaker parameters outside local/test). - Minimum 12 characters, maximum
128, no composition rules (NIST 800-63B). - Breached-password check: an offline k-anonymity range
dataset (Have I Been Pwned) in production, a small bundled list in local/test. If the configured
dataset can't be read the check fails closed.
"""

import hashlib
import hmac
import unicodedata
from importlib import resources
from pathlib import Path
from typing import Protocol

from argon2 import PasswordHasher as _Argon2
from argon2 import Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 12
MAX_LENGTH = 128
PROD_MEMORY_KIB = 64 * 1024
PROD_TIME_COST = 3
PROD_PARALLELISM = 1


class PasswordRejected(ValueError):
    """The new password is not acceptable. `reason` is safe to show the user."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class BreachChecker(Protocol):
    def is_breached(self, password: str) -> bool: ...


def normalise(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


class PasswordHasher:
    def __init__(
        self,
        *,
        memory_kib: int = PROD_MEMORY_KIB,
        time_cost: int = PROD_TIME_COST,
        parallelism: int = PROD_PARALLELISM,
    ) -> None:
        self._argon = _Argon2(
            time_cost=time_cost,
            memory_cost=memory_kib,
            parallelism=parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        # Verified against when the account doesn't exist, so timing doesn't reveal which emails
        # exist.
        self._dummy = self._argon.hash("directupi-timing-equaliser")

    def hash(self, password: str) -> str:
        return self._argon.hash(normalise(password))

    def verify(self, stored_hash: str | None, password: str) -> bool:
        try:
            return self._argon.verify(stored_hash or self._dummy, normalise(password)) and (
                stored_hash is not None
            )
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        return self._argon.check_needs_rehash(stored_hash)


def check_policy(password: str, breach: BreachChecker, *, email: str | None = None) -> None:
    pw = normalise(password)
    if len(pw) < MIN_LENGTH:
        raise PasswordRejected(f"Use at least {MIN_LENGTH} characters.")
    if len(pw) > MAX_LENGTH:
        raise PasswordRejected(f"Use at most {MAX_LENGTH} characters.")
    if email and pw.casefold() == email.casefold():
        raise PasswordRejected("Don't use your email address as your password.")
    if breach.is_breached(pw):
        raise PasswordRejected("This password appears in known data breaches. Choose another.")


def _sha1(password: str) -> str:
    return hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()


class BundledBreachList:
    """Small list of common passwords shipped with the service, for local and test environments."""

    def __init__(self) -> None:
        text = resources.files("app.domain").joinpath("common_passwords.txt").read_text("utf-8")
        self._hashes = frozenset(
            _sha1(normalise(line.strip())) for line in text.splitlines() if line.strip()
        )

    def is_breached(self, password: str) -> bool:
        return _sha1(normalise(password)) in self._hashes


class HibpRangeDirectory:
    """Offline HIBP Pwned Passwords in range format: `<dir>/<5 hex prefix>.txt` with `SUFFIX:COUNT`
    lines (as written by the official downloader). Only the file for the password's prefix is
    read."""

    def __init__(self, directory: Path) -> None:
        if not directory.is_dir() or not any(directory.glob("*.txt")):
            raise RuntimeError("breached-password dataset is missing or empty")
        self._dir = directory

    def is_breached(self, password: str) -> bool:
        digest = _sha1(normalise(password))
        path = self._dir / f"{digest[:5]}.txt"
        try:
            lines = path.read_text("ascii").splitlines()
        except FileNotFoundError:
            # A complete dataset has all 16^5 range files; a gap means the dataset is broken: fail
            # closed.
            raise RuntimeError("breached-password dataset is incomplete") from None
        suffix = digest[5:]
        return any(hmac.compare_digest(line.split(":", 1)[0].strip(), suffix) for line in lines)
