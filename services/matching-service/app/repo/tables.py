"""matching_db tables (docs/03 §4 plus projections of other services' data). Tenant tables carry
merchant_id + livemode and get RLS in migration 0001. `outbox`, `inbox` and `scheduled_jobs` carry
routing data only and have none."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from directupi_common.db import add_standard_tables
from directupi_common.scheduler import add_scheduler_table

metadata = MetaData()
add_standard_tables(metadata)
add_scheduler_table(metadata)
ts = DateTime(timezone=True)

TIERS = "('bank_verified','provider_verified','device_observed','simulated')"
REASONS = (
    "('unmatched_credit','ambiguous','amount_mismatch','late_payment','duplicate_credit',"
    "'needs_approval','security_review','cancelled_but_paid','conflict')"
)
OPEN_CASE = "status IN ('open','pending_checker')"

# Every match is a confirmation. The three UNIQUE constraints are the database's guarantee that an
# order is confirmed once and a UTR confirms one order (CLAUDE.md invariant 4).
matches = Table(
    "matches",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_id", Text, nullable=False, unique=True),
    Column("credit_id", Text, nullable=False, unique=True),
    Column("utr", Text, nullable=False),
    Column("method", Text, nullable=False),
    Column("trust_tier", Text, nullable=False),
    Column("decided_by", Text, nullable=False),
    Column("decided_at", ts, nullable=False),
    Column("reversed_at", ts),
    UniqueConstraint("merchant_id", "livemode", "utr", name="matches_utr_once"),
    CheckConstraint("method IN ('reference','unique_amount','manual')", name="matches_method"),
    CheckConstraint(f"trust_tier IN {TIERS}", name="matches_tier"),
)

attention_cases = Table(
    "attention_cases",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("reason", Text, nullable=False),
    Column("order_id", Text),
    Column("credit_id", Text),
    Column("amount_paise", BigInteger),
    Column("status", Text, nullable=False, server_default="open"),
    Column("maker_user_id", Text),
    Column("maker_decision", JSONB),
    Column("checker_user_id", Text),
    Column("resolution", JSONB),
    Column("created_at", ts, nullable=False),
    Column("resolved_at", ts),
    CheckConstraint(f"reason IN {REASONS}", name="cases_reason"),
    CheckConstraint("status IN ('open','pending_checker','resolved')", name="cases_status"),
    CheckConstraint(
        "checker_user_id IS NULL OR checker_user_id <> maker_user_id", name="cases_maker_checker"
    ),
    # A credit has at most one unresolved case per reason: redeliveries and re-runs cannot pile up.
    Index(
        "cases_one_open_per_reason",
        "credit_id",
        "reason",
        unique=True,
        postgresql_where=text(OPEN_CASE),
    ),
    Index("cases_queue", "merchant_id", "livemode", "status", "id"),
    Index("cases_credit", "credit_id"),
    Index("cases_order", "order_id"),
)

utr_claims = Table(
    "utr_claims",
    metadata,
    Column("id", Text, primary_key=True),  # the claim id from order-service
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_id", Text, nullable=False),
    Column("utr", Text, nullable=False),
    Column("ip_hash", LargeBinary),
    Column("created_at", ts, nullable=False),
    Column("outcome", Text),
    CheckConstraint("outcome IN ('found_credit','no_credit_yet')", name="claims_outcome"),
    Index("claims_utr", "merchant_id", "livemode", "utr"),
)

# Latest state of each credit seen on credit.observed (verification-service). Flags only move
# false -> true; amount, utr and reference never change after the first insert.
credits_view = Table(
    "credits_view",
    metadata,
    Column("credit_id", Text, primary_key=True),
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
    Column("lookup_confirmed", Boolean, nullable=False),
    Column("payee_mismatch", Boolean, nullable=False),
    Column("conflict", Boolean, nullable=False),
    Column("first_seen_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint("amount_paise > 0", name="credits_amount"),
    CheckConstraint(f"trust_tier IN {TIERS}", name="credits_tier"),
    Index("credits_utr", "merchant_id", "livemode", "utr"),
    Index("credits_tr", "merchant_id", "livemode", "reference_tr"),
)

# Latest order snapshot per order (order-service order.* events); as_of = envelope time, an older
# event never overwrites a newer one.
orders_view = Table(
    "orders_view",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("tr", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("amount_paise", BigInteger, nullable=False),
    Column("payable_amount_paise", BigInteger, nullable=False),
    Column("payee_vpa_hash", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    Column("expires_at", ts, nullable=False),
    Column("as_of", ts, nullable=False),
    Index("orders_tr", "merchant_id", "livemode", "tr"),
    Index("orders_payable", "merchant_id", "livemode", "payable_amount_paise"),
)

# From merchant.settings.updated; no row means platform defaults (`Caps()`).
merchant_caps = Table(
    "merchant_caps",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("auto_confirm_cap_paise", BigInteger, nullable=False),
    Column("device_cap_paise", BigInteger, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode"),
)

TENANT_TABLES = (
    "idempotency_keys",
    "matches",
    "attention_cases",
    "utr_claims",
    "credits_view",
    "orders_view",
    "merchant_caps",
)
outbox_table = metadata.tables["outbox"]
