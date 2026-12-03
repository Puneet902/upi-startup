"""Everything handlers need, built once per process from Settings (or by tests)."""

from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.registry import AdapterRegistry
from app.adapters.simulator import SimulatorAdapter
from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator
from directupi_common.vpa import vpa_hash

# sml = a simulation request, spy = one payment in the simulator's ledger, evd = raw evidence.
ID_PREFIXES = frozenset({"sml", "spy", "evd"})
EVIDENCE_RETENTION = timedelta(days=180)


def evidence_aad(evidence_id: str) -> str:
    return f"raw_evidence.body:{evidence_id}"


@dataclass(frozen=True)
class Timings:
    sim_callback_delay: timedelta
    lookup_offsets: tuple[timedelta, ...]  # from the order's creation; one order lookup each
    adapter_down: timedelta


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    encryptor: FieldEncryptor  # raw evidence at rest
    vpa_hash_key: bytes
    adapters: AdapterRegistry
    simulator_secret: bytes
    timings: Timings
    ids: RandomIdGenerator = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)

    @classmethod
    def from_settings(
        cls, cfg: Settings, sessions: async_sessionmaker[AsyncSession], clock: Clock
    ) -> "Services":
        secret = cfg.simulator_secret.get_secret_value().encode()
        return cls(
            sessions=sessions,
            clock=clock,
            encryptor=FieldEncryptor({cfg.field_key_id: cfg.field_key}, current=cfg.field_key_id),
            vpa_hash_key=cfg.vpa_hash_key.get_secret_value().encode(),
            adapters=AdapterRegistry(SimulatorAdapter(secret)),
            simulator_secret=secret,
            timings=Timings(
                sim_callback_delay=timedelta(seconds=cfg.sim_callback_delay_seconds),
                lookup_offsets=tuple(timedelta(seconds=s) for s in cfg.lookup_schedule_seconds),
                adapter_down=timedelta(seconds=cfg.adapter_down_seconds),
            ),
        )

    def vpa_hash(self, vpa: str) -> str:
        return vpa_hash(self.vpa_hash_key, vpa)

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
