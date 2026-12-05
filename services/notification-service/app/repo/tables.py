"""notification_db tables. Tenant tables carry merchant_id + livemode and get RLS in migration 0001.
`notification_preferences` and `send_log` are keyed by user (a person can belong to several
merchants and their inbox limit is theirs), carry no PII and have no RLS."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from directupi_common.db import add_standard_tables
from directupi_common.scheduler import add_scheduler_table

metadata = MetaData()
add_standard_tables(metadata)
add_scheduler_table(metadata)
outbox_table = metadata.tables["outbox"]
ts = DateTime(timezone=True)

# One row per thing that must be said to some roles of a merchant. Recipients are resolved from
# identity-service when the intent is expanded (so a directory outage never loses a notice).
intents = Table(
    "notification_intents",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("category", Text, nullable=False),
    Column("template", Text, nullable=False),
    Column("dedupe_key", Text, nullable=False, unique=True),
    Column("roles", ARRAY(Text), nullable=False),
    # Template variables: already masked / non-secret, never raw event payloads.
    Column("variables", JSONB, nullable=False),
    Column("status", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("last_error", Text),
    Column("created_at", ts, nullable=False),
    CheckConstraint("status IN ('queued','expanded','failed')", name="intents_status"),
    CheckConstraint(
        "category IN ('security','attention','adapter','webhooks')", name="intents_category"
    ),
)

# One row per email to one person. The address is not stored: it is fetched from identity-service
# at send time (no PII at rest here, and an address change is honoured).
notifications = Table(
    "notifications",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("category", Text, nullable=False),
    Column("template", Text, nullable=False),
    Column("dedupe_key", Text, nullable=False, unique=True),
    Column("user_id", Text, nullable=False),
    Column("variables", JSONB, nullable=False),
    Column("status", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", ts, nullable=False),
    Column("sent_at", ts),
    Column("last_error", Text),
    Column("created_at", ts, nullable=False),
    CheckConstraint(
        "status IN ('queued','sent','failed','suppressed')", name="notifications_status"
    ),
    CheckConstraint(
        "category IN ('security','attention','adapter','webhooks')", name="notifications_category"
    ),
)

# Events waiting to be summed up into one digest (attention cases, failed webhook deliveries).
batch_items = Table(
    "batch_items",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("batch_key", Text, nullable=False),
    Column("event_id", Text, nullable=False, unique=True),
    Column("item", JSONB, nullable=False),
    Column("created_at", ts, nullable=False),
    Column("flushed_at", ts),
    Index("batch_items_open", "merchant_id", "livemode", "batch_key", "created_at"),
)

# Adapter health per connection, so "degraded for 5 minutes" is judged on what is true then.
adapter_incidents = Table(
    "adapter_incidents",
    metadata,
    Column("merchant_id", Text, primary_key=True),
    Column("livemode", Boolean, primary_key=True),
    Column("connection_id", Text, primary_key=True),
    Column("adapter", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("degraded_event_id", Text, nullable=False),
    Column("degraded_at", ts, nullable=False),
    Column("recovered_at", ts),
    Column("notified_at", ts),
)

preferences = Table(
    "notification_preferences",
    metadata,
    Column("user_id", Text, primary_key=True),
    Column("attention", Boolean, nullable=False, server_default="true"),
    Column("adapter", Boolean, nullable=False, server_default="true"),
    Column("webhooks", Boolean, nullable=False, server_default="true"),
    Column("updated_at", ts, nullable=False),
)

# Non-security sends per person, for the hourly limit. Opaque user id and time only.
send_log = Table(
    "send_log",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Text, nullable=False),
    Column("at", ts, nullable=False),
    Index("send_log_user_at", "user_id", "at"),
)

TENANT_TABLES = (
    "idempotency_keys",
    "notification_intents",
    "notifications",
    "batch_items",
    "adapter_incidents",
)
