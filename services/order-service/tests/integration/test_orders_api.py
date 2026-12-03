import asyncio
import hashlib
import json
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from sqlalchemy import func, select, text

from app.repo.tables import order_transitions, orders, outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, T0, VPA, Harness

pytestmark = pytest.mark.integration


async def post(h: Harness, mid: str, body: dict[str, Any], **kw: Any) -> Any:
    return await h.client().post("/orders", json=body, headers=h.headers(mid, **kw))


class TestCreate:
    async def test_happy_path(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        r = await post(
            h,
            mid,
            {
                "amount_paise": 45000,
                "reference": "INV-1042",
                "description": "Class fee Nov",
                "customer": {"name": "Sita", "phone_last4": "3210"},
                "metadata": {"student_id": "S-77"},
                "return_url": "https://shop.example/thanks",
            },
        )
        assert r.status_code == 201
        o = r.json()
        assert o["object"] == "order" and o["livemode"] is False
        assert o["status"] == "awaiting_payment"
        assert o["amount_paise"] == o["payable_amount_paise"] == 45000
        assert o["payee"] == {"vpa_masked": "sri***@icici", "name": "Sri Coaching Centre"}
        assert o["payment"] is None and o["metadata"] == {"student_id": "S-77"}
        assert o["qr_svg"].startswith("<svg")
        assert o["expires_at"] == "2026-12-03T10:15:00Z"
        token = o["checkout_url"].removeprefix("https://pay.test/c/")
        assert len(token) == 43
        parts = urlsplit(o["upi_intent_url"])
        q = dict(parse_qsl(parts.query))
        assert parts.scheme == "upi" and q["pa"] == VPA and q["am"] == "450.00"
        assert q["cu"] == "INR" and q["mc"] == "8299" and q["tn"] == "INV-1042"
        async with db.admin.connect() as conn:
            row = (await conn.execute(select(orders))).one()
            assert row.checkout_token_hash == hashlib.sha256(token.encode()).digest()
            assert q["tr"] == row.tr
            assert VPA.encode() not in bytes(row.payee_vpa_encrypted)
            assert row.customer == {"name": "Sita", "phone_last4": "3210"}
            hist = (
                await conn.execute(
                    select(order_transitions.c.from_status, order_transitions.c.to_status).order_by(
                        order_transitions.c.id
                    )
                )
            ).all()
            assert [tuple(x) for x in hist] == [
                (None, "created"),
                ("created", "awaiting_payment"),
            ]
            types: Any = sorted((await conn.execute(select(outbox_table.c.event_type))).scalars())
            assert types == ["order.awaiting", "order.created"]
            assert VPA not in str((await conn.execute(select(outbox_table.c.payload))).all())
            job = (await conn.execute(text("SELECT kind, ref, due_at FROM scheduled_jobs"))).one()
            assert (job.kind, job.ref) == ("expire", o["id"])
            assert job.due_at == T0 + timedelta(seconds=900)

    async def test_default_expiry_comes_from_merchant_settings(self, h: Harness) -> None:
        mid = await h.provision(expiry=600)
        o = await h.create_order(mid)
        assert o["expires_at"] == "2026-12-03T10:10:00Z"
        o = await h.create_order(mid, expires_in_seconds=300)
        assert o["expires_at"] == "2026-12-03T10:05:00Z"

    @pytest.mark.parametrize(
        ("body", "status", "code"),
        [
            ({"amount_paise": 99, "reference": "a"}, 400, "amount_out_of_range"),
            ({"amount_paise": 20_000_000, "reference": "a"}, 400, "amount_out_of_range"),
            ({"amount_paise": 100.5, "reference": "a"}, 400, "invalid_parameter"),
            ({"amount_paise": "500", "reference": "a"}, 400, "invalid_parameter"),
            ({"amount_paise": 500, "reference": "bad ref!"}, 400, "invalid_parameter"),
            ({"amount_paise": 500}, 400, "invalid_parameter"),
            ({"amount_paise": 500, "reference": "a", "x": 1}, 400, "unknown_field"),
            (
                {"amount_paise": 500, "reference": "a", "expires_in_seconds": 5},
                400,
                "invalid_parameter",
            ),
            (
                {"amount_paise": 500, "reference": "a", "return_url": "https://evil.example/x"},
                400,
                "return_url_not_allowed",
            ),
            (
                {"amount_paise": 500, "reference": "a", "return_url": "http://shop.example/x"},
                400,
                "return_url_not_allowed",
            ),
            (
                {"amount_paise": 500, "reference": "a", "metadata": {"k": {"nested": "x"}}},
                400,
                "invalid_parameter",
            ),
        ],
    )
    async def test_validation_errors(
        self, h: Harness, body: dict[str, Any], status: int, code: str
    ) -> None:
        mid = await h.provision(max_order_paise=10_000_000)
        r = await post(h, mid, body)
        assert r.status_code == status and r.json()["error"]["code"] == code

    async def test_amount_above_merchant_max(self, h: Harness) -> None:
        mid = await h.provision(max_order_paise=50_000)
        r = await post(h, mid, {"amount_paise": 50_001, "reference": "a"})
        assert r.json()["error"]["code"] == "amount_out_of_range"
        assert (await post(h, mid, {"amount_paise": 50_000, "reference": "b"})).status_code == 201

    async def test_idempotency_key_required_and_well_formed(self, h: Harness) -> None:
        mid = await h.provision()
        body = {"amount_paise": 500, "reference": "a"}
        r = await post(h, mid, body, idem=None)
        assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_key_missing"
        r = await post(h, mid, body, idem="has space")
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_idempotency_key"

    @pytest.mark.parametrize(
        ("livemode", "status", "code"),
        [
            (False, "pending_kyc", None),
            (False, "restricted", None),
            (False, "active", None),
            (False, "suspended", "merchant_suspended"),
            (False, "closed", "merchant_suspended"),
            (True, "active", None),
            (True, "pending_kyc", "merchant_not_live"),
            (True, "restricted", "merchant_not_live"),
            (True, "suspended", "merchant_suspended"),
            (True, "mystery", "merchant_not_live"),
        ],
    )
    async def test_merchant_status_gates(
        self, h: Harness, livemode: bool, status: str, code: str | None
    ) -> None:
        mid = await h.provision(livemode=livemode, status=status)
        r = await post(h, mid, {"amount_paise": 500, "reference": "a"}, livemode=livemode)
        if code is None:
            assert r.status_code == 201
        else:
            assert r.status_code == 403 and r.json()["error"]["code"] == code

    async def test_unknown_merchant_projection_fails_closed(self, h: Harness) -> None:
        r = await post(h, IDS.new("mer"), {"amount_paise": 500, "reference": "a"})
        assert r.status_code == 503 and r.headers["retry-after"] == "5"

    async def test_no_active_payee(self, h: Harness) -> None:
        mid = await h.provision()
        pid = await h.activate_payee(mid, at=T0 + timedelta(seconds=5))
        await h.deliver(
            h.evt(
                "payee.removed", {"payee_id": pid, "vpa_hash": "ab" * 32, "was_active": True}, mid
            )
        )
        r = await post(h, mid, {"amount_paise": 500, "reference": "a"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_active_payee"

    async def test_reference_uniqueness_ignores_cancelled(self, h: Harness) -> None:
        mid = await h.provision()
        first = await h.create_order(mid, reference="INV-1")
        r = await post(h, mid, {"amount_paise": 500, "reference": "INV-1"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "reference_in_use"
        await h.client().post(f"/orders/{first['id']}/cancel", headers=h.headers(mid))
        assert (await post(h, mid, {"amount_paise": 500, "reference": "INV-1"})).status_code == 201

    async def test_same_reference_in_other_mode_or_tenant_is_fine(self, h: Harness) -> None:
        a = await h.provision()
        b = await h.provision()
        await h.provision(a, livemode=True)
        for mid, live in ((a, False), (b, False), (a, True)):
            await h.create_order(mid, livemode=live, reference="SAME")

    async def test_concurrent_creates_with_one_reference(self, h: Harness) -> None:
        mid = await h.provision()
        results = await asyncio.gather(
            *(post(h, mid, {"amount_paise": 500, "reference": "RACE"}) for _ in range(8))
        )
        assert sorted(r.status_code for r in results) == [201] + [409] * 7

    async def test_scopes(self, h: Harness) -> None:
        mid = await h.provision()
        body = {"amount_paise": 500, "reference": "a"}
        r = await post(h, mid, body, scopes=["orders:read"])
        assert r.status_code == 403 and r.json()["error"]["code"] == "insufficient_scope"
        r = await h.client().post("/orders", json=body)
        assert r.status_code == 401


class TestIdempotency:
    async def test_replay_returns_same_status_and_body(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        hdr = h.headers(mid, idem="key-1")
        body = {"amount_paise": 500, "reference": "a"}
        first = await h.client().post("/orders", json=body, headers=hdr)
        again = await h.client().post("/orders", json=body, headers=hdr)
        assert first.status_code == again.status_code == 201
        assert first.json() == again.json() and "/c/" in again.json()["checkout_url"]
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(func.count()).select_from(orders))).scalar_one() == 1

    async def test_same_key_different_body(self, h: Harness) -> None:
        mid = await h.provision()
        hdr = h.headers(mid, idem="key-2")
        await h.client().post("/orders", json={"amount_paise": 500, "reference": "a"}, headers=hdr)
        r = await h.client().post(
            "/orders", json={"amount_paise": 600, "reference": "a"}, headers=hdr
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_key_reused"

    async def test_keys_are_per_tenant_and_mode(self, h: Harness) -> None:
        a = await h.provision()
        b = await h.provision()
        body = {"amount_paise": 500, "reference": "a"}
        ra = await h.client().post("/orders", json=body, headers=h.headers(a, idem="shared"))
        rb = await h.client().post("/orders", json=body, headers=h.headers(b, idem="shared"))
        assert ra.json()["id"] != rb.json()["id"]

    async def test_50_concurrent_identical_requests_create_one_order(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        hdr = h.headers(mid, idem="same-key")
        body = {"amount_paise": 500, "reference": "ONCE"}
        results = await asyncio.gather(
            *(h.client().post("/orders", json=body, headers=hdr) for _ in range(50))
        )
        assert {r.status_code for r in results} == {201}
        assert len({json.dumps(r.json(), sort_keys=True) for r in results}) == 1
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(func.count()).select_from(orders))).scalar_one() == 1
            assert (await conn.execute(text("SELECT count(*) FROM outbox"))).scalar_one() == 2


class TestRead:
    async def test_get_and_status(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        c = h.client()
        got = await c.get(f"/orders/{o['id']}", headers=h.headers(mid, idem=None))
        assert got.status_code == 200
        body = got.json()
        assert body["id"] == o["id"] and body["checkout_url"] is None  # token is shown once
        assert body["upi_intent_url"] == o["upi_intent_url"] and body["qr_svg"] == o["qr_svg"]
        pk = h.headers(mid, idem=None, scopes=[])  # publishable-style key: no scopes
        st = await c.get(f"/orders/{o['id']}/status", headers=pk)
        assert st.json() == {
            "id": o["id"],
            "object": "order_status",
            "status": "awaiting_payment",
            "livemode": False,
            "amount_paise": 45000,
            "payable_amount_paise": 45000,
        }
        denied = await c.get(f"/orders/{o['id']}", headers=pk)
        assert denied.status_code == 403

    async def test_other_tenants_and_modes_see_404(self, h: Harness) -> None:
        a = await h.provision()
        b = await h.provision()
        await h.provision(a, livemode=True)
        o = await h.create_order(a)
        c = h.client()
        for hdr in (h.headers(b, idem=None), h.headers(a, livemode=True, idem=None)):
            for path in (f"/orders/{o['id']}", f"/orders/{o['id']}/status"):
                r = await c.get(path, headers=hdr)
                assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing"
            r = await c.post(f"/orders/{o['id']}/cancel", headers={**hdr, "Idempotency-Key": "k"})
            assert r.status_code == 404
            assert (await c.get("/orders", headers=hdr)).json()["data"] == []
        assert (
            await c.get("/orders/not-an-id", headers=h.headers(a, idem=None))
        ).status_code == 404

    async def test_list_pagination_and_filters(self, h: Harness) -> None:
        mid = await h.provision()
        ids = []
        for i in range(5):
            h.clock.advance(minutes=1)
            ids.append((await h.create_order(mid, reference=f"R{i}"))["id"])
        c, hdr = h.client(), h.headers(mid, idem=None)
        page1 = (await c.get("/orders", params={"limit": 2}, headers=hdr)).json()
        assert [o["id"] for o in page1["data"]] == ids[::-1][:2]
        assert page1["has_more"] is True and page1["next_cursor"] == ids[3]
        page2 = (
            await c.get(
                "/orders", params={"limit": 10, "starting_after": page1["next_cursor"]}, headers=hdr
            )
        ).json()
        assert [o["id"] for o in page2["data"]] == ids[::-1][2:]
        assert page2["has_more"] is False and page2["next_cursor"] is None
        by_ref = (await c.get("/orders", params={"reference": "R3"}, headers=hdr)).json()
        assert [o["id"] for o in by_ref["data"]] == [ids[3]]
        by_status = (await c.get("/orders", params={"status": "paid"}, headers=hdr)).json()
        assert by_status["data"] == []
        since = (T0 + timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        until = (T0 + timedelta(minutes=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
        window = (
            await c.get(
                "/orders", params={"created[gte]": since, "created[lte]": until}, headers=hdr
            )
        ).json()
        assert [o["id"] for o in window["data"]] == [ids[3], ids[2]]

    @pytest.mark.parametrize(
        "params",
        [{"limit": 0}, {"limit": 101}, {"status": "weird"}, {"starting_after": "nope"}],
    )
    async def test_list_rejects_bad_params(self, h: Harness, params: dict[str, Any]) -> None:
        mid = await h.provision()
        r = await h.client().get("/orders", params=params, headers=h.headers(mid, idem=None))
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"


class TestCancel:
    async def test_cancel_and_replay(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        hdr = h.headers(mid, idem="cancel-1")
        r = await h.client().post(f"/orders/{o['id']}/cancel", headers=hdr)
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        again = await h.client().post(f"/orders/{o['id']}/cancel", headers=hdr)
        assert again.status_code == 200 and again.json() == r.json()
        r2 = await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid))
        assert r2.status_code == 409 and r2.json()["error"]["code"] == "order_not_cancellable"
        async with db.admin.connect() as conn:
            types: Any = (await conn.execute(select(outbox_table.c.event_type))).scalars().all()
            assert types.count("order.cancelled") == 1
            assert (
                await conn.execute(text("SELECT count(*) FROM scheduled_jobs"))
            ).scalar_one() == 0

    async def test_cancel_requires_idempotency_key_and_scope(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        r = await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid, idem=None))
        assert r.status_code == 422
        r = await h.client().post(
            f"/orders/{o['id']}/cancel", headers=h.headers(mid, scopes=["orders:read"])
        )
        assert r.status_code == 403

    @pytest.mark.parametrize("status", ["confirming", "paid", "expired", "needs_attention"])
    async def test_only_created_or_awaiting_can_be_cancelled(
        self, h: Harness, db: TemporaryDatabase, status: str
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        sets = {
            "confirming": "status='confirming'",
            "paid": "status='paid', match_id='mat_x', utr='U1', paid_at=now()",
            "expired": "status='expired'",
            "needs_attention": "status='needs_attention', attention_reason='conflict'",
        }[status]
        async with db.admin.begin() as conn:
            await conn.execute(text(f"UPDATE orders SET {sets}"))  # noqa: S608
        r = await h.client().post(f"/orders/{o['id']}/cancel", headers=h.headers(mid))
        assert r.status_code == 409 and r.json()["error"]["code"] == "order_not_cancellable"
