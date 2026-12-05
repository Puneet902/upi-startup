"""The delivery engine: fan-out, signing, retries, DLQ, auto-disable, replay, secret rolling,
isolation, SSRF at delivery time."""

import asyncio
import json
import logging
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select, text

from app.delivery import DeliveryEngine
from app.domain import signing
from app.events.handlers import HANDLERS
from app.repo.tables import deliveries, delivery_queue, endpoints, events, outbox_table
from directupi_common.db import TenantContext, tenant_session
from directupi_common.testing import TemporaryDatabase
from tests.helpers import PUBLIC_IP, Harness, new_merchant, order_event

pytestmark = pytest.mark.integration
HOST = "hooks.merchant.example"
URL = f"https://{HOST}/webhook"
ALL_RETRY_MINUTES = (1, 5, 30, 120, 360, 720, 1440)


async def delivery_rows(db: TemporaryDatabase) -> list[Any]:
    async with db.admin.connect() as conn:
        return list((await conn.execute(select(deliveries).order_by(deliveries.c.id))).all())


async def one_delivery(db: TemporaryDatabase) -> Any:
    (row,) = await delivery_rows(db)
    return row


async def outbox_rows(db: TemporaryDatabase) -> list[Any]:
    async with db.admin.connect() as conn:
        stmt = select(outbox_table.c.event_type, outbox_table.c.payload)
        return list((await conn.execute(stmt)).all())


async def exhaust_retries(h: Harness) -> None:
    for minutes in ALL_RETRY_MINUTES:
        h.clock.advance(minutes=minutes)
        await h.pump()


async def test_event_fans_out_only_to_matching_enabled_endpoints_in_the_same_tenant(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid, other = new_merchant(), new_merchant()
    star = await h.create_endpoint(mid, "https://star.merchant.example/h")
    paid_only = await h.create_endpoint(mid, "https://paid.merchant.example/h", ["order.paid"])
    await h.create_endpoint(mid, "https://adapter.merchant.example/h", ["adapter.degraded"])
    off = await h.create_endpoint(mid, "https://off.merchant.example/h")
    await h.client().patch(
        f"/webhook-endpoints/{off['id']}", json={"disabled": True}, headers=h.headers(mid)
    )
    await h.create_endpoint(mid, "https://live.merchant.example/h", livemode=True)
    await h.create_endpoint(other, "https://other.merchant.example/h")
    assert await h.deliver(order_event("order.paid", mid))
    rows = await delivery_rows(db)
    assert sorted(r.endpoint_id for r in rows) == sorted([star["id"], paid_only["id"]])
    assert {(r.status, r.attempt, r.event_type) for r in rows} == {("pending", 0, "order.paid")}
    assert await h.pump() == 2
    assert {c.host for c in h.servers.calls} == {"star.merchant.example", "paid.merchant.example"}


async def test_delivery_is_signed_and_matches_the_stored_event(h: Harness) -> None:
    mid = new_merchant()
    ep = await h.create_endpoint(mid, URL)
    event = order_event("order.paid", mid)
    await h.deliver(event)
    await h.pump()
    (call,) = h.servers.calls
    stored = (await h.client().get(f"/events/{event.event_id}", headers=h.headers(mid))).json()
    assert json.loads(call.body) == stored
    assert stored["id"] == event.event_id
    sig = call.headers["directupi-signature"]
    t = int(h.clock.now().timestamp())
    assert sig.startswith(f"t={t},v1=")
    assert sig.count("v1=") == 1
    assert signing.verify(sig, call.body, [ep["secret"]], now=t)
    assert not signing.verify(sig, call.body, [signing.new_secret()], now=t)
    assert call.headers["content-type"] == "application/json"
    assert call.headers["directupi-event-id"] == event.event_id
    assert call.headers["directupi-delivery-id"].startswith("whd_")
    assert (call.connect_host, call.host, call.sni) == (PUBLIC_IP, HOST, HOST)
    assert h.resolver.lookups == [HOST, HOST]  # create-time check, then one lookup at delivery


async def test_redelivered_internal_event_is_idempotent(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid)
    event = order_event("order.expired", mid)
    assert await h.deliver(event) is True
    assert await h.deliver(event) is False  # inbox dedupe
    async with tenant_session(h.svc.sessions, TenantContext(mid, False)) as session:
        await HANDLERS[event.event_type](h.svc)(session, event)  # even without the inbox
    assert len(await delivery_rows(db)) == 1
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(events.c.id))).all() == [(event.event_id,)]


