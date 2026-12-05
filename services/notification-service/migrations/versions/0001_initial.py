"""notification_db: standard tables, intents, notifications, batches, preferences and RLS.

Revision ID: 0001
Revises:
"""

import re
from collections.abc import Sequence
from pathlib import Path

from alembic import op

from directupi_common.db import disable_tenant_rls_sql, enable_tenant_rls_sql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = [
    "adapter_incidents",
    "batch_items",
    "idempotency_keys",
    "inbox",
    "notification_intents",
    "notification_preferences",
    "notifications",
    "outbox",
    "scheduled_jobs",
    "send_log",
]
# outbox, inbox and scheduled_jobs hold routing data only; preferences and send_log are per user
# (no tenant) and carry no PII.
TENANT_TABLES = [
    "adapter_incidents",
    "batch_items",
    "idempotency_keys",
    "notification_intents",
    "notifications",
]


def _ident(name: str) -> str:
    if not re.fullmatch(r"[a-z_]{1,63}", name):
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


def _schema() -> list[str]:
    """Frozen DDL for this revision (0001_initial.sql)."""
    text = Path(__file__).with_suffix(".sql").read_text("utf-8")
    lines = [ln for ln in text.splitlines() if not ln.startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def upgrade() -> None:
    for stmt in _schema():
        op.execute(stmt)
    for table in TENANT_TABLES:
        for stmt in enable_tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in TENANT_TABLES:
        for stmt in disable_tenant_rls_sql(table):
            op.execute(stmt)
    for table in reversed(TABLES):
        drop = f"DROP TABLE {_ident(table)}"
        op.execute(drop)  # nosemgrep: sql-built-from-strings
