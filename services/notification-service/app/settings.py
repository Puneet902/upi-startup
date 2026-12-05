"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing, weak or unsafe for the environment (CLAUDE.md §5)."""

from typing import Annotated, Self

from pydantic import AfterValidator, Field, SecretStr, model_validator

from directupi_common.settings import ServiceSettings, StrongSecret

SERVICE_NAME = "notification-service"
DOMAIN = "notification"
RELAXED_ENVIRONMENTS = frozenset({"local", "test"})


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
    # Who to notify: identity-service owns users and their emails (GET /internal/recipients).
    identity_internal_url: str = "http://identity-service:8000"
    # Shared secret for that endpoint only (identity's DU_NOTIFY_SERVICE_TOKEN).
    notify_service_token: StrongSecret
    # HMAC key for unsubscribe links (user id + category + expiry).
    unsubscribe_key: StrongSecret
    # Public base URL the unsubscribe link points at (`<base>/unsubscribe/<token>`).
    unsubscribe_base_url: str = "https://notify.directupi.in"
    smtp_host: str = "127.0.0.1"
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_from: str = "DirectUPI <no-reply@directupi.in>"
    # Plain SMTP (mailpit) is only for local/test; SES SMTP needs STARTTLS + credentials.
    smtp_starttls: bool = False
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0

    @model_validator(mode="after")
    def _guards(self) -> Self:
        if (self.internal_jwks_url is None) == (self.internal_jwks is None):
            raise ValueError("set exactly one of internal_jwks_url and internal_jwks")
        if (self.smtp_username is None) != (self.smtp_password is None):
            raise ValueError("smtp_username and smtp_password go together")
        if self.environment not in RELAXED_ENVIRONMENTS:
            if not self.smtp_starttls:
                raise ValueError("smtp_starttls is required outside local/test")
            if self.smtp_username is None:
                raise ValueError("smtp credentials are required outside local/test")
            if not self.unsubscribe_base_url.startswith("https://"):
                raise ValueError("unsubscribe_base_url must be https outside local/test")
        return self
