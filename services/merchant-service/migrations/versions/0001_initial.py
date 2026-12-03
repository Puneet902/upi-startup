"""merchant_db: standard tables, merchants, settings, payees and RLS.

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
TABLES = ["idempotency_keys", "inbox", "merchants", "outbox", "payees", "settings"]
TENANT_TABLES = ["idempotency_keys", "settings", "payees"]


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
    # The profile is shared by both modes: keyed on the merchant only. Constant SQL, never input.
    op.execute("ALTER TABLE merchants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE merchants FORCE ROW LEVEL SECURITY")
    policy = (
        f"CREATE POLICY tenant_isolation ON merchants USING (id = {_MERCHANT}) "
        f"WITH CHECK (id = {_MERCHANT})"
    )
    op.execute(policy)  # nosemgrep: sql-built-from-strings


def downgrade() -> None:
    for table in [*TENANT_TABLES, "merchants"]:
        for stmt in disable_tenant_rls_sql(table):
            op.execute(stmt)
    for table in reversed(TABLES):
        drop = f"DROP TABLE {_ident(table)}"
        op.execute(drop)  # nosemgrep: sql-built-from-strings
