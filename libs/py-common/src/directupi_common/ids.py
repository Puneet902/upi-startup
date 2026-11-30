"""Prefixed ULIDs (`ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1`), generated server-side only (CLAUDE.md §5).

A ULID is 48 bits of Unix milliseconds + 80 random bits, Crockford base32, 26 chars, so IDs sort by
creation time. Prefixes are a closed list: adding one means adding it here and to the docs.
"""

import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Protocol

from directupi_common.clock import Clock, SystemClock

KNOWN_PREFIXES: frozenset[str] = frozenset(
    {"mer", "ord", "crd", "mat", "whk", "evt", "key", "req"},
)

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {c: i for i, c in enumerate(_ALPHABET)}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_MS = (1 << 48) - 1
_ID_RE = re.compile(r"([a-z]{2,8})_([0-7][0-9A-HJKMNP-TV-Z]{25})", re.ASCII)


class IdError(ValueError):
    pass


class IdGenerator(Protocol):
    def new(self, prefix: str) -> str: ...


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        value, rem = divmod(value, 32)
        out.append(_ALPHABET[rem])
    return "".join(reversed(out))


def _ulid(ms: int, randomness: int) -> str:
    if not 0 <= ms <= _MAX_MS:
        raise IdError("timestamp out of ULID range")
    return _encode(ms, 10) + _encode(randomness, 16)


def _millis(clock: Clock) -> int:
    return (clock.now() - _EPOCH) // timedelta(milliseconds=1)


_PREFIX_RE = re.compile(r"[a-z]{2,8}", re.ASCII)


def _allowed(extra: frozenset[str]) -> frozenset[str]:
    bad = [p for p in extra if not _PREFIX_RE.fullmatch(p)]
    if bad:
        raise IdError(f"invalid ID prefixes {bad}")
    return KNOWN_PREFIXES | extra


def _check_prefix(prefix: str, allowed: frozenset[str] = KNOWN_PREFIXES) -> None:
    if prefix not in allowed:
        raise IdError(f"unknown ID prefix {prefix!r}; add it to KNOWN_PREFIXES with a doc update")


class RandomIdGenerator:
    """`extra_prefixes` lets a service add prefixes for objects only it owns (documented in its
    spec)."""

    def __init__(
        self, clock: Clock | None = None, *, extra_prefixes: frozenset[str] = frozenset()
    ) -> None:
        self._clock = clock or SystemClock()
        self._allowed = _allowed(extra_prefixes)

    def new(self, prefix: str) -> str:
        _check_prefix(prefix, self._allowed)
        return f"{prefix}_{_ulid(_millis(self._clock), secrets.randbits(80))}"


class SequentialIdGenerator:
    """Deterministic IDs for tests: the random part is a counter."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._counter = 0

    def new(self, prefix: str) -> str:
        _check_prefix(prefix)
        self._counter += 1
        return f"{prefix}_{_ulid(_millis(self._clock), self._counter)}"


def is_valid_id(
    value: str, prefix: str | None = None, *, extra_prefixes: frozenset[str] = frozenset()
) -> bool:
    match = _ID_RE.fullmatch(value)
    if match is None or match.group(1) not in KNOWN_PREFIXES | extra_prefixes:
        return False
    return prefix is None or match.group(1) == prefix


def ulid_timestamp(value: str) -> datetime:
    """Creation time embedded in a prefixed ULID (millisecond precision)."""
    if not is_valid_id(value):
        raise IdError("not a valid prefixed ULID")
    ms = 0
    for char in value.split("_", 1)[1][:10]:
        ms = ms * 32 + _DECODE[char]
    return _EPOCH + timedelta(milliseconds=ms)
