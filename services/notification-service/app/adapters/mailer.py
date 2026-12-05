"""Outbound email over SMTP (mailpit locally, SES SMTP with STARTTLS + credentials elsewhere).
`smtplib` is blocking, so it runs in a thread. Tests use `MemoryMailer`."""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate
from typing import Protocol

from app.domain.render import Rendered

SMTP_TIMEOUT_SECONDS = 15.0


class MailError(Exception):
    """The mail server refused or did not answer; the notification is retried."""


class Mailer(Protocol):
    async def send(
        self, to: str, content: Rendered, *, unsubscribe_url: str | None = None
    ) -> None: ...


def build_message(
    sender: str, to: str, content: Rendered, *, unsubscribe_url: str | None = None
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to  # EmailMessage refuses CR/LF in headers
    msg["Subject"] = content.subject
    msg["Date"] = formatdate(localtime=False)
    if unsubscribe_url is not None:
        msg["List-Unsubscribe"] = f"<{unsubscribe_url}>"
    msg.set_content(content.text)
    msg.add_alternative(content.html, subtype="html")
    return msg


class SmtpMailer:
    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        *,
        starttls: bool = False,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self._host, self._port, self._sender = host, port, sender
        self._starttls, self._username, self._password = starttls, username, password

    def _send_blocking(self, msg: EmailMessage) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            if self._starttls:
                smtp.starttls(context=ssl.create_default_context())
            if self._username is not None and self._password is not None:
                smtp.login(self._username, self._password)
            smtp.send_message(msg)

    async def send(self, to: str, content: Rendered, *, unsubscribe_url: str | None = None) -> None:
        msg = build_message(self._sender, to, content, unsubscribe_url=unsubscribe_url)
        try:
            await asyncio.to_thread(self._send_blocking, msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(type(exc).__name__) from None


@dataclass
class SentMail:
    to: str
    subject: str
    text: str
    html: str
    unsubscribe_url: str | None


@dataclass
class MemoryMailer:
    """Test double: records mail, can be told to fail."""

    outbox: list[SentMail] = field(default_factory=list)
    fail: bool = False

    async def send(self, to: str, content: Rendered, *, unsubscribe_url: str | None = None) -> None:
        if self.fail:
            raise MailError("down")
        self.outbox.append(
            SentMail(to, content.subject, content.text, content.html, unsubscribe_url)
        )
