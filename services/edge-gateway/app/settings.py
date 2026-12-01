"""Configuration from `DU_*` environment variables (CLAUDE.md §5)."""

import json
from typing import Annotated, Self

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

    @model_validator(mode="after")
    def _identity_required(self) -> Self:
        if "identity-service" not in json.loads(self.upstreams.get_secret_value()):
            raise ValueError("upstreams must include identity-service")
        return self

    def upstream_map(self) -> dict[str, str]:
        parsed: dict[str, str] = json.loads(self.upstreams.get_secret_value())
        return {k: v.rstrip("/") for k, v in parsed.items()}
