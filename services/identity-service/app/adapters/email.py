"""Outbound email (approved 2026-12-01): identity sends through `EmailSender`. M1 ships SMTP to
MailHog for local dev and an in-memory sender for tests; notification-service (SES) replaces it
in M3.

Messages are plain text built from fixed templates. Links carry one-time tokens, which is why email
goes directly from identity and never through events (CLAUDE.md invariant 7).
"""

import asyncio
import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from enum import StrEnum
from typing import Protocol

log = logging.getLogger(__name__)


class Template(StrEnum):
    VERIFY_EMAIL = "verify_email"
    SIGNUP_EXISTING = "signup_existing"
    PASSWORD_RESET = "password_reset"  # noqa: S105  # nosec B105 - template name
    PASSWORD_CHANGED = "password_changed"  # noqa: S105  # nosec B105 - template name
    ACCOUNT_LOCKED = "account_locked"
    INVITE = "invite"
    TWO_FACTOR_CHANGED = "two_factor_changed"


_TEMPLATES: dict[Template, tuple[str, str]] = {
    Template.VERIFY_EMAIL: (
        "Verify your DirectUPI email",
        "Confirm your email address: {link}\nThis link expires in 24 hours.",
    ),
    Template.SIGNUP_EXISTING: (
        "Someone tried to sign up with your email",
        "You already have a DirectUPI account. If this was you, log in or reset your "
        "password: {link}",
    ),
    Template.PASSWORD_RESET: (
        "Reset your DirectUPI password",
        "Reset your password: {link}\n"
        "This link expires in 30 minutes. If you didn't ask, ignore it.",
    ),
    Template.PASSWORD_CHANGED: (
        "Your DirectUPI password was changed",
        "Your password was changed and all sessions were signed out. "
        "If this wasn't you, contact us.",
    ),
    Template.ACCOUNT_LOCKED: (
        "Your DirectUPI login is locked for 15 minutes",
        "There were 10 failed login attempts. Login is locked for 15 minutes. "
        "If this wasn't you, reset your password: {link}",
    ),
    Template.INVITE: (
        "You're invited to a DirectUPI team",
        "You've been invited to join {merchant} as {role}. Accept: {link}\n"
        "The invite expires in 7 days.",
    ),
    Template.TWO_FACTOR_CHANGED: (
        "Your DirectUPI two-factor settings changed",
        "Two-factor authentication was changed on your account: {change}. "
        "If this wasn't you, contact us.",
    ),
}


def render(template: Template, params: dict[str, str]) -> tuple[str, str]:
    subject, body = _TEMPLATES[template]
    return subject, body.format(**params)


@dataclass(frozen=True)
class SentEmail:
    to: str
    template: Template
    subject: str
    body: str
    params: dict[str, str]


class EmailSender(Protocol):
    async def send(self, to: str, template: Template, params: dict[str, str]) -> None: ...


@dataclass
class MemoryEmailSender:
    """Tests read `outbox` to follow links."""

    outbox: list[SentEmail] = field(default_factory=list)

    async def send(self, to: str, template: Template, params: dict[str, str]) -> None:
        subject, body = render(template, params)
        self.outbox.append(SentEmail(to, template, subject, body, dict(params)))


class SmtpEmailSender:
    """Plain SMTP (MailHog locally). Delivery failures are logged, never raised into the auth flow,
    and the log never contains the address or the link."""

    def __init__(self, host: str, port: int, sender: str) -> None:
        self._host, self._port, self._from = host, port, sender

    def _send_sync(self, message: EmailMessage) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=5) as smtp:
            smtp.send_message(message)

    async def send(self, to: str, template: Template, params: dict[str, str]) -> None:
        subject, body = render(template, params)
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self._from, to, subject
        message.set_content(body)
        try:
            await asyncio.to_thread(self._send_sync, message)
        except OSError as exc:
            log.error(
                "email delivery failed",
                extra={"template": template.value, "error": type(exc).__name__},
            )
