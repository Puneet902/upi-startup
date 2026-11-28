"""Injectable time source. UTC everywhere; ISO-8601 with `Z` on the wire (CLAUDE.md §5)."""

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time, timezone-aware, in UTC."""
        ...


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return dt.astimezone(UTC)


def to_wire(dt: datetime) -> str:
    """2026-11-28T10:00:00Z, or with milliseconds (…00.123Z) when sub-second."""
    utc = ensure_utc(dt)
    if utc.microsecond == 0:
        return utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """Deterministic clock for tests. Only moves forward, and only when told to."""

    def __init__(self, start: datetime) -> None:
        self._now = ensure_utc(start)

    @classmethod
    def at(cls, iso: str) -> "FakeClock":
        return cls(datetime.fromisoformat(iso))

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta: float) -> None:
        step = timedelta(**delta)
        if step < timedelta(0):
            raise ValueError("FakeClock cannot go backwards")
        self._now += step
