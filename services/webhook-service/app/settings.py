"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or weak (CLAUDE.md §5)."""

import re
from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "webhook-service"
DOMAIN = "webhook"
_HOST_RE = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", re.ASCII)


def _asyncpg_url(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().startswith("postgresql+asyncpg://"):
        raise ValueError("database_url must be a postgresql+asyncpg:// URL")
    return value


def _hostnames(values: list[str]) -> list[str]:
    for host in values:
        if not _HOST_RE.fullmatch(host):
            raise ValueError("webhook_allow_private_hosts holds exact lowercase hostnames only")
    return values


class Settings(ServiceSettings):
    database_url: Annotated[SecretStr, AfterValidator(_asyncpg_url)]
    # identity-service public keys: a URL to its rotating /.well-known/jwks.json (deployments), or a
    # static JWKS document (tests). Exactly one is required.
    internal_jwks_url: str | None = None
    internal_jwks: SecretStr | None = None
    # Webhook signing secrets at rest (AES-GCM, AAD bound to the endpoint id). KMS-backed before
    # live (docs/06 §3.3).
    field_key: StrongSecret
    field_key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = "k1"
    # Local/test only: exact hostnames that may resolve to private addresses and may use plain
    # http (the e2e sample merchant app). Refused in every other environment.
    webhook_allow_private_hosts: Annotated[list[str], AfterValidator(_hostnames)] = Field(
        default_factory=list
    )
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        return self

    @model_validator(mode="after")
    def _private_hosts_only_locally(self) -> Self:
        if self.webhook_allow_private_hosts and self.environment not in ("local", "test"):
            raise ValueError("webhook_allow_private_hosts is only allowed in local/test")
        return self
