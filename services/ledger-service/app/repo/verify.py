"""Recompute a chain from genesis and compare it with the stored hashes, the head pointer and the
latest anchor (ledger spec §3). Read-only."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.chain import GENESIS, CanonicalError, Entry, entry_hash, parse_ledger_chain
from app.repo.chain import table_for
from app.repo.tables import anchors, chain_heads

PAGE = 1000


@dataclass(frozen=True)
class VerifyResult:
    chain: str
    entries: int
    last_seq: int | None
    last_anchor_at: datetime | None
    first_bad_seq: int | None  # first entry whose prev_hash/entry_hash does not recompute
    anchor_mismatch: bool  # the latest anchor no longer matches the chain
    head_mismatch: bool  # chain_heads disagrees with the entries (e.g. a deleted tail)

    @property
    def ok(self) -> bool:
        return self.first_bad_seq is None and not self.anchor_mismatch and not self.head_mismatch


async def _head(db: AsyncSession, chain: str) -> tuple[int, bytes] | None:
    row = (
        await db.execute(
            select(chain_heads.c.last_seq, chain_heads.c.last_hash).where(
                chain_heads.c.chain_key == chain
            )
        )
    ).first()
    return (int(row.last_seq), bytes(row.last_hash)) if row is not None else None


async def verify_chain(db: AsyncSession, chain: str) -> VerifyResult:
    """Verify one chain. For a merchant ledger chain `db` must be that merchant's tenant session."""
    owner = parse_ledger_chain(chain)
    table = table_for("ledger" if owner else "audit")
    scope = (
        [table.c.merchant_id == owner[0], table.c.livemode == owner[1]] if owner is not None else []
    )
    head_before = await _head(db, chain)
    prev = GENESIS
    last_seq: int | None = None
    count = 0
    bad: int | None = None
    cursor = 0
    while bad is None:
        rows = (
            await db.execute(
                select(table).where(*scope, table.c.seq > cursor).order_by(table.c.seq).limit(PAGE)
            )
        ).all()
        if not rows:
            break
        for row in rows:
            entry = Entry(
                merchant_id=row.merchant_id,
                livemode=row.livemode,
                entry_type=row.entry_type,
                ref_id=row.ref_id,
                source_event_id=row.source_event_id,
                payload_hash=bytes(row.payload_hash),
                payload=row.payload,
                occurred_at=row.occurred_at,
                recorded_at=row.recorded_at,
            )
            stored_prev, stored_hash = bytes(row.prev_hash), bytes(row.entry_hash)
            try:
                recomputed = entry_hash(prev, entry)
            except CanonicalError:  # a row edited into something the chain can never hash
                recomputed = b""
            if stored_prev != prev or recomputed != stored_hash:
                bad = int(row.seq)
                break
            prev = stored_hash
            last_seq = int(row.seq)
            count += 1
        cursor = int(rows[-1].seq)

    head_after = await _head(db, chain)
    head_mismatch = False
    # A head that moved while we scanned is a normal concurrent append, not tampering.
    if bad is None and head_before == head_after:
        head_mismatch = head_after != ((last_seq, prev) if last_seq is not None else None)

    anchor = (
        await db.execute(
            select(anchors.c.seq, anchors.c.entry_hash, anchors.c.created_at)
            .where(anchors.c.chain_key == chain)
            .order_by(anchors.c.seq.desc(), anchors.c.id.desc())
            .limit(1)
        )
    ).first()
    anchor_mismatch = False
    if anchor is not None:
        at_anchor = (
            await db.execute(select(table.c.entry_hash).where(*scope, table.c.seq == anchor.seq))
        ).first()
        anchor_mismatch = at_anchor is None or bytes(at_anchor.entry_hash) != bytes(
            anchor.entry_hash
        )
    return VerifyResult(
        chain=chain,
        entries=count,
        last_seq=last_seq,
        last_anchor_at=anchor.created_at if anchor is not None else None,
        first_bad_seq=bad,
        anchor_mismatch=anchor_mismatch,
        head_mismatch=head_mismatch,
    )
