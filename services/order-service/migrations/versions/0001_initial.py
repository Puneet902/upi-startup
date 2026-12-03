"""order_db: standard tables, orders and friends, RLS and the order integrity triggers.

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
    "active_payees",
    "amount_slots",
    "checkout_routes",
    "idempotency_keys",
    "inbox",
    "merchant_profiles",
    "merchant_settings",
    "orders",  # parents before children: downgrade drops in reverse
    "order_transitions",
    "outbox",
    "removed_payees",
    "scheduled_jobs",
    "utr_claims",
]
# Tables with RLS keyed on merchant_id + livemode. outbox, inbox, scheduled_jobs and
# checkout_routes hold only routing data (no PII, no tenant reads) and have none.
TENANT_TABLES = [
    "active_payees",
    "amount_slots",
    "idempotency_keys",
    "merchant_profiles",
    "merchant_settings",
    "order_transitions",
    "orders",
    "removed_payees",
    "utr_claims",
]
# The state machine (docs/05 §3) as (from, to). A unit test asserts this equals
# app.domain.states.ALLOWED; the trigger below enforces it for every writer, whatever the code.
TRANSITIONS = [
    ("created", "awaiting_payment"),
    ("created", "expired"),
    ("created", "cancelled"),
    ("awaiting_payment", "confirming"),
    ("awaiting_payment", "paid"),
    ("awaiting_payment", "needs_attention"),
    ("awaiting_payment", "expired"),
    ("awaiting_payment", "cancelled"),
    ("confirming", "paid"),
    ("confirming", "needs_attention"),
    ("expired", "needs_attention"),
    ("cancelled", "needs_attention"),
    ("needs_attention", "paid"),
    ("needs_attention", "expired"),
    ("needs_attention", "cancelled"),
]
# Columns that never change after insert (order spec §5: amount and payee are immutable). The
# payee VPA ciphertext is left out on purpose: key rotation re-encrypts it; the hash, mask, id and
# name pin the identity.
IMMUTABLE = [
    "id",
    "merchant_id",
    "livemode",
    "tr",
    "reference",
    "amount_paise",
    "payable_amount_paise",
    "currency",
    "payee_id",
    "payee_vpa_hash",
    "payee_vpa_masked",
    "payee_name",
    "checkout_token_hash",
    "created_at",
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


def _transition_trigger() -> list[str]:
    pairs = ", ".join(f"('{a}','{b}')" for a, b in TRANSITIONS)  # constants above, never input
    function = f"""
CREATE FUNCTION orders_check_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = OLD.status THEN
    RETURN NEW;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM (VALUES {pairs}) AS allowed(from_status, to_status)
    WHERE allowed.from_status = OLD.status AND allowed.to_status = NEW.status
  ) THEN
    RAISE EXCEPTION 'illegal order transition % -> %', OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$"""  # noqa: S608
    trigger = (
        "CREATE TRIGGER orders_status_guard BEFORE UPDATE OF status ON orders "
        "FOR EACH ROW EXECUTE FUNCTION orders_check_transition()"
    )
    return [function, trigger]


def _immutable_trigger() -> list[str]:
    changed = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in IMMUTABLE)
    function = f"""
CREATE FUNCTION orders_check_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF {changed} THEN
    RAISE EXCEPTION 'order amount, payee and identifiers are immutable'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$"""
    trigger = (
        "CREATE TRIGGER orders_immutable_guard BEFORE UPDATE ON orders "
        "FOR EACH ROW EXECUTE FUNCTION orders_check_immutable()"
    )
    return [function, trigger]


def upgrade() -> None:
    for stmt in _schema():
        op.execute(stmt)
    for table in TENANT_TABLES:
        for stmt in enable_tenant_rls_sql(table):
            op.execute(stmt)
    for stmt in [*_transition_trigger(), *_immutable_trigger()]:
        op.execute(stmt)  # nosemgrep: sql-built-from-strings - constants only


def downgrade() -> None:
    op.execute("DROP TRIGGER orders_immutable_guard ON orders")
    op.execute("DROP TRIGGER orders_status_guard ON orders")
    op.execute("DROP FUNCTION orders_check_immutable()")
    op.execute("DROP FUNCTION orders_check_transition()")
    for table in TENANT_TABLES:
        for stmt in disable_tenant_rls_sql(table):
            op.execute(stmt)
    for table in reversed(TABLES):
        drop = f"DROP TABLE {_ident(table)}"
        op.execute(drop)  # nosemgrep: sql-built-from-strings
