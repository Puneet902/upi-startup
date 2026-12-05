"""ledger_db: standard tables, ledger_entries, audit_log, chain_heads, anchors; RLS; append-only.
Append-only is enforced three ways (CLAUDE.md invariant 8): row triggers that RAISE on UPDATE and
DELETE, a statement trigger that RAISEs on TRUNCATE, and UPDATE/DELETE/TRUNCATE revoked from
PUBLIC and from every role other than the table owner. The triggers fire for the owner and
superusers too (only `ALTER TABLE ... DISABLE TRIGGER`, which is itself a privileged DDL
statement, bypasses them). `chain_heads` is a working pointer so it may be updated, but never
deleted or truncated. Revision ID: 0001 Revises:"""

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
    "anchors",
    "audit_log",
    "chain_heads",
    "idempotency_keys",
    "inbox",
    "ledger_entries",
    "outbox",
]
TENANT_TABLES = ["idempotency_keys", "ledger_entries"]
APPEND_ONLY = ["ledger_entries", "audit_log", "anchors"]
NO_DELETE = ["chain_heads"]

_FORBID_CHANGE = """
CREATE FUNCTION ledger_forbid_change() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
  RAISE EXCEPTION 'table % is append-only (% refused)', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'insufficient_privilege';
END
$fn$
"""
_FORBID_TRUNCATE_SQL = _FORBID_CHANGE.replace("ledger_forbid_change", "ledger_forbid_truncate")


def _ident(name: str) -> str:
    if not re.fullmatch(r"[a-z_]{1,63}", name):
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


def _schema() -> list[str]:
    """Frozen DDL for this revision (0001_initial.sql)."""
    text = Path(__file__).with_suffix(".sql").read_text("utf-8")
    lines = [ln for ln in text.splitlines() if not ln.startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def revoke_statements() -> list[str]:
    """Take UPDATE/DELETE/TRUNCATE away from PUBLIC and every role except the owner. Also run by
    the integration-test fixture after it grants the temporary role blanket table privileges (the
    test helper grants after migrating; a deployment's default privileges apply at CREATE TABLE
    time, before this runs)."""
    out: list[str] = []
    for tables, privs in (
        (APPEND_ONLY, "UPDATE, DELETE, TRUNCATE"),
        (NO_DELETE, "DELETE, TRUNCATE"),
    ):
        names = ", ".join(f"'{t}'" for t in tables)  # constants above, never input
        kinds = ", ".join(repr(p.strip()) for p in privs.split(","))
        loop = f"LOOP EXECUTE format('REVOKE {privs} ON TABLE %I FROM %s', r.tbl, r.who); END LOOP"
        sql = (
            "DO $do$ DECLARE r record; BEGIN "  # noqa: S608 - constants only, never input
            "FOR r IN SELECT DISTINCT c.relname AS tbl, "
            "CASE WHEN a.grantee = 0 THEN 'PUBLIC' "
            "ELSE quote_ident(pg_get_userbyid(a.grantee)) END AS who "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, "
            "LATERAL aclexplode(c.relacl) a "
            f"WHERE n.nspname = current_schema() AND c.relname IN ({names}) "
            f"AND a.grantee <> c.relowner AND a.privilege_type IN ({kinds}) "
            f"{loop}; END $do$"
        )
        out.append(sql)
        for table in tables:
            out.append(f"REVOKE {privs} ON TABLE {_ident(table)} FROM PUBLIC")
    return out


def upgrade() -> None:
    for stmt in _schema():
        op.execute(stmt)
    for table in TENANT_TABLES:
        for stmt in enable_tenant_rls_sql(table):
            op.execute(stmt)
    op.execute(_FORBID_CHANGE)
    op.execute(_FORBID_TRUNCATE_SQL)
    for table in APPEND_ONLY:
        t = _ident(table)
        op.execute(
            f"CREATE TRIGGER {table}_no_change BEFORE UPDATE OR DELETE ON {t} "  # nosemgrep
            "FOR EACH ROW EXECUTE FUNCTION ledger_forbid_change()"
        )
    for table in [*APPEND_ONLY, *NO_DELETE]:
        t = _ident(table)
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {t} "  # nosemgrep
            "FOR EACH STATEMENT EXECUTE FUNCTION ledger_forbid_truncate()"
        )
    op.execute(
        "CREATE TRIGGER chain_heads_no_delete BEFORE DELETE ON chain_heads "
        "FOR EACH ROW EXECUTE FUNCTION ledger_forbid_change()"
    )
    for stmt in revoke_statements():
        op.execute(stmt)


def downgrade() -> None:
    # Dropping the tables drops their triggers; the append-only tables are only droppable by the
    # owner, which is exactly the authority a downgrade needs.
    for table in TENANT_TABLES:
        for stmt in disable_tenant_rls_sql(table):
            op.execute(stmt)
    for table in reversed(TABLES):
        drop = f"DROP TABLE {_ident(table)}"
        op.execute(drop)  # nosemgrep: sql-built-from-strings
    op.execute("DROP FUNCTION ledger_forbid_change()")
    op.execute("DROP FUNCTION ledger_forbid_truncate()")
