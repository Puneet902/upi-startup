"""webhook_db: standard tables, endpoints, events, deliveries, delivery queue and RLS.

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

# NULLIF: an unset or reset setting compares as NULL, so the policy matches nothing (fail closed).
_MERCHANT = "NULLIF(current_setting('app.merchant_id', true), '')"
TABLES = [
    "delivery_queue",
    "deliveries",
    "endpoints",
    "events",
    "idempotency_keys",
    "inbox",
    "outbox",
]
TENANT_TABLES = ["idempotency_keys", "endpoints", "events", "deliveries"]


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
