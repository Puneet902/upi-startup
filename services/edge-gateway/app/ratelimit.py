"""Sliding-window rate limits (edge spec §2.4): per key and per IP, in Redis, with an in-memory
per-pod fallback at 50 % of the limit when Redis is unavailable.

The sliding window is the standard two-bucket approximation: the previous bucket's count is weighted
by how much of it still overlaps the window. Exact to within one window's rounding and cheap (two
INCRs).
"""

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from directupi_common.clock import Clock

log = logging.getLogger(__name__)

LIVE_PER_SECOND = 100
TEST_PER_SECOND = 25
UNAUTHENTICATED_PER_MINUTE = 10
FALLBACK_FACTOR = 0.5


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_after: int  # seconds until a request is likely to be allowed again


class RateLimiter:
    def __init__(self, store: Any, clock: Clock) -> None:  # noqa: ANN401 - Redis or fake
        self._store = store
        self._clock = clock
        self._local: dict[str, int] = defaultdict(int)

    def _buckets(self, key: str, window: int) -> tuple[str, str, float]:
        now = self._clock.now().timestamp()
        current = int(now // window)
        elapsed = (now % window) / window
        return f"rl:{key}:{window}:{current}", f"rl:{key}:{window}:{current - 1}", elapsed

    @staticmethod
    def _decide(count: float, limit: int, window: int, elapsed: float) -> Decision:
        allowed = count <= limit
        remaining = max(0, math.floor(limit - count))
        reset = max(1, math.ceil(window * (1 - elapsed))) if not allowed else 0
        return Decision(allowed, limit, remaining, reset)

    async def hit(self, key: str, *, limit: int, window: int) -> Decision:
        cur, prev, elapsed = self._buckets(key, window)
        if self._store is not None:
            try:
                pipe = self._store.pipeline(transaction=True)
                pipe.incr(cur)
                pipe.expire(cur, window * 2)
                pipe.get(prev)
                count_cur, _, count_prev = await pipe.execute()
                count = int(count_cur) + int(count_prev or 0) * (1 - elapsed)
                return self._decide(count, limit, window, elapsed)
            except Exception as exc:
                log.warning(
                    "rate limit store failed, using local limits",
                    extra={"error": type(exc).__name__},
                )
        # Per-pod fallback at half the limit (stricter, never looser), buckets pruned as they age
        # out.
        reduced = max(1, int(limit * FALLBACK_FACTOR))
        self._local[cur] += 1
        for stale in [
            k for k in self._local if k.startswith(f"rl:{key}:{window}:") and k not in (cur, prev)
        ]:
            del self._local[stale]
        count = self._local[cur] + self._local.get(prev, 0) * (1 - elapsed)
        return self._decide(count, reduced, window, elapsed)
