"""The database enforces the order rules on its own: even a bug (or a human with psql) cannot make
an illegal transition, change an amount or the payee, or mark an order paid without evidence."""

import secrets
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.domain.states import ALLOWED, Status
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness

pytestmark = pytest.mark.integration

EVIDENCE = {
    "paid": ", match_id=:m, utr=:u, paid_at=now()",
    "needs_attention": ", attention_reason='conflict'",
}


async def seed(db: TemporaryDatabase, status: str, merchant_id: str | None = None) -> str:
    """A raw order row in `status` (inserted as created, then forced there)."""
    oid = IDS.new("ord")
    async with db.admin.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO orders (id, merchant_id, livemode, tr, reference, amount_paise, "
                "payable_amount_paise, payee_id, payee_vpa_encrypted, payee_vpa_hash, "
                "payee_vpa_masked, payee_name, merchant_display_name, status, checkout_token_hash, "
                "expires_at, created_at, updated_at, attention_reason, match_id, utr, paid_at) "
                "VALUES (:id, :mid, false, :tr, :ref, 1000, 1000, 'pye_x', '\\x00', 'h', 'm', 'n', "
                "'d', :st, :tok, now(), now(), now(), :ar, :mat, :utr, :pa)"
            ),
            {
                "id": oid,
                "mid": merchant_id or IDS.new("mer"),
                "tr": "DU" + secrets.token_hex(6).upper(),
                "ref": oid,
                "st": status,
                "tok": secrets.token_bytes(32),
                "ar": "conflict" if status == "needs_attention" else None,
                "mat": "M1" + oid if status == "paid" else None,
                "utr": "U" + oid if status == "paid" else None,
                "pa": datetime(2026, 12, 3, 10, 0, tzinfo=UTC) if status == "paid" else None,
            },
        )
    return oid


async def try_update(db: TemporaryDatabase, oid: str, sets: str, **params: Any) -> bool:
    try:
        async with db.admin.begin() as conn:
            stmt = f"UPDATE orders SET {sets} WHERE id=:id"  # noqa: S608
            await conn.execute(text(stmt), {"id": oid, **params})
    except (IntegrityError, DBAPIError):
        return False
    return True


async def test_the_sql_transition_table_equals_the_domain_table(db: TemporaryDatabase) -> None:
    """Try all 49 (from, to) pairs against the real trigger."""
    for frm in Status:
        for to in Status:
            if frm == to:
                continue
            oid = await seed(db, frm.value)
            sets = "status=:to" + EVIDENCE.get(to.value, "").replace(":m", f"'M2{oid}'").replace(
                ":u", f"'U2{oid}'"
            )
            ok = await try_update(db, oid, sets, to=to.value)
            assert ok == (to in ALLOWED[frm]), (frm, to)


async def test_raw_paid_to_cancelled_raises(db: TemporaryDatabase) -> None:
    oid = await seed(db, "paid")
    assert not await try_update(db, oid, "status='cancelled'")
    async with db.admin.connect() as conn:
        assert (
            await conn.execute(text("SELECT status FROM orders WHERE id=:i"), {"i": oid})
        ).scalar_one() == "paid"


@pytest.mark.parametrize(
    "sets",
    [
        "amount_paise=2000",
        "payable_amount_paise=1001",
        "payee_id='pye_other'",
        "payee_vpa_hash='x'",
        "payee_vpa_masked='x'",
        "payee_name='x'",
        "tr='DUAAAAAAAAAAAA'",
        "reference='other'",
        "merchant_id='mer_other'",
        "livemode=true",
        "checkout_token_hash='\\x01'",
    ],
)
async def test_immutable_columns(db: TemporaryDatabase, sets: str) -> None:
    oid = await seed(db, "awaiting_payment")
    assert not await try_update(db, oid, sets)


async def test_mutable_columns_still_update(db: TemporaryDatabase) -> None:
    oid = await seed(db, "awaiting_payment")
    assert await try_update(
        db, oid, "description='ok', version=version+1, payee_vpa_encrypted='\\x02'"
    )


async def test_paid_needs_evidence_and_attention_needs_a_reason(db: TemporaryDatabase) -> None:
    oid = await seed(db, "awaiting_payment")
    assert not await try_update(db, oid, "status='paid'")
    assert not await try_update(db, oid, "status='needs_attention'")


@pytest.mark.parametrize(
    "sets",
    [
        "amount_paise=99",
        "amount_paise=50000001",
        "payable_amount_paise=999",
        "payable_amount_paise=1100",
        "currency='USD'",
        "status='bogus'",
    ],
)
async def test_check_constraints(db: TemporaryDatabase, sets: str) -> None:
    oid = await seed(db, "created")
    assert not await try_update(db, oid, sets)


async def test_a_utr_pays_one_order_per_tenant_and_mode(db: TemporaryDatabase) -> None:
    a = await seed(db, "paid")
    async with db.admin.connect() as conn:
        utr = (
            await conn.execute(text("SELECT utr, merchant_id FROM orders WHERE id=:i"), {"i": a})
        ).one()
    other_merchant = await seed(db, "awaiting_payment")
    assert await try_update(
        db, other_merchant, "utr=:u", u=utr.utr
    )  # another merchant may share the string
    same_merchant = await seed(db, "awaiting_payment", merchant_id=utr.merchant_id)
    assert not await try_update(
        db, same_merchant, "utr=:u", u=utr.utr
    )  # same merchant and mode may not


async def test_rls_hides_other_tenants_rows_from_the_runtime_role(
    h: Harness, db: TemporaryDatabase
) -> None:
    a, b = await h.provision(), await h.provision()
    o = await h.create_order(a)
    from directupi_common.db import TenantContext, tenant_session

    for ctx, expected in (
        (TenantContext(a, False), 1),
        (TenantContext(b, False), 0),
        (TenantContext(a, True), 0),
    ):
        async with tenant_session(h.svc.sessions, ctx) as s:
            for table in ("orders", "order_transitions"):
                n: Any = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()  # noqa: S608
                assert n == (expected if table == "orders" else expected * 2), (ctx, table)
            profiles: Any = (
                await s.execute(text("SELECT count(*) FROM merchant_profiles"))
            ).scalar_one()
            assert profiles == (1 if ctx.livemode is False else 0), ctx
    async with h.svc.sessions() as s:  # no tenant context at all: nothing visible
        assert (await s.execute(text("SELECT count(*) FROM orders"))).scalar_one() == 0
        res: Any = await s.execute(
            text("UPDATE orders SET description='x'")
        )  # and it can touch no row
        assert res.rowcount == 0
    assert o


async def test_downgrade_then_upgrade_is_clean(db: TemporaryDatabase) -> None:
    from alembic import command

    from app.repo.migrations import alembic_config

    def run(sync_conn: object, action: str) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = sync_conn
        if action == "down":
            command.downgrade(cfg, "base")
        else:
            command.upgrade(cfg, "head")

    async with db.admin.begin() as conn:
        await conn.run_sync(run, "down")
        left: Any = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM pg_tables "
                    "WHERE schemaname='public' AND tablename <> 'alembic_version'"
                )
            )
        ).scalar_one()
        assert left == 0
        await conn.run_sync(run, "up")
