"""POST /simulations, the order projection, event consumers and the live-mode refusals."""

import pytest
from fastapi import FastAPI

from app.adapters.base import AdapterConnection, AdapterUnavailableError
from app.events.handlers import OrderNotKnownYetError
from app.repo.tables import credits, orders_view, sim_payments
from directupi_common.errors import CATALOGUE
from directupi_common.testing import TemporaryDatabase
from directupi_common.web import assert_routes_have_policy, route_policies
from tests.helpers import IDS, Harness
from tests.support import credit_rows, new_merchant, rows, simulate, tick

pytestmark = pytest.mark.integration


async def test_every_route_has_a_policy(h: Harness) -> None:
    assert_routes_have_policy(h.app)
    policies = route_policies(h.app)
    assert policies[("POST", "/simulations")] == ["scopes:simulations:write"]
    assert policies[("POST", "/callbacks/{adapter}/{connection_id}")] == ["public"]


async def test_simulation_response_shape(h: Harness) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    r = await h.client().post(
        "/simulations",
        json={"order_id": order.order_id, "scenario": "callback_lost"},
        headers=h.headers(mid),
    )
    assert r.status_code == 202
    assert set(r.json()) == {"id", "object", "order_id", "scenario", "status"}
    assert r.json()["scenario"] == "callback_lost"


async def test_live_simulation_is_refused_over_the_api(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid, livemode=True)
    r = await h.client().post(
        "/simulations",
        json={"order_id": order.order_id, "scenario": "paid"},
        headers=h.headers(mid, livemode=True),
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "test_mode_only"
    assert await rows(db, sim_payments) == []


async def test_live_simulation_event_is_ignored(
    h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    mid = new_merchant()
    order = await h.place_order(mid, livemode=True)
    event = h.event(
        "order.simulation_requested",
        {"order_id": order.order_id, "scenario": "paid"},
        mid,
        livemode=True,
    )
    assert await h.deliver(event)
    assert "ignored" in caplog.text
    await tick(h, 400)
    assert await rows(db, sim_payments) == [] and await credit_rows(db) == []


async def test_simulation_event_runs_the_same_path(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    event = h.event(
        "order.simulation_requested", {"order_id": order.order_id, "scenario": "paid"}, mid
    )
    assert await h.deliver(event)
    await tick(h, 2)
    assert len(await credit_rows(db)) == 1


async def test_simulation_event_before_the_order_is_retried(h: Harness) -> None:
    mid = new_merchant()
    order = h.new_order()
    event = h.event(
        "order.simulation_requested", {"order_id": order.order_id, "scenario": "paid"}, mid
    )
    with pytest.raises(OrderNotKnownYetError):
        await h.deliver(event)  # out of order: the consumer redelivers
    assert await h.deliver(h.order_event(mid, order))
    assert await h.deliver(event)  # the failed attempt left no inbox row behind


async def test_utr_claim_before_the_order_is_retried(h: Harness) -> None:
    mid = new_merchant()
    claim = h.event(
        "order.utr_claimed",
        {"order_id": IDS.new("ord"), "claim_id": "clm_x", "utr": "123456789012"},
        mid,
    )
    with pytest.raises(OrderNotKnownYetError):
        await h.deliver(claim)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"scenario": "paid"}, 400, "invalid_parameter"),
        ({"order_id": "ord_x"}, 400, "invalid_parameter"),
        ({"order_id": "ord_x", "scenario": "explode"}, 400, "invalid_parameter"),
        ({"order_id": "ord_x", "scenario": "paid", "extra": 1}, 400, "unknown_field"),
        ({"order_id": "not-an-id", "scenario": "paid"}, 404, "resource_missing"),
        (
            {"order_id": "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1", "scenario": "paid"},
            404,
            "resource_missing",
        ),
    ],
)
async def test_simulation_validation(
    h: Harness, body: dict[str, object], status: int, code: str
) -> None:
    mid = new_merchant()
    r = await h.client().post("/simulations", json=body, headers=h.headers(mid))
    assert r.status_code == status and r.json()["error"]["code"] == code


async def test_simulation_auth(h: Harness) -> None:
    mid = new_merchant()
    order = await h.place_order(mid)
    body = {"order_id": order.order_id, "scenario": "paid"}
    c = h.client()
    assert (await c.post("/simulations", json=body)).status_code == 401
    wrong_scope = h.headers(mid, scopes=["orders:read"])
    assert (await c.post("/simulations", json=body, headers=wrong_scope)).status_code == 403


async def test_cross_tenant_and_cross_mode_simulations_are_404(
    h: Harness, db: TemporaryDatabase
) -> None:
    owner, intruder = new_merchant(), new_merchant()
    order = await h.place_order(owner)
    body = {"order_id": order.order_id, "scenario": "paid"}
    r = await h.client().post("/simulations", json=body, headers=h.headers(intruder))
    assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing"
    live = await h.place_order(owner, livemode=True)  # exists, but only in live mode
    r = await h.client().post(
        "/simulations",
        json={"order_id": live.order_id, "scenario": "paid"},
        headers=h.headers(owner),
    )
    assert r.status_code == 404
    assert await rows(db, sim_payments) == []


