import asyncio
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.jobs import run_expiry, run_slot_release
from directupi_common.scheduler import run_due
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness

pytestmark = pytest.mark.integration


async def _create(h: Harness, mid: str, ref: str, amount: int = 10_000) -> tuple[int, Any]:
    r = await h.client().post(
        "/orders",
        json={"amount_paise": amount, "reference": ref},
        headers=h.headers(mid),
    )
    return r.status_code, (r.json().get("payable_amount_paise") or r.json()["error"]["code"])


class TestUniqueAmount:
    async def test_reference_mode_has_no_offset(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid, amount_paise=10_000)
        assert o["payable_amount_paise"] == 10_000

    async def test_smallest_free_offset_first(self, h: Harness) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        a = await h.create_order(mid, amount_paise=10_000)
        b = await h.create_order(mid, amount_paise=10_000)
        assert (a["payable_amount_paise"], b["payable_amount_paise"]) == (10_001, 10_002)
        assert a["amount_paise"] == 10_000
        assert "am=100.01" in a["upi_intent_url"]

    async def test_30_concurrent_creates_get_distinct_amounts(self, h: Harness) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        results = await asyncio.gather(*(_create(h, mid, f"C{i}") for i in range(30)))
        assert all(code == 201 for code, _ in results)
        assert sorted(v for _, v in results) == list(range(10_001, 10_031))

    async def test_100th_order_exhausts_the_slots(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        results = await asyncio.gather(*(_create(h, mid, f"S{i}") for i in range(100)))
        codes = sorted(str(v) for c, v in results if c != 201)
        assert codes == ["amount_slots_exhausted"]
        assert sorted(v for c, v in results if c == 201) == list(range(10_001, 10_100))
        async with db.admin.connect() as conn:
            assert (await conn.execute(text("SELECT count(*) FROM orders"))).scalar_one() == 99

    async def test_no_two_live_orders_share_a_payable_amount_across_bases(self, h: Harness) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        a = await h.create_order(mid, amount_paise=10_000)  # 10_001
        b = await h.create_order(mid, amount_paise=10_000)  # 10_002
        c = await h.create_order(mid, amount_paise=10_001)  # 10_002 is taken -> 10_003
        assert [
            a["payable_amount_paise"],
            b["payable_amount_paise"],
            c["payable_amount_paise"],
        ] == [
            10_001,
            10_002,
            10_003,
        ]

    async def test_modes_and_merchants_have_separate_slots(self, h: Harness) -> None:
        a = await h.provision(matching_mode="unique_amount")
        await h.provision(a, livemode=True, matching_mode="unique_amount")
        b = await h.provision(matching_mode="unique_amount")
        for mid, live in ((a, False), (a, True), (b, False)):
            o = await h.create_order(mid, livemode=live, amount_paise=10_000)
            assert o["payable_amount_paise"] == 10_001

    async def test_slot_freed_30_minutes_after_terminal_state(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        o = await h.create_order(mid, amount_paise=10_000)
        await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid))
        again = await h.create_order(mid, amount_paise=10_000)
        assert again["payable_amount_paise"] == 10_002  # still held during the grace period
        assert await run_slot_release(h.svc.sessions, h.clock) == 0
        h.clock.advance(minutes=29)
        assert await run_slot_release(h.svc.sessions, h.clock) == 0
        h.clock.advance(minutes=2)
        assert await run_slot_release(h.svc.sessions, h.clock) == 1
        third = await h.create_order(mid, amount_paise=10_000)
        assert third["payable_amount_paise"] == 10_001
        async with db.admin.connect() as conn:
            slots: Any = (
                await conn.execute(text("SELECT count(*) FROM amount_slots"))
            ).scalar_one()
            assert slots == 2


class TestExpiry:
    async def test_awaiting_order_expires_at_expires_at(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 0  # not due
        h.clock.advance(seconds=899)
        await run_expiry(h.svc, h.svc.sessions, h.clock)
        assert await _status(h, mid, o["id"]) == "awaiting_payment"
        h.clock.advance(seconds=1)
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 1
        assert await _status(h, mid, o["id"]) == "expired"
        async with db.admin.connect() as conn:
            types: Any = (await conn.execute(text("SELECT event_type FROM outbox"))).scalars().all()
            assert types.count("order.expired") == 1
            jobs: Any = (
                (await conn.execute(text("SELECT kind FROM scheduled_jobs"))).scalars().all()
            )
            assert jobs == []  # no unique-amount slot: nothing to release
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 0

    async def test_confirming_orders_are_never_expired(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        async with db.admin.begin() as conn:
            await conn.execute(text("UPDATE orders SET status='confirming'"))
        h.clock.advance(hours=2)
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 1  # job ran and did nothing
        assert await _status(h, mid, o["id"]) == "confirming"

    async def test_cancelled_order_is_not_expired_and_job_is_gone(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid))
        h.clock.advance(hours=2)
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 0
        assert await _status(h, mid, o["id"]) == "cancelled"

    async def test_expiry_releases_the_slot_after_grace(self, h: Harness) -> None:
        mid = await h.provision(matching_mode="unique_amount")
        o = await h.create_order(mid, amount_paise=10_000)
        h.clock.advance(seconds=900)
        await run_expiry(h.svc, h.svc.sessions, h.clock)
        assert await _status(h, mid, o["id"]) == "expired"
        h.clock.advance(minutes=31)
        assert await run_slot_release(h.svc.sessions, h.clock) == 1

    async def test_job_for_a_missing_order_is_dropped(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        await h.create_order(mid)
        async with db.admin.begin() as conn:
            await conn.execute(text("UPDATE scheduled_jobs SET ref='ord_missing'"))
            await conn.execute(text("UPDATE scheduled_jobs SET due_at=due_at - interval '1 day'"))
        assert await run_expiry(h.svc, h.svc.sessions, h.clock) == 1

    async def test_failing_job_backs_off(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        await h.create_order(mid)
        h.clock.advance(hours=1)

        async def boom(*_: object) -> None:
            raise RuntimeError("boom")

        assert await run_due(h.svc.sessions, h.clock, "expire", boom) == 0
        async with db.admin.connect() as conn:
            row = (await conn.execute(text("SELECT attempts, due_at FROM scheduled_jobs"))).one()
        assert row.attempts == 1 and row.due_at > h.clock.now() - timedelta(seconds=1)


async def _status(h: Harness, mid: str, order_id: str) -> str:
    r = await h.client().get(f"/orders/{order_id}/status", headers=h.headers(mid, idem=None))
    status: str = r.json()["status"]
    return status
