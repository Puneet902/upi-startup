"""Periodic jobs: hourly anchoring of chain heads, nightly verification of every chain."""

import json
import logging
from datetime import timedelta

from sqlalchemy import and_, exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.anchors import AnchorStoreError
from app.domain.chain import parse_ledger_chain
from app.repo.tables import anchors, chain_heads
from app.repo.verify import verify_chain
from app.services import Services
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.outbox import add_event

log = logging.getLogger(__name__)
RETENTION = timedelta(days=7 * 365 + 2)  # 7 years (docs/03 retention table)
BATCH = 2000  # chains per anchor object, so one anchor.created event stays small
_ANCHOR_LOCK = text("SELECT pg_try_advisory_xact_lock(hashtextextended('ledger:anchor-job', 0))")


async def anchor_chains(svc: Services) -> int:
    """Anchor every chain whose head changed since its last anchor; returns chains anchored.

    Fail closed: an `anchors` row is inserted only after the store accepted the object, and the
    whole run is one transaction, so a store failure records nothing and the next run retries. The
    advisory lock keeps overlapping runs (two workers) from anchoring the same heads twice."""
    run_id = svc.ids.new("anr")
    anchored = 0
    try:
        async with worker_session(svc.sessions) as db:
            if not await db.scalar(_ANCHOR_LOCK):
                return 0
            pending = (
                await db.execute(
                    select(chain_heads.c.chain_key, chain_heads.c.last_seq, chain_heads.c.last_hash)
                    .where(
                        ~exists().where(
                            and_(
                                anchors.c.chain_key == chain_heads.c.chain_key,
                                anchors.c.seq == chain_heads.c.last_seq,
                                anchors.c.entry_hash == chain_heads.c.last_hash,
                            )
                        )
                    )
                    .order_by(chain_heads.c.chain_key)
                )
            ).all()
            for part, start in enumerate(range(0, len(pending), BATCH), start=1):
                anchored += await _anchor_batch(
                    svc,
                    db,
                    run_id,
                    part,
                    [
                        (r.chain_key, r.last_seq, bytes(r.last_hash))
                        for r in pending[start : start + BATCH]
                    ],
                )
    except AnchorStoreError as exc:
        log.error("anchoring failed; will retry next run", extra={"error": str(exc)})
        return 0
    return anchored


async def _anchor_batch(
    svc: Services,
    db: AsyncSession,
    run_id: str,
    part: int,
    heads: list[tuple[str, int, bytes]],
) -> int:
    now = svc.clock.now()
    suffix = "" if part == 1 else f"-{part}"
    key = f"anchors/{svc.environment}/{now:%Y}/{now:%m}/{now:%d}/{now:%H}-{run_id}{suffix}.json"
    body = json.dumps(
        [
            {
                "chain": chain,
                "seq": seq,
                "entry_hash": digest.hex(),
                "anchored_at": to_wire(now),
            }
            for chain, seq, digest in heads
        ],
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    await svc.anchor_store.put(key, body, now + RETENTION)
    await db.execute(
        anchors.insert(),
        [
            {"chain_key": chain, "seq": seq, "entry_hash": digest, "s3_key": key, "created_at": now}
            for chain, seq, digest in heads
        ],
    )
    await add_event(
        db,
        svc.event(
            "ledger.anchor.created",
            {
                "run_id": run_id,
                "part": part,
                "object_key": key,
                "chain_count": len(heads),
                "anchored_at": to_wire(now),
            },
        ),
    )
    return len(heads)


async def verify_all(svc: Services) -> int:
    """Verify every chain; each failure is logged at ERROR (no payloads) and emitted as
    `ledger.verification.failed`. Returns the number of chains that failed."""
    async with worker_session(svc.sessions) as db:
        found = await db.execute(select(chain_heads.c.chain_key).order_by(chain_heads.c.chain_key))
        chains: list[str] = [str(r.chain_key) for r in found.all()]
    failed = 0
    for chain in chains:
        owner = parse_ledger_chain(chain)
        scope = (
            tenant_session(svc.sessions, TenantContext(owner[0], owner[1]))
            if owner is not None
            else worker_session(svc.sessions)
        )
        async with scope as db:
            result = await verify_chain(db, chain)
        if result.ok:
            continue
        failed += 1
        log.error(
            "ledger chain verification failed",
            extra={
                "chain": chain,
                "first_bad_seq": result.first_bad_seq,
                "anchor_mismatch": result.anchor_mismatch,
                "head_mismatch": result.head_mismatch,
            },
        )
        async with worker_session(svc.sessions) as db:
            await add_event(
                db,
                svc.event(
                    "ledger.verification.failed",
                    {
                        "chain": chain,
                        "entries": result.entries,
                        "first_bad_seq": result.first_bad_seq,
                        "anchor_mismatch": result.anchor_mismatch,
                        "head_mismatch": result.head_mismatch,
                        "verified_at": to_wire(svc.clock.now()),
                    },
                ),
            )
    return failed
