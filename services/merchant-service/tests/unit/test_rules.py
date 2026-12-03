from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.domain import rules
from app.domain.rules import MerchantStatus as M
from app.domain.rules import PayeeStatus as P

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("status", "test_ok", "live_ok"),
    [
        (M.PENDING_KYC, True, False),
        (M.ACTIVE, True, True),
        (M.RESTRICTED, True, False),
        (M.SUSPENDED, False, False),
        (M.CLOSED, False, False),
    ],
)
def test_status_gating_matrix(status: M, test_ok: bool, live_ok: bool) -> None:
    assert rules.can_create_orders(status, livemode=False) is test_ok
    assert rules.can_create_orders(status, livemode=True) is live_ok


def test_cooling_only_in_live_mode() -> None:
    assert rules.active_from(NOW, livemode=False) == NOW
    assert rules.active_from(NOW, livemode=True) == NOW + timedelta(hours=24)
    assert rules.initial_payee_status(False) == P.VERIFIED
    assert rules.initial_payee_status(True) == P.PENDING


@pytest.mark.parametrize(
    ("status", "at", "code"),
    [
        (P.PENDING, NOW, "payee_not_verified"),
        (P.REMOVED, NOW, "payee_not_verified"),
        (P.VERIFIED, NOW + timedelta(seconds=1), "payee_cooling_period"),
        (P.VERIFIED, NOW, None),
        (P.RETIRED, NOW - timedelta(days=3), None),
    ],
)
def test_activation_rules(status: P, at: datetime, code: str | None) -> None:
    if code is None:
        rules.check_activation(status, at, NOW)
    else:
        with pytest.raises(rules.ActivationError) as exc:
            rules.check_activation(status, at, NOW)
        assert exc.value.code == code


def test_test_payee_is_unpayable_and_unique() -> None:
    a = rules.sandbox_payee_vpa("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1")
    b = rules.sandbox_payee_vpa("mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T2")
    assert a != b and a.endswith("@simulator")
    with pytest.raises(ValidationError):
        rules.AddPayee(vpa=a, name="x")


@pytest.mark.parametrize(
    ("raw", "ok"),
    [
        ("shop.example", True),
        ("Pay.Shop.Example.", True),
        ("localhost", False),
        ("https://a.com", False),
        ("a..com", False),
        ("-a.com", False),
        ("127.0.0.1", False),
    ],
)
def test_domains(raw: str, ok: bool) -> None:
    if ok:
        assert rules.normalise_domain(raw) == raw.lower().rstrip(".")
    else:
        with pytest.raises(ValueError):
            rules.normalise_domain(raw)


def test_settings_strict_ints() -> None:
    with pytest.raises(ValidationError):
        rules.UpdateSettings.model_validate({"device_cap_paise": 1.5})
    assert rules.UpdateSettings(allowed_domains=["b.com", "a.com", "A.com"]).allowed_domains == [
        "a.com",
        "b.com",
    ]


def test_settings_need_exactly_one_key_source() -> None:
    import secrets

    from app.settings import Settings

    base: dict[str, object] = {
        "service_name": "merchant-service",
        "environment": "test",
        "database_url": "postgresql+asyncpg://u@h/d",
        "field_key": secrets.token_urlsafe(32),
        "vpa_hash_key": secrets.token_urlsafe(32),
        "payee_event_key": secrets.token_urlsafe(32),
    }
    with pytest.raises(ValidationError):
        Settings.model_validate(base)
    with pytest.raises(ValidationError):
        Settings.model_validate(
            {**base, "internal_jwks": "{}", "internal_jwks_url": "http://identity/j"}
        )
    ok = Settings.model_validate(
        {**base, "internal_jwks_url": "http://identity-api:8000/.well-known/jwks.json"}
    )
    assert ok.internal_jwks is None
