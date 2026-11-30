"""Configuration from `DU_*` environment variables. The service refuses to start if anything
required is missing or invalid (CLAUDE.md §5)."""

from typing import Annotated

from pydantic import AfterValidator, Field, SecretStr

from directupi_common.settings import ServiceSettings

SERVICE_NAME = "{{ cookiecutter.service_name }}"
DOMAIN = "{{ cookiecutter.domain }}"


def _asyncpg_url(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().startswith("postgresql+asyncpg://"):
        raise ValueError("database_url must be a postgresql+asyncpg:// URL")
    return value


class Settings(ServiceSettings):
    database_url: Annotated[SecretStr, AfterValidator(_asyncpg_url)]
    # identity-service JWKS (public keys only), JSON. Fetched from /.well-known/jwks.json once M1.4
    # lands.
    internal_jwks: SecretStr
    nats_url: str = "nats://127.0.0.1:4222"
    otlp_endpoint: str | None = None
    trace_sample_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0
