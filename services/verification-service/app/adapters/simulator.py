"""Test-mode confirmation provider. It owns a ledger (`sim_payments`), signs its callbacks with
HMAC and can be "down". Everything after it (signature check, evidence, credits, lookups) is the
real pipeline. Refuses to run in live mode, at every entry point."""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.base import (
    AdapterConnection,
    AdapterHealth,
    AdapterKind,
    AdapterUnavailableError,
    CallbackRejected,
    CreditObservation,
    LookupQuery,
    RawEvidence,
    TrustTier,
)
from app.domain import signing
from app.domain.rules import SIM_ADAPTER, CallbackBody, LedgerBody
from app.repo.tables import adapter_health, sim_payments
from directupi_common.clock import to_wire

CONNECTION_PREFIX = "sim_"


def connection_id_for(merchant_id: str) -> str:
    return f"{CONNECTION_PREFIX}{merchant_id}"


def ledger_body(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    """A ledger row in the shape callbacks and lookups carry."""
    return {
        "source_event_id": row.id,
        "merchant_id": row.merchant_id,
        "livemode": row.livemode,
        "utr": row.utr,
        "amount_paise": row.amount_paise,
        "payee_vpa_hash": row.payee_vpa_hash,
        "payee_vpa_masked": row.payee_vpa_masked,
        "payer_vpa_masked": row.payer_vpa_masked,
        "tr": row.tr,
        "credited_at": to_wire(row.credited_at),
    }


def encode(body: Mapping[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode()


def _require_test_mode(conn: AdapterConnection) -> None:
    if conn.livemode or conn.adapter != SIM_ADAPTER:
        raise AdapterUnavailableError("the simulator never serves live mode")


class SimulatorAdapter:
    kind: AdapterKind = "simulator"
    trust_tier: TrustTier = "simulated"
    supports_reference = True

    def __init__(self, secret: bytes) -> None:
        self._secret = secret

    def verify_callback(
        self, headers: Mapping[str, str], raw_body: bytes, conn: AdapterConnection, *, now: datetime
    ) -> RawEvidence:
        _require_test_mode(conn)
        try:
            signing.verify(self._secret, headers.get(signing.HEADER_NAME), raw_body, now)
        except signing.SignatureError as exc:
            raise CallbackRejected(exc.reason) from None
        # Authentic from here on; anything wrong with the body is "malformed", not a forgery.
        try:
            body = CallbackBody.model_validate_json(raw_body)
        except ValidationError:
            raise CallbackRejected("malformed") from None
        if body.merchant_id != conn.merchant_id:
            raise CallbackRejected("malformed")
        return RawEvidence(self.kind, conn.id, body.source_event_id, raw_body)

    async def lookup(
        self, db: AsyncSession, conn: AdapterConnection, query: LookupQuery
    ) -> list[RawEvidence]:
        _require_test_mode(conn)
        wanted = []
        if query.tr is not None:
            wanted.append(sim_payments.c.tr == query.tr)
        if query.utr is not None:
            wanted.append(sim_payments.c.utr == query.utr)
        if not wanted:
            return []
        rows = (
            await db.execute(
                select(sim_payments)
                .where(
                    sim_payments.c.merchant_id == conn.merchant_id,
                    sim_payments.c.livemode.is_(False),
                    or_(*wanted),
                )
                .order_by(sim_payments.c.created_at, sim_payments.c.id)
            )
        ).all()
        return [
            RawEvidence(self.kind, conn.id, r.id, encode({**ledger_body(r), "status": r.status}))
            for r in rows
        ]

    def normalise(self, evidence: RawEvidence) -> CreditObservation:
        body = LedgerBody.model_validate_json(evidence.body)
        return CreditObservation(
            source_event_id=body.source_event_id,
            utr=body.utr,
            amount_paise=body.amount_paise,
            payee_vpa_hash=body.payee_vpa_hash,
            payee_vpa_masked=body.payee_vpa_masked,
            payer_vpa_masked=body.payer_vpa_masked,
            reference_tr=body.tr,
            credited_at=body.credited_at,
            status=body.status,
        )

    async def health(
        self, db: AsyncSession, conn: AdapterConnection, *, now: datetime
    ) -> AdapterHealth:
        _require_test_mode(conn)
        until: datetime | None = (
            await db.execute(
                select(adapter_health.c.down_until).where(
                    adapter_health.c.connection_id == conn.id,
                    adapter_health.c.merchant_id == conn.merchant_id,
                    adapter_health.c.livemode.is_(False),
                )
            )
        ).scalar_one_or_none()
        if until is not None and until > now:
            return AdapterHealth(up=False, down_until=until)
        return AdapterHealth(up=True)
