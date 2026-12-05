"""Everything a request handler needs, built once per process from Settings (or by tests)."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.email import EmailSender
from app.domain.passwords import BreachChecker, PasswordHasher
from app.keys import SigningKeys
from app.settings import SERVICE_NAME
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator

ID_PREFIXES = frozenset({"usr", "inv"})


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    hasher: PasswordHasher
    breach: BreachChecker
    encryptor: FieldEncryptor
    email: EmailSender
    keys: SigningKeys
    lookup_pepper: bytes
    api_key_pepper: bytes
    edge_service_token: str
    notify_service_token: str
    dashboard_origin: str
    webauthn_rp_id: str
    ids: RandomIdGenerator = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)

    def event(
        self,
        event_type: str,
        payload: dict[str, object],
        *,
        merchant_id: str | None,
        livemode: bool,
    ) -> EventEnvelope:
        return new_event(
            event_type,
            dict(payload),
            producer=SERVICE_NAME,
            livemode=livemode,
            merchant_id=merchant_id,
            ids=self.ids,
            clock=self.clock,
        )