async def test_retry_schedule_dlq_and_alert(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    ep = await h.create_endpoint(mid, URL)
    h.servers.status[HOST] = 500
    event = order_event("order.paid", mid)
    await h.deliver(event)
    delays = [timedelta(minutes=m) for m in ALL_RETRY_MINUTES]
    assert await h.pump() == 1
    for n, delay in enumerate(delays, start=1):
        row = await one_delivery(db)
        assert (row.status, row.attempt, row.last_status_code, row.last_error) == (
            "pending",
            n,
            500,
            "http_500",
        )
        assert row.next_attempt_at == h.clock.now() + delay
        h.clock.advance(seconds=delay.total_seconds() - 1)
        assert await h.pump() == 0
        h.clock.advance(seconds=1)
        assert await h.pump() == 1
    row = await one_delivery(db)
    assert (row.status, row.attempt, row.next_attempt_at, row.last_error) == (
        "failed",
        8,
        None,
        "http_500",
    )
    assert len(h.servers.calls) == 8
    h.clock.advance(days=30)
    assert await h.pump() == 0
    async with db.admin.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM delivery_queue"))).scalar_one() == 0
    alerts = [r for r in await outbox_rows(db) if r.event_type == "webhook.delivery.failed"]
    assert len(alerts) == 1
    envelope = alerts[0].payload
    assert envelope["merchant_id"] == mid
    assert envelope["livemode"] is False
    assert envelope["payload"] == {
        "merchant_id": mid,
        "endpoint_id": ep["id"],
        "delivery_id": row.id,
        "event_id": event.event_id,
        "type": "order.paid",
        "attempts": 8,
    }
    blob = json.dumps(envelope)
    assert HOST not in blob
    assert ep["secret"] not in blob


async def test_jitter_is_applied_and_injectable(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid)
    h.servers.status[HOST] = 503
    h.svc.rng = lambda: 0.0  # -10 %
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    assert (await one_delivery(db)).next_attempt_at == h.clock.now() + timedelta(seconds=54)
    h.clock.advance(seconds=53)
    assert await h.pump() == 0
    h.clock.advance(seconds=1)
    assert await h.pump() == 1
    h.svc.rng = lambda: 0.999999  # +10 % on the next failure
    assert (await one_delivery(db)).next_attempt_at == h.clock.now() + timedelta(seconds=270)


async def test_success_after_failures_and_error_hygiene(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    ep = await h.create_endpoint(mid)

    async def leaky(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"SECRET-BODY-FROM-MERCHANT whsec_leak")

    h.servers.behaviors[HOST] = leaky
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    row = await one_delivery(db)
    assert row.last_error == "http_500"
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(endpoints.c.failing_since))).scalar_one() == h.clock.now()
    del h.servers.behaviors[HOST]
    h.clock.advance(minutes=1)
    await h.pump()
    row = await one_delivery(db)
    assert (row.status, row.attempt, row.last_status_code, row.last_error) == (
        "succeeded",
        2,
        200,
        None,
    )
    assert row.next_attempt_at is None
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(endpoints.c.failing_since))).scalar_one() is None
    assert ep["id"] == row.endpoint_id


@pytest.mark.parametrize("status", [301, 302, 307, 400, 404, 410, 500, 502])
async def test_only_2xx_succeeds_and_redirects_are_not_followed(
    h: Harness, db: TemporaryDatabase, status: int
) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid)
    h.servers.status[HOST] = status
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    row = await one_delivery(db)
    assert row.status == "pending"
    assert row.last_status_code == status
    assert len(h.servers.calls) == 1


async def test_auto_disable_after_three_days_of_failures(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    ep = await h.create_endpoint(mid)
    h.servers.status[HOST] = 500
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    await exhaust_retries(h)
    assert (await one_delivery(db)).status == "failed"
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(endpoints.c.status))).scalar_one() == "enabled"
    h.clock.advance(days=3)
    second = order_event("order.expired", mid)
    await h.deliver(second)
    await h.pump()
    async with db.admin.connect() as conn:
        row = (await conn.execute(select(endpoints))).one()
    assert (row.status, row.disabled_reason) == ("disabled", "consecutive_failures")
    disabled = [r for r in await outbox_rows(db) if r.event_type == "webhook.endpoint.disabled"]
    assert len(disabled) == 1
    assert disabled[0].payload["payload"] == {
        "merchant_id": mid,
        "endpoint_id": ep["id"],
        "reason": "consecutive_failures",
        "failing_since": "2026-12-03T10:00:00Z",
    }
    sent = len(h.servers.calls)
    await h.deliver(order_event("order.cancelled", mid))
    assert len(await delivery_rows(db)) == 2  # nothing new for a disabled endpoint
    h.clock.advance(minutes=2)
    await h.pump()
    leftover = [r for r in await delivery_rows(db) if r.event_id == second.event_id]
    assert (leftover[0].status, leftover[0].last_error) == ("failed", "endpoint_disabled")
    assert len(h.servers.calls) == sent
    on = await h.client().patch(
        f"/webhook-endpoints/{ep['id']}", json={"disabled": False}, headers=h.headers(mid)
    )
    assert on.json()["status"] == "enabled"
    await h.deliver(order_event("order.late_payment", mid))
    assert len(await delivery_rows(db)) == 3


