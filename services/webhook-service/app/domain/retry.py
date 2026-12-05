"""Retry schedule (webhook spec §3): 1 m, 5 m, 30 m, 2 h, 6 h, 12 h, 24 h, each with ±10 % jitter;
after the last retry the delivery is `failed` (the DLQ state) and the merchant is alerted."""

from collections.abc import Callable
from datetime import timedelta

RETRY_DELAYS = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
    timedelta(hours=12),
    timedelta(hours=24),
)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1  # first try + one per delay
AUTO_DISABLE_AFTER = timedelta(days=3)
JITTER = 0.10

Rng = Callable[[], float]  # uniform in [0, 1)


def delay_after(attempts_made: int, rng: Rng) -> timedelta | None:
    """Wait before the next try after `attempts_made` failures, or None when retries are used up."""
    if not 1 <= attempts_made <= len(RETRY_DELAYS):
        return None
    factor = 1 - JITTER + 2 * JITTER * rng()
    return RETRY_DELAYS[attempts_made - 1] * factor
