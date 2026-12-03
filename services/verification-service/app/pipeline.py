"""The inbound callback pipeline, used by the public HTTP route and by the simulator's own sender.
Order of events: authenticate (pure, no DB) -> store encrypted evidence (unique key = replay
protection) -> derive the credit -> emit `credit.observed`. Rejections emit
`security.callback.rejected` with the reason only: never the body, headers or signature."""

import hashlib
import logging
from collections.abc import Mapping
from enum import StrEnum

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.adapters.base import AdapterConnection, CallbackRejected
from app.repo import ops
from app.repo.tables import raw_evidence
from app.services import EVIDENCE_RETENTION, Services, evidence_aad
from directupi_common.db import TenantContext, tenant_session
from directupi_common.outbox import add_event

log = logging.getLogger(__name__)


class UnknownConnectionError(Exception):
    """The URL names no connection we serve."""


class IngestResult(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"


async def _reject(svc: Services, conn: AdapterConnection, reason: str) -> None:
    log.warning("callback rejected", extra={"adapter": conn.adapter, "reason": reason})
    async with tenant_session(svc.sessions, TenantContext(conn.merchant_id, conn.livemode)) as db:
        await add_event(
            db,
            svc.event(
                "security.callback.rejected",
                {"adapter": conn.adapter, "connection_id": conn.id, "reason": reason},
                merchant_id=conn.merchant_id,
                livemode=conn.livemode,
            ),
        )


async def ingest_callback(
    svc: Services, kind: str, connection_id: str, headers: Mapping[str, str], raw_body: bytes
) -> IngestResult:
    """Raises UnknownConnectionError (-> 404) or CallbackRejected (-> 401/400, event emitted)."""
    conn = svc.adapters.parse_connection(kind, connection_id)
    adapter = svc.adapters.get(kind, conn.livemode) if conn is not None else None
    if conn is None or adapter is None:
        raise UnknownConnectionError
    lowered = {k.lower(): v for k, v in headers.items()}
    try:
        evidence = adapter.verify_callback(lowered, raw_body, conn, now=svc.clock.now())
        obs = adapter.normalise(evidence)
    except CallbackRejected as exc:
        await _reject(svc, conn, exc.reason)
        raise
    ctx = TenantContext(conn.merchant_id, conn.livemode)
    now = svc.clock.now()
    evidence_id = svc.ids.new("evd")
    async with tenant_session(svc.sessions, ctx) as db:
        stored = await db.execute(
            pg_insert(raw_evidence)
            .values(
                id=evidence_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                connection_id=conn.id,
                adapter=conn.adapter,
                source_event_id=evidence.source_event_id,
                body_encrypted=svc.encryptor.encrypt(evidence.body, aad=evidence_aad(evidence_id)),
                body_sha256=hashlib.sha256(evidence.body).digest(),
                signature_valid=True,
                received_at=now,
                delete_after=now + EVIDENCE_RETENTION,
            )
            .on_conflict_do_nothing(constraint="raw_evidence_source")
            .returning(raw_evidence.c.id)
        )
        if stored.first() is None:
            return IngestResult.DUPLICATE  # replay: nothing else happens
        provider = ops.provider_for(svc, ctx)
        if provider is None:
            raise UnknownConnectionError
        await ops.record_credit(db, svc, ctx, provider, obs, evidence_id=evidence_id)
    return IngestResult.ACCEPTED
