"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or weak (CLAUDE.md §5)."""

from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "order-service"
DOMAIN = "order"
_KEY_ID = r"^[A-Za-z0-9_-]{1,32}$"


def _asyncpg_url(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().startswith("postgresql+asyncpg://"):
        raise ValueError("database_url must be a postgresql+asyncpg:// URL")
    return value


class Settings(ServiceSettings):
    database_url: Annotated[SecretStr, AfterValidator(_asyncpg_url)]
    # identity-service public keys: a URL to its rotating /.well-known/jwks.json (deployments), or a
    # static JWKS document (tests). Exactly one is required.
    internal_jwks_url: str | None = None
    internal_jwks: SecretStr | None = None
    # Payee VPAs at rest (AES-GCM, AAD bound to the row). KMS-backed before live (docs/06 §3.3).
    field_key: StrongSecret
    field_key_id: Annotated[str, Field(pattern=_KEY_ID)] = "k1"
    # Decrypts the VPA inside payee.activated (shared only with merchant-service).
    payee_event_key: StrongSecret
    payee_event_key_id: Annotated[str, Field(pattern=_KEY_ID)] = "p1"
    # Where the hosted checkout lives; checkout URLs are `<base>/c/<token>`.
    checkout_base_url: str = "https://pay.directupi.in"
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        return self

    @model_validator(mode="after")
    def _checkout_base(self) -> Self:
        parts = urlsplit(self.checkout_base_url)
        local = self.environment in ("local", "test")
        scheme_ok = parts.scheme == "https" or (local and parts.scheme == "http")
        if (
            not scheme_ok
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or self.checkout_base_url.endswith("/")
        ):
            raise ValueError(
                "checkout_base_url must be an https URL without a trailing slash, query or "
                "credentials (http only in local/test)"
            )
        return self