async def test_one_success_resets_the_failure_streak(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid)
    h.servers.status[HOST] = 500
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    h.clock.advance(days=2)
    h.servers.status[HOST] = 200
    await h.deliver(order_event("order.expired", mid))
    await h.pump()
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(endpoints.c.failing_since))).scalar_one() is None
    h.servers.status[HOST] = 500
    h.clock.advance(days=2)  # 4 days after the first failure, only 2 since the success
    await h.deliver(order_event("order.cancelled", mid))
    await h.pump()
    async with db.admin.connect() as conn:
        row = (await conn.execute(select(endpoints.c.status, endpoints.c.failing_since))).one()
    assert row.status == "enabled"
    assert row.failing_since == h.clock.now()


async def test_replay_failed_and_succeeded_deliveries(h: Harness, db: TemporaryDatabase) -> None:
    mid, c = new_merchant(), h.client()
    await h.create_endpoint(mid)
    h.servers.status[HOST] = 500
    event = order_event("order.paid", mid)
    await h.deliver(event)
    await h.pump()
    await exhaust_retries(h)
    row = await one_delivery(db)
    assert row.status == "failed"
    h.servers.status[HOST] = 200
    r = await c.post(f"/deliveries/{row.id}/replay", headers=h.headers(mid))
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["attempt"]) == ("pending", 0)
    assert await h.pump() == 1
    row = await one_delivery(db)
    assert (row.status, row.attempt, row.event_id) == ("succeeded", 1, event.event_id)
    assert h.servers.calls[-1].headers["directupi-event-id"] == event.event_id
    again = await c.post(f"/deliveries/{row.id}/replay", headers=h.headers(mid))
    assert again.json()["status"] == "pending"
    assert await h.pump() == 1
    assert len(h.servers.calls) == 10
    # replaying a pending delivery makes it due now
    h.servers.status[HOST] = 500
    await h.deliver(order_event("order.expired", mid))
    await h.pump()
    pending = next(d for d in await delivery_rows(db) if d.status == "pending")
    assert pending.next_attempt_at is not None
    assert pending.next_attempt_at > h.clock.now()
    now = await c.post(f"/deliveries/{pending.id}/replay", headers=h.headers(mid))
    assert now.json()["status"] == "pending"
    assert await h.pump() == 1


