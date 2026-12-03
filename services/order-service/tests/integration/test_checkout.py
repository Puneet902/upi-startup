import asyncio
import base64
from typing import Any

import pytest
from sqlalchemy import text

from directupi_common.testing import TemporaryDatabase
from tests.helpers import VPA, Harness
from tests.integration.test_consumers import confirmed

pytestmark = pytest.mark.integration
SCENARIOS = [
    "paid",
    "paid_wrong_amount",
    "paid_late",
    "paid_twice",
    "callback_lost",
    "callback_forged",
    "adapter_down",
    "payee_mismatch",
]


async def outbox_types(db: TemporaryDatabase, kind: str) -> list[str]:
    async with db.admin.connect() as conn:
        rows = await conn.execute(
            text("SELECT event_type FROM outbox WHERE event_type = :t"), {"t": kind}
        )
        return list(rows.scalars())


class TestView:
    async def test_exact_shape_for_the_anonymous_payer(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(
            mid, amount_paise=10_000, reference="INV-9", return_url="https://shop.example/done"
        )
        r = await h.client().get(f"/checkout/{h.token_of(o)}")  # no auth header at all
        assert r.status_code == 200
        v = r.json()
        assert set(v) == {
            "merchant",
            "payee",
            "amount_paise",
            "payable_amount_paise",
            "reference",
            "upi_intent_url",
            "app_intents",
            "qr_data_uri",
            "expires_at",
            "status",
            "livemode",
        }  # no return_url until paid; no order id, tr or merchant id
        assert v["merchant"] == {"display_name": "Sri Coaching"}
        assert v["payee"] == {
            "name": "Sri Coaching Centre",
            "vpa": VPA,
            "vpa_masked": "sri***@icici",
        }
        assert v["reference"] == "INV-9" and v["status"] == "awaiting_payment"
        assert v["upi_intent_url"] == o["upi_intent_url"] and v["livemode"] is False
        assert set(v["app_intents"]) == {"phonepe", "gpay", "paytm"}
        assert v["app_intents"]["phonepe"].startswith("phonepe://pay?pa=")
        assert v["qr_data_uri"].startswith("data:image/svg+xml;base64,")
        base64.b64decode(v["qr_data_uri"].split(",", 1)[1], validate=True)
        assert v["expires_at"] == o["expires_at"]
        assert o["id"] not in r.text

    async def test_return_url_only_when_paid(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid, return_url="https://shop.example/done")
        await h.deliver(confirmed(h, mid, o))
        v = (await h.client().get(f"/checkout/{h.token_of(o)}")).json()
        assert v["status"] == "paid" and v["return_url"] == "https://shop.example/done"

    async def test_paid_without_return_url_has_no_key(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(confirmed(h, mid, o))
        v = (await h.client().get(f"/checkout/{h.token_of(o)}")).json()
        assert "return_url" not in v

    @pytest.mark.parametrize(
        "token", ["x" * 43, "short", "a" * 65, "bad token with spaces!!!!", "../../etc/passwd"]
    )
    async def test_unknown_or_malformed_token_is_404(self, h: Harness, token: str) -> None:
        c = h.client()
        for path in ("", "/simulate", "/utr-claims"):
            r = (
                await c.get(f"/checkout/{token}")
                if not path
                else await c.post(f"/checkout/{token}{path}", json={"scenario": "paid", "utr": "1"})
            )
            assert r.status_code in (404, 400), (path, r.status_code)
        r = await c.get(f"/checkout/{token}")
        assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing"

    async def test_live_orders_resolve_by_token_too(self, h: Harness) -> None:
        mid = await h.provision(livemode=True)
        o = await h.create_order(mid, livemode=True)
        v = (await h.client().get(f"/checkout/{h.token_of(o)}")).json()
        assert v["livemode"] is True


class TestSimulate:
    @pytest.mark.parametrize("scenario", SCENARIOS)
    async def test_each_scenario_emits_an_event(
        self, h: Harness, db: TemporaryDatabase, scenario: str
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        r = await h.client().post(
            f"/checkout/{h.token_of(o)}/simulate", json={"scenario": scenario}
        )
        assert r.status_code == 202
        async with db.admin.connect() as conn:
            payload: Any = (
                await conn.execute(
                    text("SELECT payload FROM outbox WHERE event_type='order.simulation_requested'")
                )
            ).scalar_one()
        assert payload["payload"] == {"order_id": o["id"], "scenario": scenario}
        assert payload["livemode"] is False and payload["merchant_id"] == mid

    async def test_unknown_scenario_and_extra_fields(self, h: Harness) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        c, url = h.client(), f"/checkout/{h.token_of(o)}/simulate"
        r = await c.post(url, json={"scenario": "explode"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"
        r = await c.post(url, json={"scenario": "paid", "amount": 1})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_field"

    async def test_live_orders_refuse_simulation(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision(livemode=True)
        o = await h.create_order(mid, livemode=True)
        r = await h.client().post(f"/checkout/{h.token_of(o)}/simulate", json={"scenario": "paid"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "test_mode_only"
        assert await outbox_types(db, "order.simulation_requested") == []

    async def test_paid_orders_accept_but_emit_nothing(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        await h.deliver(confirmed(h, mid, o))
        r = await h.client().post(
            f"/checkout/{h.token_of(o)}/simulate", json={"scenario": "paid_twice"}
        )
        assert r.status_code == 202
        assert await outbox_types(db, "order.simulation_requested") == []

    async def test_expired_orders_can_be_simulated(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        async with db.admin.begin() as conn:
            await conn.execute(text("UPDATE orders SET status='expired'"))
        r = await h.client().post(
            f"/checkout/{h.token_of(o)}/simulate", json={"scenario": "paid_late"}
        )
        assert r.status_code == 202
        assert len(await outbox_types(db, "order.simulation_requested")) == 1


class TestUtrClaims:
    async def test_claim_is_stored_and_published_and_changes_nothing(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        r = await h.client().post(
            f"/checkout/{h.token_of(o)}/utr-claims", json={"utr": " 4123 4567 8901 "}
        )
        assert r.status_code == 202 and r.json() == {"status": "received"}
        async with db.admin.connect() as conn:
            claim = (await conn.execute(text("SELECT id, utr, order_id FROM utr_claims"))).one()
            assert (claim.utr, claim.order_id) == ("412345678901", o["id"])
            assert claim.id.startswith("clm_")
            ev: Any = (
                await conn.execute(
                    text("SELECT payload FROM outbox WHERE event_type='order.utr_claimed'")
                )
            ).scalar_one()
            assert ev["payload"] == {
                "order_id": o["id"],
                "claim_id": claim.id,
                "utr": "412345678901",
            }
            status: Any = (await conn.execute(text("SELECT status FROM orders"))).scalar_one()
        assert status == "awaiting_payment"

    @pytest.mark.parametrize("utr", ["12345", "1234567890123", "12345678901a", "", "UTR123456789"])
    async def test_bad_utr(self, h: Harness, utr: str) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        r = await h.client().post(f"/checkout/{h.token_of(o)}/utr-claims", json={"utr": utr})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"

    async def test_sixth_claim_is_rate_limited_even_concurrently(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        o = await h.create_order(mid)
        url = f"/checkout/{h.token_of(o)}/utr-claims"
        results = await asyncio.gather(
            *(h.client().post(url, json={"utr": f"41234567890{i}"}) for i in range(8))
        )
        assert sorted(r.status_code for r in results) == [202] * 5 + [429] * 3
        assert results[0].headers.get("retry-after") or any(
            r.headers.get("retry-after") for r in results
        )
        async with db.admin.connect() as conn:
            assert (await conn.execute(text("SELECT count(*) FROM utr_claims"))).scalar_one() == 5
        assert len(await outbox_types(db, "order.utr_claimed")) == 5

    async def test_claims_are_per_order(self, h: Harness) -> None:
        mid = await h.provision()
        a, b = await h.create_order(mid), await h.create_order(mid)
        for i in range(5):
            r = await h.client().post(
                f"/checkout/{h.token_of(a)}/utr-claims", json={"utr": f"10000000000{i}"}
            )
            assert r.status_code == 202
        r = await h.client().post(
            f"/checkout/{h.token_of(b)}/utr-claims", json={"utr": "100000000009"}
        )
        assert r.status_code == 202
