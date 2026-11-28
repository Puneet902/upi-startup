import pytest
from pydantic import SecretStr

from directupi_common.settings import (
    ServiceSettings,
    SettingsError,
    StrongSecret,
    check_secret_strength,
    load_settings,
)

GOOD = "q7Vx2pLr9Kd4Nw8Zs1Hf6Tj3Bm5Yc0Ge"  # 32 chars, high entropy; test-only value


class AppSettings(ServiceSettings):
    signing_key: StrongSecret


BASE_ENV = {"DU_SERVICE_NAME": "order-service", "DU_ENVIRONMENT": "local"}


def _env(monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    for k, v in {**BASE_ENV, **extra}.items():
        monkeypatch.setenv(k, v)


class TestSecretStrength:
    def test_accepts_strong(self) -> None:
        assert check_secret_strength(SecretStr(GOOD)).get_secret_value() == GOOD

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "short",
            "a" * 64,
            "abababababababababababababababab",
            "changeme-changeme-changeme-12345678",
            "my-super-secret-password-1234567890",
            "00000000000000000000000000000001",
            "q7Vx2pLr9Kd4Nw8Zs1Hf6Tj3Bm5Yc0G",  # 31 chars
            "example_example_example_example!",
        ],
    )
    def test_rejects_weak(self, value: str) -> None:
        with pytest.raises(ValueError, match="secret"):
            check_secret_strength(SecretStr(value))


class TestLoadSettings:
    def test_loads_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _env(monkeypatch, DU_SIGNING_KEY=GOOD)
        s = load_settings(AppSettings)
        assert s.service_name == "order-service"
        assert s.signing_key.get_secret_value() == GOOD
        assert GOOD not in repr(s)

    def test_missing_secret_refuses_to_start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _env(monkeypatch)
        monkeypatch.delenv("DU_SIGNING_KEY", raising=False)
        with pytest.raises(SettingsError, match="signing_key"):
            load_settings(AppSettings)

    def test_weak_secret_refuses_and_error_hides_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        weak = "changeme-changeme-changeme-12345678"
        _env(monkeypatch, DU_SIGNING_KEY=weak)
        with pytest.raises(SettingsError) as exc:
            load_settings(AppSettings)
        assert "signing_key" in str(exc.value)
        assert weak not in str(exc.value)
        assert exc.value.__cause__ is None
        assert exc.value.__suppress_context__

    def test_rejects_unknown_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _env(monkeypatch, DU_SIGNING_KEY=GOOD, DU_ENVIRONMENT="production")
        with pytest.raises(SettingsError, match="environment"):
            load_settings(AppSettings)

    def test_rejects_bad_service_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _env(monkeypatch, DU_SIGNING_KEY=GOOD, DU_SERVICE_NAME="Order Service!")
        with pytest.raises(SettingsError, match="service_name"):
            load_settings(AppSettings)

    def test_settings_are_frozen(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _env(monkeypatch, DU_SIGNING_KEY=GOOD)
        s = load_settings(AppSettings)
        with pytest.raises(ValueError, match="frozen"):
            s.service_name = "other"  # type: ignore[misc]
