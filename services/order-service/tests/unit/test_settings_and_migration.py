import importlib.util
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.domain import orders as rules
from app.domain.states import ALLOWED
from tests.helpers import JWKS, make_settings

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0001_initial.py"


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("m0001", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sql_transition_table_equals_allowed() -> None:
    sql = set(_migration().TRANSITIONS)
    domain = {(frm.value, to.value) for frm, tos in ALLOWED.items() for to in tos}
    assert sql == domain


def test_trigger_function_embeds_every_pair() -> None:
    function = _migration()._transition_trigger()[0]
    assert function.count("('") == len(_migration().TRANSITIONS)
    assert "paid" not in {a for a, _ in _migration().TRANSITIONS}  # paid is terminal


@pytest.mark.parametrize(
    "url",
    ["https://pay.example.com", "https://pay.example.com/pay", "http://localhost:3000"],
)
def test_good_checkout_base(url: str) -> None:
    assert make_settings("postgresql+asyncpg://x", checkout_base_url=url).checkout_base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://x.example",
        "https://pay.example.com/",
        "https://u:p@pay.example.com",
        "https://x/?q=1",
        "pay.example.com",
        "https:///x",
    ],
)
def test_bad_checkout_base(url: str) -> None:
    with pytest.raises(ValidationError):
        make_settings("postgresql+asyncpg://x", checkout_base_url=url)


def test_http_checkout_base_refused_outside_local_and_test() -> None:
    with pytest.raises(ValidationError):
        make_settings(
            "postgresql+asyncpg://x", environment="prod", checkout_base_url="http://pay.example.com"
        )


def test_exactly_one_jwks_source() -> None:
    with pytest.raises(ValidationError):
        make_settings("postgresql+asyncpg://x", internal_jwks=None)
    with pytest.raises(ValidationError):
        make_settings(
            "postgresql+asyncpg://x", internal_jwks_url="https://identity/.well-known/jwks.json"
        )
    ok = make_settings(
        "postgresql+asyncpg://x",
        internal_jwks=None,
        internal_jwks_url="https://identity/.well-known/jwks.json",
    )
    assert ok.internal_jwks is None
    assert SecretStr(JWKS)


def test_database_url_must_be_asyncpg() -> None:
    with pytest.raises(ValidationError):
        make_settings("postgresql://x")


@pytest.mark.parametrize(
    ("status", "live", "expected"),
    [
        ("active", True, None),
        ("active", False, None),
        ("pending_kyc", False, None),
        ("restricted", False, None),
        ("pending_kyc", True, "merchant_not_live"),
        ("restricted", True, "merchant_not_live"),
        ("suspended", False, "merchant_suspended"),
        ("closed", True, "merchant_suspended"),
        ("???", False, "merchant_not_live"),
    ],
)
def test_merchant_block(status: str, live: bool, expected: str | None) -> None:
    assert rules.merchant_block(status, live) == expected
