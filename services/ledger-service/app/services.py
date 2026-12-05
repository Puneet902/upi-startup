"""Everything handlers and jobs need, built once per process from Settings (or by tests)."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.anchors import AnchorStore, S3AnchorStore
from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock
from directupi_common.events import EventEnvelope, new_event
from directupi_common.ids import RandomIdGenerator

ID_PREFIXES = frozenset({"anr"})  # anchor run


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    environment: str
    anchor_store: AnchorStore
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
            environment=cfg.environment,
            anchor_store=S3AnchorStore.from_settings(cfg),
        )

    def event(
        self,
        event_type: str,
        payload: dict[str, object],
        *,
        merchant_id: str | None = None,
        livemode: bool = False,
    ) -> EventEnvelope:
        """Environment-wide events (anchors, verification failures) carry no merchant and use
        livemode=false: they describe chains, not a merchant's mode."""
        return new_event(
            event_type,
            dict(payload),
            producer=SERVICE_NAME,
            livemode=livemode,
            merchant_id=merchant_id,
            ids=self.ids,
            clock=self.clock,
        )
