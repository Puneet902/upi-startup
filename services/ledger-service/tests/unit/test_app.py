import secrets
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.main import build_app
from app.settings import SERVICE_NAME, Settings
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import JWKS, make_settings

DSN = "postgresql+asyncpg://nobody@127.0.0.1:1/none"  # never connected to in unit tests
BASE: dict[str, Any] = {
    "service_name": SERVICE_NAME,
    "environment": "test",
    "s3_bucket": "anchors-test",
}
KEY_A = secrets.token_urlsafe(32)
KEY_B = secrets.token_urlsafe(32)


def test_every_route_has_a_policy() -> None:
    app = build_app(make_settings(DSN))
    assert_routes_have_policy(app)
    policies = route_policies(app)
    assert policies[("GET", "/verify")] == ["roles:finance,owner"]
    assert policies[("GET", "/ledger-entries")] == ["roles:finance,owner"]
    assert not [m for (m, _), _ in policies.items() if m not in ("GET", "HEAD")]  # read-only API


def test_settings_reject_non_asyncpg_url() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(
            **BASE,
            database_url=SecretStr("postgresql://x@y/z"),
            internal_jwks=SecretStr(JWKS),
        )


def test_settings_need_exactly_one_jwks_source() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        Settings(**BASE, database_url=SecretStr(DSN))
    with pytest.raises(ValidationError, match="exactly one"):
        Settings(
            **BASE,
            database_url=SecretStr(DSN),
            internal_jwks=SecretStr(JWKS),
            internal_jwks_url="https://identity.internal/.well-known/jwks.json",
        )


def test_settings_s3_keys_come_together_and_must_be_strong() -> None:
    common: dict[str, Any] = {
        "database_url": SecretStr(DSN),
        "internal_jwks": SecretStr(JWKS),
        **BASE,
    }
    with pytest.raises(ValidationError, match="both or neither"):
        Settings(**common, s3_access_key_id=SecretStr(KEY_A))
    with pytest.raises(ValidationError, match="too short"):
        Settings(
            **common, s3_access_key_id=SecretStr("short"), s3_secret_access_key=SecretStr(KEY_B)
        )
    ok = Settings(
        **common,
        s3_access_key_id=SecretStr(KEY_A),
        s3_secret_access_key=SecretStr(KEY_B),
    )
    assert ok.s3_region == "ap-south-1"
    assert KEY_A not in repr(ok) and KEY_B not in repr(ok)


def test_settings_require_a_bucket() -> None:
    with pytest.raises(ValidationError, match="s3_bucket"):
        Settings(
            service_name=SERVICE_NAME,
            environment="test",
            database_url=SecretStr(DSN),
            internal_jwks=SecretStr(JWKS),
        )
