"""Everything handlers need, built once per process from Settings (or by tests)."""

import base64
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.vpa import vpa_hash

ID_PREFIXES = frozenset({"pye"})


def payee_vpa_aad(payee_id: str) -> str:
    return f"payee.vpa:{payee_id}"


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    encryptor: FieldEncryptor  # payee VPAs at rest
    event_encryptor: FieldEncryptor  # the VPA inside payee.activated (order-service only)
    vpa_hash_key: bytes
    ids: RandomIdGenerator = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)

    @classmethod
    def from_settings(
        cls, cfg: Settings, sessions: async_sessionmaker[AsyncSession], clock: Clock
    ) -> "Services":
        return cls(
            sessions=sessions,
            clock=clock,
            encryptor=FieldEncryptor({cfg.field_key_id: cfg.field_key}, current=cfg.field_key_id),
            event_encryptor=FieldEncryptor(
                {cfg.payee_event_key_id: cfg.payee_event_key}, current=cfg.payee_event_key_id
            ),
            vpa_hash_key=cfg.vpa_hash_key.get_secret_value().encode(),
        )

    def vpa_hash(self, vpa: str) -> str:
        return vpa_hash(self.vpa_hash_key, vpa)

    def encrypt_vpa(self, payee_id: str, vpa: str) -> bytes:
        return self.encryptor.encrypt(vpa.encode(), aad=payee_vpa_aad(payee_id))

    def decrypt_vpa(self, payee_id: str, blob: bytes) -> str:
        return self.encryptor.decrypt(blob, aad=payee_vpa_aad(payee_id)).decode()

    def vpa_for_event(self, payee_id: str, vpa: str) -> str:
        blob = self.event_encryptor.encrypt(vpa.encode(), aad=payee_vpa_aad(payee_id))
        return base64.b64encode(blob).decode()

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
