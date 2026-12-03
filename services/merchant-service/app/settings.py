"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or weak (CLAUDE.md §5)."""

from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "merchant-service"
DOMAIN = "merchant"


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
    # Payee VPAs at rest (AES-GCM, AAD bound to the payee id). KMS-backed before live (docs/06
    # §3.3).
    field_key: StrongSecret
    field_key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = "k1"
    # Keyed VPA hash shared with verification-service and matching (compare without the clear VPA).
    vpa_hash_key: StrongSecret
    # Encrypts the clear VPA inside payee.activated; shared only with order-service, which needs it
    # to build the UPI intent (docs/03 §2 orders.payee_vpa).
    payee_event_key: StrongSecret
    payee_event_key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = "p1"
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        return self
