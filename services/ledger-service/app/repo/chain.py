"""Appending to a chain. One writer per chain at a time: a transaction-scoped advisory lock keyed on
the chain, taken before the head is read, so the chain stays linear under any concurrency."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Table, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.chain import (
    AUDIT_CHAIN,
    GENESIS,
    Entry,
    Kind,
    entry_hash,
    ledger_chain,
    payload_hash,
    trunc_ms,
)
from app.repo.tables import audit_log, chain_heads, ledger_entries

_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")


@dataclass(frozen=True)
class Appended:
    seq: int
    entry_hash: bytes


def table_for(kind: Kind) -> Table:
    return ledger_entries if kind == "ledger" else audit_log


async def append(
    db: AsyncSession,
    *,
    kind: Kind,
    merchant_id: str | None,
    livemode: bool,
    entry_type: str,
    ref_id: str,
    source_event_id: str,
    full_payload: dict[str, Any],
    minimised: dict[str, Any],
    occurred_at: datetime,
    recorded_at: datetime,
) -> Appended | None:
    """Add one entry to its chain. None if `source_event_id` is already recorded (idempotent)."""
    if kind == "ledger":
        if merchant_id is None:
            raise ValueError("ledger entries belong to a merchant")
        chain = ledger_chain(merchant_id, livemode)
    else:
        chain = AUDIT_CHAIN
    await db.execute(_LOCK, {"key": chain})
    head = (
        await db.execute(
            select(chain_heads.c.last_seq, chain_heads.c.last_hash).where(
                chain_heads.c.chain_key == chain
            )
        )
    ).first()
    prev = bytes(head.last_hash) if head is not None else GENESIS
    entry = Entry(
        merchant_id=merchant_id,
        livemode=livemode,
        entry_type=entry_type,
        ref_id=ref_id,
        source_event_id=source_event_id,
        payload_hash=payload_hash(full_payload),
        payload=minimised,
        occurred_at=trunc_ms(occurred_at),
        recorded_at=trunc_ms(recorded_at),
    )
    digest = entry_hash(prev, entry)
    table = table_for(kind)
    stmt = (
        insert(table)
        .values(
            merchant_id=entry.merchant_id,
            livemode=entry.livemode,
            entry_type=entry.entry_type,
            ref_id=entry.ref_id,
            source_event_id=entry.source_event_id,
            payload_hash=entry.payload_hash,
            payload=entry.payload,
            occurred_at=entry.occurred_at,
            recorded_at=entry.recorded_at,
            prev_hash=prev,
            entry_hash=digest,
        )
        .on_conflict_do_nothing(index_elements=["source_event_id"])
        .returning(table.c.seq)
    )
    seq = (await db.execute(stmt)).scalar_one_or_none()
    if seq is None:
        return None
    head_stmt = insert(chain_heads).values(
        chain_key=chain,
        merchant_id=merchant_id if kind == "ledger" else None,
        livemode=livemode if kind == "ledger" else None,
        last_seq=seq,
        last_hash=digest,
        updated_at=recorded_at,
    )
    await db.execute(
        head_stmt.on_conflict_do_update(
            index_elements=["chain_key"],
            set_={
                "last_seq": head_stmt.excluded.last_seq,
                "last_hash": head_stmt.excluded.last_hash,
                "updated_at": head_stmt.excluded.updated_at,
            },
        )
    )
    return Appended(seq=int(seq), entry_hash=digest)