async def test_deliveries_listing_and_filters(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    e1 = await h.create_endpoint(mid, "https://one.merchant.example/h")
    e2 = await h.create_endpoint(mid, "https://two.merchant.example/h", ["order.paid"])
    h.servers.status["two.merchant.example"] = 500
    ev1, ev2 = order_event("order.paid", mid), order_event("order.expired", mid)
    await h.deliver(ev1)
    await h.deliver(ev2)
    await h.pump()
    hdr = h.headers(mid)

    async def listing(query: str) -> list[dict[str, Any]]:
        r = await c.get(f"/deliveries?{query}", headers=hdr)
        assert r.status_code == 200, r.text
        data: list[dict[str, Any]] = r.json()["data"]
        return data

    assert len(await listing("")) == 3
    assert {d["endpoint_id"] for d in await listing(f"endpoint_id={e1['id']}")} == {e1["id"]}
    assert len(await listing(f"endpoint_id={e2['id']}")) == 1
    assert {d["status"] for d in await listing("status=succeeded")} == {"succeeded"}
    assert [d["status"] for d in await listing("status=pending")] == ["pending"]
    assert len(await listing(f"event_id={ev1.event_id}")) == 2
    assert len(await listing(f"event_id={ev2.event_id}")) == 1
    assert await listing("event_id=evt_unknown") == []
    page = (await c.get("/deliveries?limit=2", headers=hdr)).json()
    assert page["has_more"] is True
    q = f"/deliveries?limit=2&starting_after={page['next_cursor']}"
    rest = (await c.get(q, headers=hdr)).json()
    assert len(rest["data"]) == 1
    assert rest["has_more"] is False
    assert set(page["data"][0]) == {
        "id",
        "object",
        "livemode",
        "endpoint_id",
        "event_id",
        "event_type",
        "status",
        "attempt",
        "next_attempt_at",
        "last_status_code",
        "last_error",
        "created_at",
        "updated_at",
    }
    for bad in ("status=weird", "endpoint_id=nope", "starting_after=nope", "limit=0"):
        assert (await c.get(f"/deliveries?{bad}", headers=hdr)).status_code == 400


async def test_roll_secret_signs_with_both_for_24_hours(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid, URL)
    old = ep["secret"]
    path = f"/webhook-endpoints/{ep['id']}"
    rolled = (await c.post(f"{path}/roll-secret", headers=h.headers(mid))).json()
    new = rolled["secret"]
    assert new != old
    assert rolled["previous_secret_expires_at"] == "2026-12-04T10:00:00Z"
    got = (await c.get(path, headers=h.headers(mid))).json()
    assert "secret" not in got
    assert got["previous_secret_expires_at"] == "2026-12-04T10:00:00Z"
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    call = h.servers.calls[-1]
    header = call.headers["directupi-signature"]
    t = int(h.clock.now().timestamp())
    parsed = signing.parse_header(header)
    assert parsed is not None
    assert parsed[1] == [signing.sign(new, t, call.body), signing.sign(old, t, call.body)]
    assert signing.verify(header, call.body, [new], now=t)
    assert signing.verify(header, call.body, [old], now=t)
    h.clock.advance(hours=24, seconds=1)
    await h.deliver(order_event("order.expired", mid))
    await h.pump()
    call = h.servers.calls[-1]
    header = call.headers["directupi-signature"]
    t = int(h.clock.now().timestamp())
    assert header.count("v1=") == 1
    assert signing.verify(header, call.body, [new], now=t)
    assert not signing.verify(header, call.body, [old], now=t)
    assert "previous_secret_expires_at" not in (await c.get(path, headers=h.headers(mid))).json()
    again = (await c.post(f"{path}/roll-secret", headers=h.headers(mid))).json()
    await h.deliver(order_event("order.cancelled", mid))
    await h.pump()
    call = h.servers.calls[-1]
    t = int(h.clock.now().timestamp())
    sig = call.headers["directupi-signature"]
    assert signing.verify(sig, call.body, [again["secret"]], now=t)
    assert signing.verify(sig, call.body, [new], now=t)
    assert not signing.verify(sig, call.body, [old], now=t)


async def test_synthetic_test_event_is_signed_not_stored_and_never_retried(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid, c = new_merchant(), h.client()
    ep = await h.create_endpoint(mid, URL, ["order.paid"])
    r = await c.post(f"/webhook-endpoints/{ep['id']}/test", headers=h.headers(mid))
    assert r.status_code == 200
    assert (r.json()["event_type"], r.json()["status"]) == ("webhook_endpoint.test", "pending")
    await h.pump()
    (call,) = h.servers.calls
    body = json.loads(call.body)
    assert (body["type"], body["object"], body["livemode"]) == (
        "webhook_endpoint.test",
        "event",
        False,
    )
    t = int(h.clock.now().timestamp())
    assert signing.verify(call.headers["directupi-signature"], call.body, [ep["secret"]], now=t)
    assert (await c.get("/events", headers=h.headers(mid))).json()["data"] == []
    assert (await c.get(f"/events/{body['id']}", headers=h.headers(mid))).status_code == 404
    assert (await one_delivery(db)).status == "succeeded"
    h.servers.status[HOST] = 500
    await c.post(f"/webhook-endpoints/{ep['id']}/test", headers=h.headers(mid))
    await h.pump()
    failed = [d for d in await delivery_rows(db) if d.status != "succeeded"]
    assert (failed[0].status, failed[0].attempt) == ("failed", 1)
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(endpoints.c.failing_since))).scalar_one() is None
    assert [r for r in await outbox_rows(db) if r.event_type.startswith("webhook.")] == []
    replay = await c.post(f"/deliveries/{failed[0].id}/replay", headers=h.headers(mid))
    assert replay.json()["status"] == "pending"


