"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or weak (CLAUDE.md §5)."""

from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "ledger-service"
DOMAIN = "ledger"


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
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0
    # Anchor store (S3 Object Lock, COMPLIANCE mode). `s3_endpoint_url` points at MinIO locally. The
    # keys are optional so deployments can use the pod's IAM role; when set, both are required.
    s3_endpoint_url: str | None = None
    s3_bucket: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")]
    s3_region: str = "ap-south-1"
    s3_access_key_id: StrongSecret | None = None
    s3_secret_access_key: StrongSecret | None = None

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        return self

    @model_validator(mode="after")
    def _s3_keys_together(self) -> Self:
        if (self.s3_access_key_id is None) != (self.s3_secret_access_key is None):
            raise ValueError("set both or neither of s3_access_key_id and s3_secret_access_key")
        return self
