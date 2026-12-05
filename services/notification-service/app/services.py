"""Everything handlers and jobs need, built once per process from Settings (or by tests)."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.directory import HttpRecipientDirectory, RecipientDirectory
from app.adapters.mailer import Mailer, SmtpMailer
from app.settings import Settings
from directupi_common.clock import Clock
from directupi_common.ids import RandomIdGenerator

ID_PREFIXES = frozenset({"ntf", "nti", "nbi", "usr"})


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    directory: RecipientDirectory
    mailer: Mailer
    unsubscribe_key: bytes
    unsubscribe_base_url: str
    ids: RandomIdGenerator = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)

    @classmethod
    def from_settings(
        cls,
        cfg: Settings,
        sessions: async_sessionmaker[AsyncSession],
        clock: Clock,
        *,
        directory: RecipientDirectory | None = None,
        mailer: Mailer | None = None,
    ) -> "Services":
        return cls(
            sessions=sessions,
            clock=clock,
            directory=directory
            or HttpRecipientDirectory(
                cfg.identity_internal_url, cfg.notify_service_token.get_secret_value()
            ),
            mailer=mailer
            or SmtpMailer(
                cfg.smtp_host,
                cfg.smtp_port,
                cfg.smtp_from,
                starttls=cfg.smtp_starttls,
                username=cfg.smtp_username,
                password=cfg.smtp_password.get_secret_value() if cfg.smtp_password else None,
            ),
            unsubscribe_key=cfg.unsubscribe_key.get_secret_value().encode(),
            unsubscribe_base_url=cfg.unsubscribe_base_url.rstrip("/"),
        )