async def test_dns_rebinding_is_blocked_at_delivery(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid, URL)  # public at create
    h.resolver.set(HOST, ["169.254.169.254"])  # private at delivery
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    assert h.servers.calls == []
    row = await one_delivery(db)
    assert (row.status, row.last_error, row.last_status_code) == (
        "pending",
        "ssrf_blocked:blocked_address",
        None,
    )
    h.resolver.set(HOST, ["93.184.216.34", "10.0.0.1"])  # mixed
    h.clock.advance(minutes=1)
    await h.pump()
    assert h.servers.calls == []
    h.resolver.set(HOST, ["93.184.216.34"])
    h.clock.advance(minutes=5)
    await h.pump()
    assert len(h.servers.calls) == 1
    assert (await one_delivery(db)).status == "succeeded"


async def test_missing_event_and_deleted_endpoint_are_handled(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid, c = new_merchant(), h.client()
    await h.create_endpoint(mid, URL)
    await h.deliver(order_event("order.paid", mid))
    async with db.admin.begin() as conn:  # retention purged it before we got to it
        await conn.execute(delete(events))
    await h.pump()
    row = await one_delivery(db)
    assert (row.status, row.last_error) == ("failed", "event_expired")
    assert h.servers.calls == []

    ep2 = await h.create_endpoint(mid, "https://gone.merchant.example/h")

    async def delete_during_send(request: httpx.Request) -> httpx.Response:
        await c.delete(f"/webhook-endpoints/{ep2['id']}", headers=h.headers(mid))
        return httpx.Response(500)

    h.servers.behaviors["gone.merchant.example"] = delete_during_send
    await h.deliver(order_event("order.expired", mid))
    await h.pump()
    assert not [d for d in await delivery_rows(db) if d.endpoint_id == ep2["id"]]
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(delivery_queue.c.delivery_id))).all() == []


async def test_a_slow_endpoint_does_not_delay_another_merchant(
    h: Harness, db: TemporaryDatabase
) -> None:
    slow_m, fast_m = new_merchant(), new_merchant()
    await h.create_endpoint(slow_m, "https://slow.merchant.example/h")
    await h.create_endpoint(fast_m, "https://fast.merchant.example/h")
    release = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await release.wait()
        return httpx.Response(200)

    h.servers.behaviors["slow.merchant.example"] = slow
    await h.deliver(order_event("order.paid", slow_m))
    await h.deliver(order_event("order.paid", fast_m))
    assert await h.engine.tick() == 2  # tick does not wait for the slow one
    for _ in range(300):
        if "succeeded" in {r.status for r in await delivery_rows(db)}:
            break
        await asyncio.sleep(0.01)
    assert sorted(r.status for r in await delivery_rows(db)) == ["delivering", "succeeded"]
    assert h.engine.in_flight == 1
    release.set()
    await h.engine.drain()
    assert {r.status for r in await delivery_rows(db)} == {"succeeded"}


