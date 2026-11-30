import pytest
from pydantic import SecretStr, ValidationError

from app.domain.notes import NewNote, normalise_text
from app.main import build_app
from app.settings import SERVICE_NAME, Settings
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import JWKS, make_settings

DSN = "postgresql+asyncpg://nobody@127.0.0.1:1/none"  # never connected to in unit tests


def test_every_route_has_a_policy() -> None:
    app = build_app(make_settings(DSN))
    assert_routes_have_policy(app)
    policies = route_policies(app)
    assert policies[("POST", "/v1/notes")] == ["scopes:notes:write"]
    assert policies[("GET", "/v1/notes/{note_id}")] == ["scopes:notes:read"]


def test_settings_reject_non_asyncpg_url() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(
            service_name=SERVICE_NAME,
            environment="test",
            database_url=SecretStr("postgresql://x@y/z"),
            internal_jwks=SecretStr(JWKS),
        )


def test_settings_require_jwks() -> None:
    with pytest.raises(ValidationError, match="internal_jwks"):
        Settings(service_name=SERVICE_NAME, environment="test", database_url=SecretStr(DSN))


@pytest.mark.parametrize(("raw", "clean"), [("hi", "hi"), ("  a   b \n c ", "a b c")])
def test_normalise_text(raw: str, clean: str) -> None:
    assert normalise_text(raw) == clean


def test_normalise_rejects_blank() -> None:
    with pytest.raises(ValueError, match="empty"):
        normalise_text("   \n\t ")


@pytest.mark.parametrize(
    "payload", ['{"text": ""}', '{"text": 5}', '{"text": "x", "extra": 1}', "{}"]
)
def test_new_note_validation(payload: str) -> None:
    with pytest.raises(ValidationError):
        NewNote.model_validate_json(payload)
