# ruff: noqa: S608 - test SQL is built from constants and generated ids only
"""Append-only is enforced by the database (CLAUDE.md invariant 8): grants and triggers."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.jobs import anchor_chains
from directupi_common.testing import temporary_database
from tests.helpers import IDS, Harness, make_event, order_event
from tests.integration.conftest import migrate

pytestmark = pytest.mark.integration
TABLES = ("ledger_entries", "audit_log", "anchors")
INSERT_ROW = (
    "INSERT INTO ledger_entries (merchant_id, livemode, entry_type, ref_id, source_event_id, "
    "payload_hash, payload, occurred_at, recorded_at, prev_hash, entry_hash) VALUES "
    "('{mid}', false, 't', 'r', '{evt}', decode(repeat('00', 32), 'hex'), '{{}}', now(), now(), "
    "{prev}, decode(repeat('01', 32), 'hex'))"
)


async def _seed(h: Harness) -> str:
    mid = IDS.new("mer")
    await h.deliver(order_event(mid))
    await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, mid))
    return mid


async def _run_as_runtime(h: Harness, sql: str) -> None:
    async with h.db.app.begin() as conn:
        await conn.execute(text(sql))


def _statements(table: str) -> tuple[str, str, str]:
    update = (
        "UPDATE anchors SET s3_key = 'x'"
        if table == "anchors"
        else (f"UPDATE {table} SET ref_id = 'tampered'")
    )
    return update, f"DELETE FROM {table}", f"TRUNCATE {table}"


async def test_runtime_role_cannot_update_delete_or_truncate(h: Harness) -> None:
    await _seed(h)
    assert await anchor_chains(h.svc) == 2  # anchors need rows to attack
    for table in TABLES:
        for sql in _statements(table):
            with pytest.raises(ProgrammingError, match="permission denied"):
                await _run_as_runtime(h, sql)
    for sql in ("DELETE FROM chain_heads", "TRUNCATE chain_heads"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            await _run_as_runtime(h, sql)


async def test_runtime_role_keeps_only_insert_and_select(h: Harness) -> None:
    await _seed(h)
    async with h.db.app.begin() as conn:
        privileges = (
            await conn.execute(
                text(
                    "SELECT t, p, has_table_privilege(current_user, t, p) FROM "
                    "unnest(ARRAY['ledger_entries','audit_log','anchors']) t, "
                    "unnest(ARRAY['INSERT','SELECT','UPDATE','DELETE','TRUNCATE']) p"
                )
            )
        ).all()
    assert {(t, p) for t, p, ok in privileges if ok} == {
        (t, p) for t in TABLES for p in ("INSERT", "SELECT")
    }


@pytest.mark.parametrize("table", ["ledger_entries", "audit_log"])
async def test_triggers_fire_even_for_the_owner_and_superuser(h: Harness, table: str) -> None:
    await _seed(h)
    for sql in _statements(table):
        with pytest.raises(DBAPIError, match="append-only"):
            await h.admin_exec(sql)
    assert "tampered" not in [r.ref_id for r in await h.rows(f"SELECT ref_id FROM {table}")]


async def test_anchors_and_chain_head_are_protected_from_the_owner_too(h: Harness) -> None:
    await _seed(h)
    await anchor_chains(h.svc)
    for sql in (*_statements("anchors"), "DELETE FROM chain_heads", "TRUNCATE chain_heads"):
        with pytest.raises(DBAPIError, match="append-only"):
            await h.admin_exec(sql)
    await h.admin_exec("UPDATE chain_heads SET updated_at = updated_at")  # the pointer may move


async def test_hash_columns_must_be_32_bytes_and_a_chain_cannot_fork(h: Harness) -> None:
    mid = await _seed(h)
    short = INSERT_ROW.format(mid=mid, evt="evt_x", prev="decode('00', 'hex')")
    with pytest.raises(DBAPIError, match="ledger_entries_prev_hash_len"):
        await h.admin_exec(short)
    first = (await h.rows("SELECT prev_hash FROM ledger_entries ORDER BY seq LIMIT 1"))[0]
    fork = INSERT_ROW.format(
        mid=mid, evt="evt_fork", prev=f"decode('{bytes(first.prev_hash).hex()}', 'hex')"
    )
    with pytest.raises(DBAPIError, match="ledger_entries_no_fork"):
        await h.admin_exec(fork)


async def test_migration_revokes_grants_from_public_and_other_roles(admin_dsn: str) -> None:
    """Default privileges (like the local init.sql) hand every new table to PUBLIC and to a named
    role; the migration must take UPDATE/DELETE/TRUNCATE away again but leave INSERT/SELECT."""
    role = "du_grantee_" + IDS.new("req")[-8:].lower()
    seen: dict[tuple[str, str, str], bool] = {}

    async def setup(conn: AsyncConnection) -> None:
        await conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
        await conn.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO PUBLIC, "{role}"'
            )
        )
        await migrate(conn)
        for table in (*TABLES, "chain_heads"):
            for priv in ("UPDATE", "DELETE", "TRUNCATE", "INSERT", "SELECT"):
                named = await conn.execute(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": role, "t": table, "p": priv},
                )
                seen[("role", table, priv)] = bool(named.scalar_one())
                public = await conn.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a WHERE "
                        "c.relname = :t AND a.grantee = 0 AND a.privilege_type = :p)"
                    ),
                    {"t": table, "p": priv},
                )
                seen[("public", table, priv)] = bool(public.scalar_one())

    root = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with temporary_database(admin_dsn, setup):
            pass
    finally:
        async with root.connect() as conn:
            await conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        await root.dispose()
    for who in ("role", "public"):
        for table in TABLES:
            for priv in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not seen[(who, table, priv)], (who, table, priv)
        assert not seen[(who, "chain_heads", "DELETE")]
        assert not seen[(who, "chain_heads", "TRUNCATE")]
    for table in TABLES:
        assert seen[("role", table, "INSERT")] and seen[("role", table, "SELECT")]
    assert seen[("role", "chain_heads", "UPDATE")]