async def test_per_endpoint_and_global_caps(h: Harness, db: TemporaryDatabase) -> None:
    a, b = new_merchant(), new_merchant()
    await h.create_endpoint(a, "https://busy.merchant.example/h")
    await h.create_endpoint(b, "https://calm.merchant.example/h")
    gate = asyncio.Event()

    async def blocked(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(200)

    h.servers.behaviors["busy.merchant.example"] = blocked
    for _ in range(8):
        await h.deliver(order_event("order.paid", a))
    await h.deliver(order_event("order.paid", b))
    assert await h.engine.tick() == 6  # 5 for the busy endpoint + 1 for the calm one
    assert await h.engine.tick() == 0  # busy is saturated; its other 3 rows stay unclaimed
    assert h.engine.in_flight == 6
    async with db.admin.connect() as conn:
        sql = text("SELECT count(*) FROM delivery_queue WHERE lease_until IS NOT NULL")
        assert (await conn.execute(sql)).scalar_one() == 6
    gate.set()
    await h.engine.drain()
    assert await h.engine.tick() == 3
    await h.engine.drain()
    assert {r.status for r in await delivery_rows(db)} == {"succeeded"}
    small = DeliveryEngine(h.svc, global_cap=2)
    gate.clear()
    for n in range(3):
        mid = new_merchant()
        await h.create_endpoint(mid, f"https://g{n}.merchant.example/h")
        h.servers.behaviors[f"g{n}.merchant.example"] = blocked
        await h.deliver(order_event("order.paid", mid))
    assert await small.tick() == 2
    assert await small.tick() == 0
    gate.set()
    await small.drain()
    assert await small.tick() == 1
    await small.drain()


async def test_a_crashed_delivery_is_picked_up_after_its_lease(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid, URL)
    await h.deliver(order_event("order.paid", mid))
    (claimed,) = await h.engine._claim(10)
    assert await h.engine._prepare(claimed) is not None  # marked delivering, then "crash"
    assert (await one_delivery(db)).status == "delivering"
    assert await h.pump() == 0  # leased: nobody else touches it
    h.clock.advance(seconds=61)
    assert await h.pump() == 1
    assert (await one_delivery(db)).status == "succeeded"


async def test_stale_queue_rows_are_dropped_without_sending(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    await h.create_endpoint(mid, URL)
    await h.deliver(order_event("order.paid", mid))
    await h.pump()
    row = await one_delivery(db)
    async with db.admin.begin() as conn:
        await conn.execute(
            delivery_queue.insert().values(
                delivery_id=row.id,
                merchant_id=mid,
                livemode=False,
                endpoint_id=row.endpoint_id,
                due_at=h.clock.now(),
            )
        )
    assert await h.pump() == 1
    async with db.admin.connect() as conn:
        assert (await conn.execute(select(delivery_queue.c.delivery_id))).all() == []
    assert len(h.servers.calls) == 1


async def test_retention_purges_old_events_and_finished_deliveries(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid, c = new_merchant(), h.client()
    await h.create_endpoint(mid, URL)
    old = order_event("order.paid", mid)
    await h.deliver(old)
    await h.pump()
    h.clock.advance(days=30, seconds=1)
    assert (await c.get("/events", headers=h.headers(mid))).json()["data"] == []
    assert (await c.get(f"/events/{old.event_id}", headers=h.headers(mid))).status_code == 404
    fresh = order_event("order.expired", mid)
    await h.deliver(fresh)  # ingest drops this tenant's expired rows
    async with db.admin.connect() as conn:
        assert [r.id for r in (await conn.execute(select(events.c.id))).all()] == [fresh.event_id]
    assert [d.event_id for d in await delivery_rows(db)] == [fresh.event_id]


async def test_other_modes_and_merchants_never_see_each_others_events(h: Harness) -> None:
    a, b, c = new_merchant(), new_merchant(), h.client()
    await h.create_endpoint(a, "https://a-test.merchant.example/h")
    await h.create_endpoint(a, "https://a-live.merchant.example/h", livemode=True)
    await h.create_endpoint(b, "https://b-test.merchant.example/h")
    await h.deliver(order_event("order.paid", a, True))
    await h.pump()
    assert [x.host for x in h.servers.calls] == ["a-live.merchant.example"]
    body = json.loads(h.servers.calls[0].body)
    assert body["livemode"] is True
    assert body["data"]["object"]["livemode"] is True
    assert (await c.get("/events", headers=h.headers(a))).json()["data"] == []
    assert len((await c.get("/events", headers=h.headers(a, livemode=True))).json()["data"]) == 1
    assert (await c.get("/events", headers=h.headers(b, livemode=True))).json()["data"] == []


async def test_no_secret_or_clear_vpa_in_logs_stored_or_sent(
    h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    mid = new_merchant()
    ep = await h.create_endpoint(mid, URL)
    event = order_event(
        "order.paid",
        mid,
        payee_vpa="sricoaching@icici",
        checkout_url="https://pay.directupi.in/c/TOKENXYZ",
        upi_intent_url="upi://pay?pa=sricoaching@icici&tr=DU7K2M",
        qr_svg="<svg>sricoaching@icici</svg>",
    )
    await h.deliver(event)
    h.servers.status[HOST] = 500
    await h.pump()
    h.clock.advance(minutes=1)
    await h.pump()
    async with db.admin.connect() as conn:
        ev_rows = (await conn.execute(select(events))).all()
        dl_rows = (await conn.execute(select(deliveries))).all()
    stored = json.dumps([dict(r._mapping) for r in ev_rows], default=str)
    queued = json.dumps([dict(r._mapping) for r in dl_rows], default=str)
    boxed = json.dumps([r.payload for r in await outbox_rows(db)])
    sent = b"".join(call.body for call in h.servers.calls).decode()
    for blob in (stored, queued, boxed, sent, caplog.text):
        assert "sricoaching" not in blob
        assert "TOKENXYZ" not in blob
        assert "checkout_url" not in blob
        assert "upi_intent_url" not in blob
        assert "qr_svg" not in blob
        assert ep["secret"] not in blob
        assert "whsec_" not in blob
