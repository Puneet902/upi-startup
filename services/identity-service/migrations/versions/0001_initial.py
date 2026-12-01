"""identity_db: standard tables, identity tables and RLS.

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

# current_setting(..., true) is NULL when unset and '' after a SET LOCAL ends on a pooled conn;
# NULLIF turns '' into NULL so comparisons simply fail (no rows), never error or match.
_MERCHANT = "NULLIF(current_setting('app.merchant_id', true), '')"
_LIVEMODE = "NULLIF(current_setting('app.livemode', true), '')::boolean"
_USER = "NULLIF(current_setting('app.user_id', true), '')"
_KEY = "NULLIF(current_setting('app.key_id', true), '')"
_INVITE = "NULLIF(current_setting('app.invite_token_hash', true), '')"

TABLES = [
    "accounts",
    "idempotency_keys",
    "inbox",
    "jwks_keys",
    "login_attempts",
    "outbox",
    "users",
    "api_keys",
    "email_tokens",
    "invites",
    "login_challenges",
    "memberships",
    "recovery_codes",
    "sessions",
    "totp_secrets",
    "webauthn_credentials",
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


POLICIES = {
    # Keys: the merchant's own keys in the current mode, or exactly one key by id (introspection).
    "api_keys": (
        f"(merchant_id = {_MERCHANT} AND livemode = {_LIVEMODE}) OR id = {_KEY}",
        f"merchant_id = {_MERCHANT} AND livemode = {_LIVEMODE}",
    ),
    # Team membership is the same in test and live mode, so there is no livemode column here.
    "memberships": (
        f"merchant_id = {_MERCHANT} OR user_id = {_USER}",
        f"merchant_id = {_MERCHANT}",
    ),
    "invites": (
        f"merchant_id = {_MERCHANT} OR token_hash = {_INVITE}",
        f"merchant_id = {_MERCHANT}",
    ),
    "accounts": (
        f"id = {_MERCHANT} OR EXISTS (SELECT 1 FROM memberships m "  # noqa: S608 - constants only
        f"WHERE m.merchant_id = accounts.id AND m.user_id = {_USER})",
        f"id = {_MERCHANT}",
    ),
}


def upgrade() -> None:
    for stmt in _schema():
        op.execute(stmt)
    for stmt in enable_tenant_rls_sql("idempotency_keys"):
        op.execute(stmt)
    for table, (using, check) in POLICIES.items():
        t = _ident(table)
        # Table names and policy SQL are constants defined above, never input.
        enable = f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"
        op.execute(enable)  # nosemgrep: sql-built-from-strings
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")  # nosemgrep: sql-built-from-strings
        policy = f"CREATE POLICY tenant_isolation ON {t} USING ({using}) WITH CHECK ({check})"
        op.execute(policy)  # nosemgrep: sql-built-from-strings


def downgrade() -> None:
    for table in POLICIES:
        for stmt in disable_tenant_rls_sql(table):
            op.execute(stmt)
    for stmt in disable_tenant_rls_sql("idempotency_keys"):
        op.execute(stmt)
    for table in reversed(TABLES):
        drop = f"DROP TABLE {_ident(table)}"
        op.execute(drop)  # nosemgrep: sql-built-from-strings
