"""Tables owned by this service. Tenant tables carry merchant_id + livemode and get RLS in their
migration."""

from sqlalchemy import Boolean, Column, DateTime, MetaData, Table, Text

from directupi_common.db import add_standard_tables

metadata = MetaData()
add_standard_tables(metadata)

# EXAMPLE tables: replace with the real domain.
notes = Table(
    "notes",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("text", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
note_receipts = Table(
    "note_receipts",
    metadata,
    Column("note_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("event_id", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
)
TENANT_TABLES = ("idempotency_keys", "notes", "note_receipts")