async def test_events_cannot_cross_tenants(h: Harness, db: TemporaryDatabase) -> None:
    owner, intruder = new_merchant(), new_merchant()
    order = await h.place_order(owner)
    claim = h.event(
        "order.utr_claimed",
        {"order_id": order.order_id, "claim_id": "clm_x", "utr": "123456789012"},
        intruder,
    )
    with pytest.raises(OrderNotKnownYetError):  # the intruder's context cannot see the order
        await h.deliver(claim)
    sim = h.event(
        "order.simulation_requested", {"order_id": order.order_id, "scenario": "paid"}, intruder
    )
    with pytest.raises(OrderNotKnownYetError):
        await h.deliver(sim)


async def test_older_snapshot_never_overwrites_a_newer_one(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    order = h.new_order()
    t0 = h.clock.now()
    from datetime import timedelta

    newer = h.order_event(
        mid, order, event_type="order.paid", status="paid", at=t0 + timedelta(seconds=30)
    )
    older = h.order_event(mid, order, event_type="order.confirming", status="confirming", at=t0)
    assert await h.deliver(newer)
    assert await h.deliver(older)
    (row,) = await rows(db, orders_view)
    assert row.status == "paid" and row.as_of == t0 + timedelta(seconds=30)
    later = h.order_event(
        mid, order, event_type="order.expired", status="expired", at=t0 + timedelta(seconds=60)
    )
    assert await h.deliver(later)
    assert (await rows(db, orders_view))[0].status == "expired"


async def test_order_projection_is_per_mode(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.place_order(mid)
    await h.place_order(mid, livemode=True)
    modes = sorted(r.livemode for r in await rows(db, orders_view))
    assert modes == [False, True]


async def test_live_orders_get_no_lookups(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.place_order(mid, livemode=True)
    from app.repo.tables import metadata

    assert await rows(db, metadata.tables["scheduled_jobs"]) == []


async def test_unknown_payload_fields_are_tolerated(h: Harness) -> None:
    mid = new_merchant()
    order = h.new_order()
    event = h.order_event(mid, order, event_type="order.created", status="created")
    payload = {**event.payload, "brand_new_field": {"x": 1}}
    assert await h.deliver(h.event("order.created", payload, mid))


async def test_bad_order_snapshot_is_an_error(h: Harness) -> None:
    mid = new_merchant()
    order = h.new_order()
    payload = dict(h.order_event(mid, order).payload)
    payload["payable_amount_paise"] = 10.5
    with pytest.raises(ValueError, match="payable_amount_paise"):
        await h.deliver(h.event("order.awaiting", payload, mid))


async def test_event_without_tenant_is_refused(h: Harness) -> None:
    from directupi_common.events import new_event

    order = h.new_order()
    bare = new_event(
        "order.created",
        dict(h.order_event(new_merchant(), order).payload),
        producer="order-service",
        livemode=False,
        merchant_id=None,
        ids=IDS,
        clock=h.clock,
    )
    with pytest.raises(ValueError, match="merchant_id"):
        await h.deliver(bare)


async def test_simulator_is_never_available_in_live_mode(h: Harness) -> None:
    mid = new_merchant()
    assert h.svc.adapters.get("simulator", True) is None
    assert h.svc.adapters.get("simulator", False) is not None
    assert h.svc.adapters.get("phonepe", False) is None
    adapter = h.svc.adapters.get("simulator", False)
    assert adapter is not None
    live = AdapterConnection(f"sim_{mid}", mid, True, "simulator")
    with pytest.raises(AdapterUnavailableError):
        await adapter.health(None, live, now=h.clock.now())  # type: ignore[arg-type]
    with pytest.raises(AdapterUnavailableError):
        adapter.verify_callback({}, b"{}", live, now=h.clock.now())
    with pytest.raises(AdapterUnavailableError):
        await adapter.lookup(None, live, None)  # type: ignore[arg-type]


async def test_parse_connection(h: Harness) -> None:
    mid = new_merchant()
    reg = h.svc.adapters
    conn = reg.parse_connection("simulator", f"sim_{mid}")
    assert conn is not None and conn.merchant_id == mid and conn.livemode is False
    assert reg.parse_connection("simulator", mid) is None
    assert reg.parse_connection("simulator", "sim_mer_bad") is None
    assert reg.parse_connection("icici", f"sim_{mid}") is None


async def test_scheduled_jobs_register_for_the_worker(h: Harness) -> None:
    from app.jobs import periodic

    jobs = periodic(h.svc)
    assert {p.name for p in jobs} == {
        "order_lookup",
        "credit_lookup",
        "sim_callback",
        "adapter_recover",
    }
    assert [await p.job(h.svc.sessions, h.clock) for p in jobs] == [0, 0, 0, 0]


async def test_sim_callback_job_for_unknown_payment_is_a_noop(h: Harness) -> None:
    from directupi_common.db import TenantContext, tenant_session
    from directupi_common.scheduler import schedule

    mid = new_merchant()
    async with tenant_session(h.svc.sessions, TenantContext(mid, False)) as db:
        await schedule(db, "sim_callback", TenantContext(mid, False), "spy_missing", h.clock.now())
        await schedule(db, "credit_lookup", TenantContext(mid, False), "crd_missing", h.clock.now())
        await schedule(db, "adapter_recover", TenantContext(mid, False), "sim_x", h.clock.now())
        await schedule(db, "order_lookup", TenantContext(mid, False), "ord_x:1", h.clock.now())
    assert await h.run_all() == 4


def test_app_is_a_fastapi_app(h: Harness) -> None:
    assert isinstance(h.app, FastAPI) and "test_mode_only" in CATALOGUE and credits is not None
    assert simulate is not None
