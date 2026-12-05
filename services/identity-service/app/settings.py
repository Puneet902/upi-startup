"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing, weak or unsafe for the environment (CLAUDE.md §5)."""

from pathlib import Path
from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from app.domain.passwords import PROD_MEMORY_KIB, PROD_PARALLELISM, PROD_TIME_COST
from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "identity-service"
DOMAIN = "identity"
RELAXED_ENVIRONMENTS = frozenset({"local", "test"})


def _asyncpg_url(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().startswith("postgresql+asyncpg://"):
        raise ValueError("database_url must be a postgresql+asyncpg:// URL")
    return value


class Settings(ServiceSettings):
    database_url: Annotated[SecretStr, AfterValidator(_asyncpg_url)]
    # Keyed hashes for email/IP lookups and for API-key secrets (separate peppers, never logged).
    lookup_pepper: StrongSecret
    api_key_pepper: StrongSecret
    # Field encryption (emails, TOTP secrets, JWT signing keys). KMS-backed before live (docs/06
    # §3.3).
    field_key: StrongSecret
    field_key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")] = "k1"
    field_key_previous: StrongSecret | None = None
    field_key_previous_id: str | None = None
    # Shared secret edge-gateway presents on /internal/* until Linkerd authorization policies exist
    # (M7).
    edge_service_token: StrongSecret
    # Separate shared secret for notification-service's `/internal/recipients` (least privilege: it
    # cannot call edge routes and the edge token cannot read recipients).
    notify_service_token: StrongSecret
    dashboard_origin: str = "https://dashboard.directupi.in"
    webauthn_rp_id: str = "directupi.in"
    nats_url: str = "nats://127.0.0.1:4222"
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1025
    email_from: str = "DirectUPI <no-reply@directupi.in>"
    breached_passwords_dir: Path | None = None
    argon2_memory_kib: int = PROD_MEMORY_KIB
    argon2_time_cost: int = PROD_TIME_COST
    argon2_parallelism: int = PROD_PARALLELISM
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _environment_guards(self) -> Self:
        if (
            self.edge_service_token.get_secret_value()
            == self.notify_service_token.get_secret_value()
        ):
            raise ValueError("edge_service_token and notify_service_token must differ")
        if self.environment not in RELAXED_ENVIRONMENTS:
            if (self.argon2_memory_kib, self.argon2_time_cost, self.argon2_parallelism) != (
                PROD_MEMORY_KIB,
                PROD_TIME_COST,
                PROD_PARALLELISM,
            ):
                raise ValueError("argon2 parameters can only be lowered in local/test")
            if self.breached_passwords_dir is None:
                raise ValueError("breached_passwords_dir is required outside local/test")
            if not self.dashboard_origin.startswith("https://"):
                raise ValueError("dashboard_origin must be https outside local/test")
        if (self.field_key_previous is None) != (self.field_key_previous_id is None):
            raise ValueError("field_key_previous and field_key_previous_id go together")
        return self
