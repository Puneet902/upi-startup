"""Configuration from `DU_*` environment variables (CLAUDE.md §5)."""

import json
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "edge-gateway"


def _upstreams(value: SecretStr) -> SecretStr:
    try:
        parsed = json.loads(value.get_secret_value())
    except json.JSONDecodeError:
        raise ValueError("upstreams must be a JSON object of service name to base URL") from None
    if not isinstance(parsed, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.startswith(("http://", "https://"))
        for k, v in parsed.items()
    ):
        raise ValueError("upstreams must map service names to http(s) base URLs")
    return value


def _valid_origin(origin: str, environment: str) -> bool:
    """An exact origin: https, or http on a localhost name in local/test only. No wildcards."""
    try:
        parts = urlsplit(origin)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return False
    if origin != f"{parts.scheme}://{parts.netloc}" or "@" in parts.netloc or "*" in origin:
        return False
    if parts.scheme == "https":
        return bool(host)
    local = host == "localhost" or host.endswith(".localhost")
    return parts.scheme == "http" and local and environment in ("local", "test")


class Settings(ServiceSettings):
    # {"identity-service": "http://identity-service:8000", ...}; identity-service is required.
    upstreams: Annotated[SecretStr, AfterValidator(_upstreams)]
    edge_service_token: StrongSecret  # presented to identity-service /internal/*
    redis_url: SecretStr  # redis://:password@host:6379/0
    nats_url: str = "nats://127.0.0.1:4222"
    # How many proxies (ALB, Cloudflare) sit in front and append to X-Forwarded-For. 0 = use the
    # peer.
    trusted_proxy_hops: Annotated[int, Field(ge=0, le=3)] = 0
    otlp_endpoint: str | None = None
    # Exact origins of the hosted checkout page allowed to call public (token) routes cross-origin.
    checkout_origins: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _origins_valid(self) -> Self:
        for origin in self.checkout_origins:
            if not _valid_origin(origin, self.environment):
                raise ValueError(
                    "checkout_origins must be exact https origins (http only for localhost in "
                    "local/test)"
                )
        return self

    @model_validator(mode="after")
    def _identity_required(self) -> Self:
        if "identity-service" not in json.loads(self.upstreams.get_secret_value()):
            raise ValueError("upstreams must include identity-service")
        return self

    def upstream_map(self) -> dict[str, str]:
        parsed: dict[str, str] = json.loads(self.upstreams.get_secret_value())
        return {k: v.rstrip("/") for k, v in parsed.items()}
