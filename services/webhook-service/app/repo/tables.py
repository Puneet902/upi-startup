"""webhook_db tables (docs/03 §6). Tenant tables carry merchant_id + livemode and get RLS in
migration 0001. `delivery_queue` is routing data only (ids, due time, lease) with no RLS, like the
outbox: the delivery loop claims across tenants from it, then does the real work per tenant."""

from sqlalchemy import (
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
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from directupi_common.db import add_standard_tables

metadata = MetaData()
add_standard_tables(metadata)
ts = DateTime(timezone=True)

endpoints = Table(
    "endpoints",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("url", Text, nullable=False),
    Column("description", Text),
    Column("enabled_events", ARRAY(Text), nullable=False),
    Column("status", Text, nullable=False),
    Column("secret_encrypted", LargeBinary, nullable=False),
    Column("previous_secret_encrypted", LargeBinary),
    Column("previous_secret_expires_at", ts),
    Column("failing_since", ts),
    Column("disabled_reason", Text),
    Column("created_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    CheckConstraint("status IN ('enabled','disabled')", name="endpoints_status"),
    Index("endpoints_tenant", "merchant_id", "livemode", "id"),
)

# Public events (docs/04 §4), stored 30 days. The id is the source event's id, so redelivery of the
# same internal event is idempotent.
events = Table(
    "events",
    metadata,
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("id", Text, nullable=False),
    Column("type", Text, nullable=False),
    Column("envelope", JSONB, nullable=False),
    Column("stored_at", ts, nullable=False),
    PrimaryKeyConstraint("merchant_id", "livemode", "id"),
    Index("events_stored", "merchant_id", "livemode", "stored_at"),
)

deliveries = Table(
    "deliveries",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("endpoint_id", Text, nullable=False),
    Column("event_id", Text, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("attempt", Integer, nullable=False, server_default="0"),
    Column("status", Text, nullable=False),
    Column("next_attempt_at", ts),
    Column("lease_until", ts),
    Column("last_status_code", Integer),
    Column("last_error", Text),
    # Only for synthetic webhook_endpoint.test events, which are not stored in `events`.
    Column("payload", JSONB),
    Column("created_at", ts, nullable=False),
    Column("updated_at", ts, nullable=False),
    UniqueConstraint("endpoint_id", "event_id", name="deliveries_endpoint_event"),
    CheckConstraint(
        "status IN ('pending','delivering','succeeded','failed')", name="deliveries_status"
    ),
    Index("deliveries_tenant", "merchant_id", "livemode", "id"),
)

delivery_queue = Table(
    "delivery_queue",
    metadata,
    Column("delivery_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("endpoint_id", Text, nullable=False),
    Column("due_at", ts, nullable=False),
    Column("lease_until", ts),
    Index("delivery_queue_due", "due_at"),
)

TENANT_TABLES = ("idempotency_keys", "endpoints", "events", "deliveries")
outbox_table = metadata.tables["outbox"]
