"""The confirmation-adapter contract (spec §2), reduced to what M2 needs. The pipeline in
`app/pipeline.py` and `app/repo/ops.py` only talks to this protocol, so PhonePe (M6) is a new
adapter plus a registry entry, nothing else.

Adapters never hold credentials and never log bodies. `verify_callback` is pure CPU (no I/O) so the
HTTP route can reject a forgery without touching the database."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.signing import RejectReason

AdapterKind = Literal["simulator", "phonepe", "icici", "companion"]
TrustTier = Literal["bank_verified", "provider_verified", "device_observed", "simulated"]


class CallbackRejected(Exception):
    """An inbound callback failed authentication or validation. `reason` is the contract enum."""

    def __init__(self, reason: RejectReason) -> None:
        super().__init__(reason)
        self.reason: RejectReason = reason


class AdapterUnavailableError(RuntimeError):
    """The adapter cannot be used here (e.g. the simulator in live mode)."""


@dataclass(frozen=True)
class AdapterConnection:
    id: str
    merchant_id: str
    livemode: bool
    adapter: AdapterKind


@dataclass(frozen=True)
class RawEvidence:
    """What the provider said, verbatim, plus where it came from. `body` is stored encrypted."""

    adapter: AdapterKind
    connection_id: str
    source_event_id: str
    body: bytes


@dataclass(frozen=True)
class LookupQuery:
    tr: str | None = None
    utr: str | None = None


@dataclass(frozen=True)
class CreditObservation:
    """A provider transaction in our terms. Amounts are integer paise, never floats."""

    source_event_id: str
    utr: str
    amount_paise: int
    payee_vpa_hash: str
    payee_vpa_masked: str
    payer_vpa_masked: str | None
    reference_tr: str | None
    credited_at: datetime
    status: Literal["success", "failed"]


@dataclass(frozen=True)
class AdapterHealth:
    up: bool
    down_until: datetime | None = None


class ConfirmationAdapter(Protocol):
    kind: AdapterKind
    trust_tier: TrustTier
    supports_reference: bool  # can the credit carry our `tr`?

    def verify_callback(
        self, headers: Mapping[str, str], raw_body: bytes, conn: AdapterConnection, *, now: datetime
    ) -> RawEvidence:
        """Authenticate and validate; raise CallbackRejected otherwise."""
        ...

    async def lookup(
        self, db: AsyncSession, conn: AdapterConnection, query: LookupQuery
    ) -> list[RawEvidence]:
        """Ask the provider about transactions. `db` is the caller's tenant transaction (only the
        simulator, whose ledger is a table, uses it)."""
        ...

    def normalise(self, evidence: RawEvidence) -> CreditObservation: ...

    async def health(
        self, db: AsyncSession, conn: AdapterConnection, *, now: datetime
    ) -> AdapterHealth: ...
