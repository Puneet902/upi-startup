"""ledger_db tables (docs/03 §6; ledger spec §2). `ledger_entries`, `audit_log`, `anchors` are
append-only: triggers and revoked grants in migration 0001 (CLAUDE.md invariant 8). `ledger_entries`
is a tenant table (RLS); `audit_log`, `chain_heads` and `anchors` hold no merchant payloads and are
only read by the worker and by chain-keyed queries."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    LargeBinary,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from directupi_common.db import add_standard_tables

metadata = MetaData()
add_standard_tables(metadata)
ts = DateTime(timezone=True)


def _entry_columns(*, merchant_required: bool) -> list[Column[object]]:
    return [
        Column("seq", BigInteger, primary_key=True, autoincrement=True),
        Column("merchant_id", Text, nullable=not merchant_required),
        Column("livemode", Boolean, nullable=False),
        Column("entry_type", Text, nullable=False),
        Column("ref_id", Text, nullable=False),
        Column("source_event_id", Text, nullable=False),
        Column("payload_hash", LargeBinary, nullable=False),
        Column("payload", JSONB, nullable=False),  # minimised; the hash covers the full payload
        Column("occurred_at", ts, nullable=False),
        Column("recorded_at", ts, nullable=False),
        Column("prev_hash", LargeBinary, nullable=False),
        Column("entry_hash", LargeBinary, nullable=False),
    ]


def _hash_checks(table: str) -> list[CheckConstraint]:
    return [
        CheckConstraint(f"length({col}) = 32", name=f"{table}_{col}_len")
        for col in ("payload_hash", "prev_hash", "entry_hash")
    ]


# One chain per (merchant_id, livemode). The unique prev_hash makes a fork impossible.
ledger_entries = Table(
    "ledger_entries",
    metadata,
    *_entry_columns(merchant_required=True),
    UniqueConstraint("source_event_id", name="ledger_entries_source_event"),
    UniqueConstraint("merchant_id", "livemode", "prev_hash", name="ledger_entries_no_fork"),
    *_hash_checks("ledger_entries"),
    Index("ledger_entries_ref", "merchant_id", "livemode", "ref_id", "seq"),
    Index("ledger_entries_type", "merchant_id", "livemode", "entry_type", "seq"),
    Index("ledger_entries_chain", "merchant_id", "livemode", "seq"),
)

# One chain per deployment environment; merchant_id/livemode are filter columns only.
audit_log = Table(
    "audit_log",
    metadata,
    *_entry_columns(merchant_required=False),
    UniqueConstraint("source_event_id", name="audit_log_source_event"),
    UniqueConstraint("prev_hash", name="audit_log_no_fork"),
    *_hash_checks("audit_log"),
    Index("audit_log_merchant", "merchant_id", "livemode", "seq"),
    Index("audit_log_type", "entry_type", "seq"),
)

# Working pointer to the end of each chain (written under the chain's advisory lock). Verification
# recomputes from the entries and checks the pointer, so a bad pointer is reported, not trusted.
chain_heads = Table(
    "chain_heads",
    metadata,
    Column("chain_key", Text, primary_key=True),
    Column("merchant_id", Text),
    Column("livemode", Boolean),
    Column("last_seq", BigInteger, nullable=False),
    Column("last_hash", LargeBinary, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint("length(last_hash) = 32", name="chain_heads_last_hash_len"),
)

anchors = Table(
    "anchors",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("chain_key", Text, nullable=False),
    Column("seq", BigInteger, nullable=False),
    Column("entry_hash", LargeBinary, nullable=False),
    Column("s3_key", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    CheckConstraint("length(entry_hash) = 32", name="anchors_entry_hash_len"),
    Index("anchors_chain_seq", "chain_key", "seq"),
)

TENANT_TABLES = ("idempotency_keys", "ledger_entries")
APPEND_ONLY_TABLES = ("ledger_entries", "audit_log", "anchors")
outbox_table = metadata.tables["outbox"]
