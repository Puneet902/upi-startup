"""Everything handlers need, built once per process from Settings (or by tests)."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator

# `cas_`: attention cases. `mat_`, `crd_` and `ord_` are shared prefixes.
ID_PREFIXES = frozenset({"cas"})


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    ids: RandomIdGenerator = field(init=False)

    def __post_init__(self) -> None:
        self.ids = RandomIdGenerator(self.clock, extra_prefixes=ID_PREFIXES)

    @classmethod
    def from_settings(
        cls, cfg: Settings, sessions: async_sessionmaker[AsyncSession], clock: Clock
    ) -> "Services":
        del cfg  # nothing service-specific to build yet; kept for parity with the other services
        return cls(sessions=sessions, clock=clock)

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
