"""Everything handlers need, built once per process from Settings (or by tests)."""

import base64
import binascii
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.events import EventEnvelope, new_event
from directupi_common.idempotency import IdempotencyStore
from directupi_common.ids import RandomIdGenerator

ID_PREFIXES = frozenset({"clm"})  # UTR claims


def order_vpa_aad(order_id: str) -> str:
    return f"order.payee_vpa:{order_id}"


def active_payee_aad(payee_id: str) -> str:
    return f"active_payee.vpa:{payee_id}"


def payee_event_aad(payee_id: str) -> str:
    """AAD merchant-service uses for the VPA inside payee.activated."""
    return f"payee.vpa:{payee_id}"


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    encryptor: FieldEncryptor  # VPAs at rest
    event_encryptor: FieldEncryptor  # the VPA inside payee.activated (merchant-service key)
    checkout_base_url: str
    ids: RandomIdGenerator = field(init=False)
    idempotency: IdempotencyStore = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)
        self.idempotency = IdempotencyStore(clock=self.clock)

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
            checkout_base_url=cfg.checkout_base_url,
        )

    def encrypt_order_vpa(self, order_id: str, vpa: str) -> bytes:
        return self.encryptor.encrypt(vpa.encode(), aad=order_vpa_aad(order_id))

    def decrypt_order_vpa(self, order_id: str, blob: bytes) -> str:
        return self.encryptor.decrypt(blob, aad=order_vpa_aad(order_id)).decode()

    def encrypt_active_vpa(self, payee_id: str, vpa: str) -> bytes:
        return self.encryptor.encrypt(vpa.encode(), aad=active_payee_aad(payee_id))

    def decrypt_active_vpa(self, payee_id: str, blob: bytes) -> str:
        return self.encryptor.decrypt(blob, aad=active_payee_aad(payee_id)).decode()

    def vpa_from_event(self, payee_id: str, encoded: str) -> str:
        """The clear VPA from payee.activated (base64 AES-GCM blob). Raises on anything off."""
        try:
            blob = base64.b64decode(encoded, validate=True)
        except binascii.Error:
            raise ValueError("payee.activated vpa_encrypted is not base64") from None
        return self.event_encryptor.decrypt(blob, aad=payee_event_aad(payee_id)).decode()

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
