"""Everything handlers, the API and the delivery loop need, built once per process from Settings
(or by tests)."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.http import Sender
from app.domain.ssrf import Resolver, SystemResolver
from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator

ID_PREFIXES = frozenset({"we", "whd"})


def secret_aad(endpoint_id: str) -> str:
    return f"webhook.secret:{endpoint_id}"


def _system_rng() -> float:
    return secrets.randbelow(1_000_000) / 1_000_000


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    encryptor: FieldEncryptor  # signing secrets at rest
    sender: Sender
    rng: Callable[[], float] = _system_rng  # retry jitter; injectable for tests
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
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        rng: Callable[[], float] = _system_rng,
    ) -> "Services":
        return cls(
            sessions=sessions,
            clock=clock,
            encryptor=FieldEncryptor({cfg.field_key_id: cfg.field_key}, current=cfg.field_key_id),
            sender=Sender(
                resolver or SystemResolver(),
                allow_private_hosts=frozenset(cfg.webhook_allow_private_hosts),
                transport=transport,
            ),
            rng=rng,
        )

    def encrypt_secret(self, endpoint_id: str, secret: str) -> bytes:
        return self.encryptor.encrypt(secret.encode(), aad=secret_aad(endpoint_id))

    def decrypt_secret(self, endpoint_id: str, blob: bytes) -> str:
        return self.encryptor.decrypt(blob, aad=secret_aad(endpoint_id)).decode()

    def event(
        self,
        event_type: str,
        payload: dict[str, object],
        *,
        merchant_id: str,
        livemode: bool,
        causation_id: str | None = None,
    ) -> EventEnvelope:
        return new_event(
            event_type,
            dict(payload),
            producer=SERVICE_NAME,
            livemode=livemode,
            merchant_id=merchant_id,
            ids=self.ids,
            clock=self.clock,
            causation_id=causation_id,
        )
