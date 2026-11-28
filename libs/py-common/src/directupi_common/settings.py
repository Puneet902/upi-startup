"""Base settings for every service. Config comes only from `DU_*` environment variables, and the
service refuses to start if a required secret is missing or weak (CLAUDE.md §5, docs/06 §3.4).
"""

import math
from collections import Counter
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
_MIN_DISTINCT_CHARS = 10
_MIN_ENTROPY_BITS_PER_CHAR = 3.0
_WEAK_MARKERS = (
    "changeme",
    "change_me",
    "password",
    "passwd",
    "secret",
    "example",
    "default",
    "placeholder",
    "dummy",
    "replace",
    "todo",
    "qwerty",
    "123456",
    "abcdef",
)


class SettingsError(RuntimeError):
    """Configuration is invalid; the service must not start."""


def _entropy_bits_per_char(value: str) -> float:
    counts = Counter(value)
    total = len(value)
    return -sum((n / total) * math.log2(n / total) for n in counts.values())


def check_secret_strength(secret: SecretStr) -> SecretStr:
    """Reject secrets that are short, low-entropy or look like placeholders. Never echoes it."""
    value = secret.get_secret_value()
    if len(value) < MIN_SECRET_LENGTH:
        raise ValueError(f"secret is too short (minimum {MIN_SECRET_LENGTH} characters)")
    lowered = value.lower()
    if any(marker in lowered for marker in _WEAK_MARKERS):
        raise ValueError("secret looks like a placeholder or default value")
    if (
        len(set(value)) < _MIN_DISTINCT_CHARS
        or _entropy_bits_per_char(value) < _MIN_ENTROPY_BITS_PER_CHAR
    ):
        raise ValueError("secret is not random enough")
    return secret


StrongSecret = Annotated[SecretStr, AfterValidator(check_secret_strength)]
"""Use for every secret field: `signing_key: StrongSecret`."""


class ServiceSettings(BaseSettings):
    """Subclass per service and add fields. Unknown `DU_*` keys and mutation are rejected."""

    model_config = SettingsConfigDict(env_prefix="DU_", extra="forbid", frozen=True)

    service_name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")]
    environment: Literal["local", "test", "dev", "staging", "prod"]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


def load_settings[T: ServiceSettings](cls: type[T]) -> T:
    """Build settings from the environment or raise SettingsError naming bad fields only."""
    try:
        return cls()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False, include_context=False)
        )
        raise SettingsError(f"Refusing to start, invalid configuration: {problems}") from None
