import smtplib
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.adapters.directory import DirectoryError, HttpRecipientDirectory, Recipient
from app.adapters.mailer import MailError, SmtpMailer, build_message
from app.domain.render import Rendered
from tests.helpers import make_settings

DSN = "postgresql+asyncpg://nobody@127.0.0.1:1/none"
MID = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"
CONTENT = Rendered("Subject line", "plain", "<p>html</p>")


def _directory(handler: Any) -> HttpRecipientDirectory:
    client = httpx.AsyncClient(
        base_url="http://identity.test", transport=httpx.MockTransport(handler), timeout=3
    )
    return HttpRecipientDirectory("http://identity.test", "tok", client=client)


async def test_directory_parses_and_sends_the_token() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["token"] = request.headers["x-service-token"]
        seen["params"] = dict(request.url.params)
        return httpx.Response(
            200, json={"data": [{"user_id": "usr_1", "email": "a@example.com", "role": "owner"}]}
        )

    people = await _directory(handler).recipients(MID, ["owner", "admin"])
    assert people == [Recipient("usr_1", "a@example.com", "owner")]
    assert seen == {"token": "tok", "params": {"merchant_id": MID, "roles": "owner,admin"}}
    assert "example.com" not in repr(people[0])  # addresses never reach a log through repr


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(404),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"data": [{"user_id": "usr_1"}]}),
        httpx.Response(200, json={"nope": []}),
    ],
)
async def test_directory_failures_raise_directory_error(response: httpx.Response) -> None:
    with pytest.raises(DirectoryError):
        await _directory(lambda _r: response).recipients(MID, ["owner"])


async def test_directory_timeout_and_close() -> None:
    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    d = _directory(boom)
    with pytest.raises(DirectoryError):
        await d.recipients(MID, ["owner"])
    await d.aclose()


def test_message_headers() -> None:
    msg = build_message(
        "DirectUPI <no-reply@x.test>", "to@example.com", CONTENT, unsubscribe_url="https://u"
    )
    assert msg["Subject"] == "Subject line" and msg["List-Unsubscribe"] == "<https://u>"
    assert msg.get_body(("plain",)) is not None and msg.get_body(("html",)) is not None
    assert build_message("a@x.test", "to@example.com", CONTENT)["List-Unsubscribe"] is None
    with pytest.raises(ValueError, match="CR or LF|newline|linefeed"):
        build_message("a@x.test", "to@example.com\r\nBcc: evil@example.com", CONTENT)


class _FakeSmtp:
    log: ClassVar[list[str]] = []
    fail: ClassVar[bool] = False

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.log.append(f"connect {host}:{port}")

    def __enter__(self) -> "_FakeSmtp":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def starttls(self, context: object) -> None:
        self.log.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.log.append("login")

    def send_message(self, msg: object) -> None:
        if self.fail:
            raise smtplib.SMTPRecipientsRefused({})
        self.log.append("sent")


async def test_smtp_mailer_tls_login_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtplib, "SMTP", _FakeSmtp)
    _FakeSmtp.log, _FakeSmtp.fail = [], False
    mailer = SmtpMailer("smtp.test", 587, "a@x.test", starttls=True, username="u", password="p")
    await mailer.send("to@example.com", CONTENT)
    assert _FakeSmtp.log == ["connect smtp.test:587", "starttls", "login", "sent"]
    _FakeSmtp.log = []
    await SmtpMailer("127.0.0.1", 1025, "a@x.test").send("to@example.com", CONTENT)
    assert _FakeSmtp.log == ["connect 127.0.0.1:1025", "sent"]  # local mailpit: plain
    _FakeSmtp.fail = True
    with pytest.raises(MailError):
        await mailer.send("to@example.com", CONTENT)

    def refuse(*_: object, **__: object) -> None:
        raise ConnectionRefusedError

    monkeypatch.setattr(smtplib, "SMTP", refuse)
    with pytest.raises(MailError):
        await mailer.send("to@example.com", CONTENT)


def test_settings_guards(tmp_path: Path) -> None:
    make_settings(DSN)
    prod: dict[str, Any] = {
        "environment": "prod",
        "smtp_starttls": True,
        "smtp_username": "u",
        "smtp_password": SecretStr("p"),
        "unsubscribe_base_url": "https://notify.directupi.in",
    }
    make_settings(DSN, **prod)
    cases: list[tuple[dict[str, Any], str]] = [
        ({"smtp_starttls": False}, "smtp_starttls"),
        ({"smtp_username": None, "smtp_password": None}, "credentials"),
        ({"smtp_password": None}, "go together"),
        ({"unsubscribe_base_url": "http://x"}, "https"),
        ({"internal_jwks": None}, "exactly one"),
        ({"internal_jwks_url": "https://id/jwks"}, "exactly one"),
    ]
    for override, fragment in cases:
        with pytest.raises(ValidationError, match=fragment):
            make_settings(DSN, **{**prod, **override})
    with pytest.raises(ValidationError, match="asyncpg"):
        make_settings("postgresql://x@y/z")
    with pytest.raises(ValidationError):
        make_settings(DSN, unsubscribe_key=SecretStr("short"))
