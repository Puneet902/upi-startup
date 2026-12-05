import smtplib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.adapters.email import MemoryEmailSender, SmtpEmailSender, Template, render
from app.domain import passkeys
from tests.helpers import make_settings

DSN = "postgresql+asyncpg://nobody@127.0.0.1:1/none"


def test_test_settings_load() -> None:
    s = make_settings(DSN)
    assert s.argon2_memory_kib == 1024  # lowered only because environment is "test"


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"argon2_memory_kib": 1024}, "argon2"),
        ({"breached_passwords_dir": None}, "breached_passwords_dir"),
        ({"dashboard_origin": "http://dashboard.example"}, "https"),
    ],
)
def test_production_guards(tmp_path: Path, overrides: dict[str, Any], fragment: str) -> None:
    base: dict[str, Any] = {
        "environment": "prod",
        "argon2_memory_kib": 65536,
        "argon2_time_cost": 3,
        "breached_passwords_dir": tmp_path,
        "dashboard_origin": "https://dashboard.directupi.in",
    }
    make_settings(DSN, **base)  # the good baseline is accepted
    with pytest.raises(ValidationError, match=fragment):
        make_settings(DSN, **{**base, **overrides})


def test_previous_field_key_needs_its_id() -> None:
    from pydantic import SecretStr

    with pytest.raises(ValidationError, match="go together"):
        make_settings(DSN, field_key_previous=SecretStr("Zr8Kq1Wm4Xt7Lp2Vn9Hc5Fj3Bd6Gs0Ya"))


def test_database_url_must_be_asyncpg() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        make_settings("postgresql://x@y/z")


def test_templates_render_and_never_need_secrets_in_events() -> None:
    for template in Template:
        params = {"link": "https://d/x#token=t", "merchant": "M", "role": "viewer", "change": "c"}
        subject, body = render(template, params)
        assert subject and body
    assert "#token=t" in render(Template.VERIFY_EMAIL, {"link": "https://d/x#token=t"})[1]


async def test_memory_sender() -> None:
    sender = MemoryEmailSender()
    await sender.send("a@example.com", Template.PASSWORD_CHANGED, {})
    assert sender.outbox[0].to == "a@example.com"


async def test_smtp_sender_swallows_delivery_errors(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise ConnectionRefusedError

    monkeypatch.setattr(smtplib, "SMTP", refuse)
    await SmtpEmailSender("127.0.0.1", 1, "x@y").send(
        "a@example.com", Template.VERIFY_EMAIL, {"link": "L"}
    )
    assert "email delivery failed" in caplog.text
    assert "a@example.com" not in caplog.text


async def test_smtp_sender_sends(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    class FakeSMTP:
        def __init__(self, *_: Any, **__: Any) -> None:
            pass

        def __enter__(self) -> "FakeSMTP":
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def send_message(self, msg: Any) -> None:
            sent.append(msg)

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    await SmtpEmailSender("h", 25, "DirectUPI <n@d>").send(
        "a@example.com", Template.VERIFY_EMAIL, {"link": "L"}
    )
    assert sent[0]["To"] == "a@example.com"


def test_passkey_errors_are_wrapped() -> None:
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_registration({}, challenge=b"x", rp_id="d", origin="https://d")
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_authentication(
            {}, challenge=b"x", rp_id="d", origin="https://d", public_key=b"k", sign_count=0
        )
    assert passkeys.credential_id_of({"id": "abc"}) == "abc"
    assert passkeys.credential_id_of({"id": 5}) is None


def test_edge_and_notify_tokens_must_differ() -> None:
    from pydantic import SecretStr

    same = SecretStr("Zr8Kq1Wm4Xt7Lp2Vn9Hc5Fj3Bd6Gs0Ya")
    with pytest.raises(ValidationError, match="must differ"):
        make_settings(DSN, edge_service_token=same, notify_service_token=same)
