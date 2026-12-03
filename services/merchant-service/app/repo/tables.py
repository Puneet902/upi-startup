"""merchant_db tables (docs/03 §6). Tenant tables carry merchant_id (+ livemode where the data is
per mode) and get RLS in migration 0001."""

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
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY

from directupi_common.db import add_standard_tables

metadata = MetaData()
add_standard_tables(metadata)
ts = DateTime(timezone=True)

# The business profile is the same in test and live mode.
merchants = Table(
    "merchants",
    metadata,
    Column("id", Text, primary_key=True),
    Column("display_name", Text, nullable=False),
    Column("legal_name", Text),
    Column("mcc", Text),
    Column("gstin", Text),
    Column("support_email", Text),
    Column("support_phone", Text),
    Column("status", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("created_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint(
        "status IN ('pending_kyc','active','restricted','suspended','closed')",
        name="merchants_status",
    ),
)

settings = Table(
    "settings",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("auto_confirm_cap_paise", BigInteger, nullable=False),
    Column("device_cap_paise", BigInteger, nullable=False),
    Column("order_expiry_seconds", Integer, nullable=False),
    Column("max_order_paise", BigInteger, nullable=False),
    # reference | unique_amount: set by the connected source's capabilities (M6), not by the API.
    Column("matching_mode", Text, nullable=False, server_default="reference"),
    Column("allowed_domains", ARRAY(Text), nullable=False, server_default="{}"),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("updated_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode"),
    CheckConstraint("auto_confirm_cap_paise BETWEEN 100 AND 10000000", name="settings_auto_cap"),
    CheckConstraint("device_cap_paise BETWEEN 0 AND 200000", name="settings_device_cap"),
    CheckConstraint("order_expiry_seconds BETWEEN 120 AND 86400", name="settings_expiry"),
    CheckConstraint("max_order_paise BETWEEN 100 AND 50000000", name="settings_max_order"),
    CheckConstraint("matching_mode IN ('reference','unique_amount')", name="settings_mode"),
)

payees = Table(
    "payees",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("vpa_encrypted", LargeBinary, nullable=False),
    Column("vpa_hash", Text, nullable=False),
    Column("vpa_masked", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_by", Text, nullable=False),
    Column("verified_at", ts),
    Column("active_from", ts, nullable=False),  # earliest activation (added + 24 h in live mode)
    Column("activated_at", ts),
    Column("removed_at", ts),
    Column("created_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint(
        "status IN ('pending_verification','verified','active','retired','removed')",
        name="payees_status",
    ),
    Index(
        "payees_one_active",
        "merchant_id",
        "livemode",
        unique=True,
        postgresql_where=text("status = 'active'"),
    ),
    Index(
        "payees_unique_vpa",
        "merchant_id",
        "livemode",
        "vpa_hash",
        unique=True,
        postgresql_where=text("status <> 'removed'"),
    ),
)

ID_TABLES = ("merchants",)  # RLS keyed on id = app.merchant_id
TENANT_TABLES = ("idempotency_keys", "settings", "payees")
outbox_table = metadata.tables["outbox"]
