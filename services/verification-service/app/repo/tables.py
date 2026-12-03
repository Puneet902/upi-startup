"""verification_db tables (docs/03 §3). Every tenant table carries merchant_id + livemode and gets
RLS in migration 0001. `scheduled_jobs` (routing data only), `outbox` and `inbox` have no RLS."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY

from directupi_common.db import add_standard_tables
from directupi_common.scheduler import add_scheduler_table

metadata = MetaData()
add_standard_tables(metadata)
add_scheduler_table(metadata)
ts = DateTime(timezone=True)

# Every callback body that passed its signature check, encrypted, before anything is derived from
# it. The unique key is the replay protection.
raw_evidence = Table(
    "raw_evidence",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("connection_id", Text, nullable=False),
    Column("adapter", Text, nullable=False),
    Column("source_event_id", Text, nullable=False),
    Column("body_encrypted", LargeBinary, nullable=False),
    Column("body_sha256", LargeBinary, nullable=False),
    Column("signature_valid", Boolean, nullable=False),
    Column("received_at", ts, nullable=False),
    Column("delete_after", ts, nullable=False),
    UniqueConstraint("adapter", "connection_id", "source_event_id", name="raw_evidence_source"),
    CheckConstraint("signature_valid", name="raw_evidence_signed"),
)

credits = Table(
    "credits",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("connection_id", Text, nullable=False),
    Column("adapter", Text, nullable=False),
    Column("trust_tier", Text, nullable=False),
    Column("utr", Text, nullable=False),
    Column("amount_paise", BigInteger, nullable=False),
    Column("payee_vpa_hash", Text, nullable=False),
    Column("payee_vpa_masked", Text, nullable=False),
    Column("payer_vpa_masked", Text),
    Column("reference_tr", Text),
    Column("credited_at", ts, nullable=False),
    Column("observed_at", ts, nullable=False),
    Column("source_event_id", Text, nullable=False),
    Column("lookup_confirmed", Boolean, nullable=False, server_default="false"),
    Column("payee_mismatch", Boolean, nullable=False, server_default="false"),
    Column("conflict", Boolean, nullable=False, server_default="false"),
    Column("evidence_ids", ARRAY(Text), nullable=False),
    Column("created_at", ts, nullable=False),
    UniqueConstraint("merchant_id", "livemode", "utr", name="credits_utr"),
    CheckConstraint("amount_paise > 0", name="credits_amount_positive"),
    CheckConstraint(
        "trust_tier IN ('bank_verified','provider_verified','device_observed','simulated')",
        name="credits_trust_tier",
    ),
    Index("credits_reference_tr", "merchant_id", "livemode", "reference_tr"),
)

# The simulator's "provider ledger": what the fake bank says happened. Test mode only.
sim_payments = Table(
    "sim_payments",
    metadata,
    Column("id", Text, primary_key=True),
    Column("simulation_id", Text, nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_id", Text, nullable=False),
    Column("tr", Text),
    Column("utr", Text, nullable=False),
    Column("amount_paise", BigInteger, nullable=False),
    Column("payee_vpa_hash", Text, nullable=False),
    Column("payee_vpa_masked", Text, nullable=False),
    Column("payer_vpa_masked", Text),
    Column("credited_at", ts, nullable=False),
    Column("status", Text, nullable=False),
    Column("callback", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    UniqueConstraint("merchant_id", "livemode", "utr", name="sim_payments_utr"),
    CheckConstraint("NOT livemode", name="sim_payments_test_only"),
    CheckConstraint("amount_paise > 0", name="sim_payments_amount_positive"),
    CheckConstraint("status IN ('success','failed')", name="sim_payments_status"),
    CheckConstraint("callback IN ('pending','sent','lost','forged')", name="sim_payments_callback"),
    Index("sim_payments_tr", "merchant_id", "livemode", "tr"),
)

adapter_health = Table(
    "adapter_health",
    metadata,
    Column("connection_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("down_until", ts, nullable=False),
    # True from adapter.health.degraded until adapter.health.recovered has been emitted.
    Column("degraded", Boolean, nullable=False),
    Column("updated_at", ts, nullable=False),
)

# Projection of order.* snapshots (order-service owns the truth). `as_of` = envelope occurred_at:
# an older snapshot never overwrites a newer one.
orders_view = Table(
    "orders_view",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("tr", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("payable_amount_paise", BigInteger, nullable=False),
    Column("payee_vpa_hash", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    Column("expires_at", ts, nullable=False),
    Column("as_of", ts, nullable=False),
    UniqueConstraint("merchant_id", "livemode", "tr", name="orders_view_tr"),
)

# Bounds order lookups: attempts 1..3 are the schedule, 4 is the single extra one a UTR claim may
# trigger, so there are never more than 4 in total.
lookups_done = Table(
    "lookups_done",
    metadata,
    Column("order_id", Text, nullable=False),
    Column("attempt", SmallInteger, nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("done_at", ts, nullable=False),
    Column("result", Text, nullable=False),
    PrimaryKeyConstraint("order_id", "attempt"),
    CheckConstraint("attempt BETWEEN 1 AND 4", name="lookups_done_attempt"),
)

TENANT_TABLES = (
    "idempotency_keys",
    "raw_evidence",
    "credits",
    "sim_payments",
    "adapter_health",
    "orders_view",
    "lookups_done",
)
outbox_table = metadata.tables["outbox"]
