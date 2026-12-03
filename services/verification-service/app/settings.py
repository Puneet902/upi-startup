"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or weak (CLAUDE.md §5)."""

from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "verification-service"
DOMAIN = "verification"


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
    # raw_evidence.body_encrypted at rest (AES-GCM, AAD bound to the evidence id). KMS-backed
    # before live (docs/06 §3.3).
    field_key: StrongSecret
    field_key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = "k1"
    # Keyed VPA hash shared with merchant-service, order-service and matching.
    vpa_hash_key: StrongSecret
    # HMAC key the simulator signs its callbacks with (test mode only; never a real credential).
    simulator_secret: StrongSecret
    # Simulator timings: production-like defaults, overridable.
    sim_callback_delay_seconds: Annotated[int, Field(ge=0, le=3600)] = 2
    # At most 3 order lookups, offsets from the order's creation (docs/05 §2).
    lookup_schedule_seconds: Annotated[
        list[Annotated[int, Field(ge=1, le=86_400)]], Field(min_length=1, max_length=3)
    ] = [20, 90, 300]  # noqa: RUF012 - frozen settings, never mutated
    adapter_down_seconds: Annotated[int, Field(ge=1, le=86_400)] = 300
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        return self
