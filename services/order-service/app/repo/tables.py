"""order_db tables (docs/03 §2, with the deliberate differences recorded in the order spec §4).
Tenant tables carry merchant_id + livemode and get RLS in migration 0001."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from directupi_common.db import add_standard_tables
from directupi_common.scheduler import add_scheduler_table

metadata = MetaData()
add_standard_tables(metadata)
add_scheduler_table(metadata)
ts = DateTime(timezone=True)

STATUSES = (
    "created",
    "awaiting_payment",
    "confirming",
    "paid",
    "expired",
    "cancelled",
    "needs_attention",
)
_STATUS_LIST = ",".join(f"'{s}'" for s in STATUSES)

orders = Table(
    "orders",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("tr", Text, nullable=False, unique=True),  # our UPI transaction reference
    Column("reference", Text, nullable=False),  # the merchant's reference
    Column("amount_paise", BigInteger, nullable=False),
    Column("payable_amount_paise", BigInteger, nullable=False),
    Column("currency", Text, nullable=False, server_default="INR"),
    # Frozen payee: the clear VPA only ever lives encrypted (AAD `order.payee_vpa:<order_id>`).
    Column("payee_id", Text, nullable=False),
    Column("payee_vpa_encrypted", LargeBinary, nullable=False),
    Column("payee_vpa_hash", Text, nullable=False),
    Column("payee_vpa_masked", Text, nullable=False),
    Column("payee_name", Text, nullable=False),
    # Frozen with the order so its UPI intent never changes: `pn` and `mc` parameters.
    Column("merchant_display_name", Text, nullable=False),
    Column("mcc", Text),
    Column("status", Text, nullable=False, server_default="created"),
    Column("description", Text),
    Column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("customer", JSONB),
    Column("return_url", Text),
    Column("checkout_token_hash", LargeBinary, nullable=False, unique=True),
    Column("expires_at", ts, nullable=False),
    Column("paid_at", ts),
    Column("match_id", Text, unique=True),
    Column("utr", Text),
    Column("trust_tier", Text),
    Column("match_method", Text),
    Column("payer_vpa_masked", Text),
    Column("attention_reason", Text),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("created_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint("amount_paise BETWEEN 100 AND 50000000", name="orders_amount"),
    CheckConstraint(
        "payable_amount_paise >= amount_paise AND payable_amount_paise <= amount_paise + 99",
        name="orders_payable",
    ),
    CheckConstraint("currency = 'INR'", name="orders_currency"),
    CheckConstraint(f"status IN ({_STATUS_LIST})", name="orders_status"),
    # Paid always has its evidence (CLAUDE.md invariant 2, defence in depth).
    CheckConstraint(
        "status <> 'paid' OR (match_id IS NOT NULL AND utr IS NOT NULL AND paid_at IS NOT NULL)",
        name="orders_paid_has_match",
    ),
    CheckConstraint(
        "status <> 'needs_attention' OR attention_reason IS NOT NULL", name="orders_attention"
    ),
    Index(
        "orders_ref_active",
        "merchant_id",
        "livemode",
        "reference",
        unique=True,
        postgresql_where=text("status <> 'cancelled'"),
    ),
    # A UTR confirms at most one order per merchant and mode (invariant 4).
    Index("orders_utr", "merchant_id", "livemode", "utr", unique=True),
    Index("orders_listing", "merchant_id", "livemode", "id"),
)

order_transitions = Table(
    "order_transitions",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("order_id", Text, ForeignKey("orders.id"), nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("from_status", Text),
    Column("to_status", Text, nullable=False),
    Column("cause_event_id", Text),
    Column("actor", Text),
    Column("at", ts, nullable=False),
    CheckConstraint(f"to_status IN ({_STATUS_LIST})", name="transitions_to"),
    Index("order_transitions_order", "order_id", "id"),
)

# Unique-amount allocation: payable = base + offset (1..99). No two live slots of a merchant and
# mode may share a payable amount, whatever their base amounts, so a credit's amount alone
# identifies one order.
amount_slots = Table(
    "amount_slots",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("base_amount_paise", BigInteger, nullable=False),
    Column("offset_paise", SmallInteger, nullable=False),
    Column("payable_amount_paise", BigInteger, nullable=False),
    Column("order_id", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode", "base_amount_paise", "offset_paise"),
    UniqueConstraint(
        "merchant_id", "livemode", "payable_amount_paise", name="amount_slots_payable"
    ),
    CheckConstraint("offset_paise BETWEEN 1 AND 99", name="amount_slots_offset"),
    CheckConstraint(
        "payable_amount_paise = base_amount_paise + offset_paise", name="amount_slots_sum"
    ),
    Index("amount_slots_order", "order_id"),
)

utr_claims = Table(
    "utr_claims",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_id", Text, ForeignKey("orders.id"), nullable=False),
    Column("utr", Text, nullable=False),
    Column("created_at", ts, nullable=False),
    Index("utr_claims_order", "order_id"),
)

# Routing only (token hash -> tenant + order), like scheduled_jobs: the public checkout has no
# tenant context, so it finds the order's tenant here and then reads the order under RLS. Holds no
# PII and only a hash of the token, so it has no RLS.
checkout_routes = Table(
    "checkout_routes",
    metadata,
    Column("token_hash", LargeBinary, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_id", Text, nullable=False),
)

# --- projections of merchant-service events (per mode, standard tenant RLS) ---
merchant_profiles = Table(
    "merchant_profiles",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("mcc", Text),
    Column("status", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode"),
)

merchant_settings = Table(
    "merchant_settings",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("order_expiry_seconds", Integer, nullable=False),
    Column("max_order_paise", BigInteger, nullable=False),
    Column("matching_mode", Text, nullable=False),
    Column("allowed_domains", ARRAY(Text), nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode"),
    CheckConstraint("matching_mode IN ('reference','unique_amount')", name="settings_mode"),
)

# The one active payee per merchant and mode. The VPA is re-encrypted under our own field key.
active_payees = Table(
    "active_payees",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("payee_id", Text, nullable=False),
    Column("vpa_encrypted", LargeBinary, nullable=False),
    Column("vpa_hash", Text, nullable=False),
    Column("vpa_masked", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("updated_at", ts, nullable=False),  # the activating event's time
    PrimaryKeyConstraint("merchant_id", "livemode"),
)

# payee.removed can overtake payee.activated (separate consumers): remember removed payees so a
# late activation can never bring one back.
removed_payees = Table(
    "removed_payees",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("payee_id", Text, nullable=False),
    Column("removed_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode", "payee_id"),
)

TENANT_TABLES = (
    "idempotency_keys",
    "orders",
    "order_transitions",
    "amount_slots",
    "utr_claims",
    "merchant_profiles",
    "merchant_settings",
    "active_payees",
    "removed_payees",
)
outbox_table = metadata.tables["outbox"]
