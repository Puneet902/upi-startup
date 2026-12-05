"""GET /events and /events/{id} (docs/04 §3): reconciliation feed, 30 days, cursor pagination."""

import pytest

from app.events.handlers import HANDLERS
from tests.helpers import Harness, new_merchant, order_event

pytestmark = pytest.mark.integration


async def test_list_filter_paginate_and_get(h: Harness) -> None:
    mid, c = new_merchant(), h.client()
    sent = [order_event("order.paid" if n % 2 else "order.expired", mid) for n in range(5)]
    for item in sent:
        await h.deliver(item)
    hdr = h.headers(mid)
    newest_first = sorted((e.event_id for e in sent), reverse=True)
    page1 = (await c.get("/events?limit=2", headers=hdr)).json()
    assert page1["object"] == "list"
    assert page1["has_more"] is True
    assert [e["id"] for e in page1["data"]] == newest_first[:2]
    seen = [e["id"] for e in page1["data"]]
    cursor = page1["next_cursor"]
    while cursor:
        page = (await c.get(f"/events?limit=2&starting_after={cursor}", headers=hdr)).json()
        seen += [e["id"] for e in page["data"]]
        cursor = page["next_cursor"]
        assert page["has_more"] is bool(cursor)
    assert seen == newest_first
    paid = (await c.get("/events?type=order.paid", headers=hdr)).json()["data"]
    assert len(paid) == 2
    assert {e["type"] for e in paid} == {"order.paid"}
    event = paid[0]
    assert set(event) == {"id", "object", "type", "created", "livemode", "api_version", "data"}
    assert event["api_version"] == "2026-12-01"
    got = await c.get(f"/events/{event['id']}", headers=hdr)
    assert got.status_code == 200
    assert got.json() == event
    for bad in ("type=order.created", "type=bogus", "starting_after=nope", "limit=0", "limit=101"):
        r = await c.get(f"/events?{bad}", headers=hdr)
        assert r.status_code == 400, bad
        assert r.json()["error"]["code"] == "invalid_parameter"


async def test_events_are_scoped_to_merchant_and_mode(h: Harness) -> None:
    a, b, c = new_merchant(), new_merchant(), h.client()
    ev = order_event("order.paid", a)
    await h.deliver(ev)
    await h.deliver(order_event("order.paid", a, True))
    path = f"/events/{ev.event_id}"
    assert (await c.get(path, headers=h.headers(a))).status_code == 200
    for other in (h.headers(b), h.headers(a, livemode=True)):
        r = await c.get(path, headers=other)
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "resource_missing"
    assert len((await c.get("/events", headers=h.headers(a))).json()["data"]) == 1
    assert (await c.get("/events", headers=h.headers(b))).json()["data"] == []


async def test_only_public_event_types_are_consumed(h: Harness) -> None:
    assert "order.created" not in HANDLERS
    assert "order.paid" in HANDLERS
    assert (await h.client().get("/events", headers=h.headers(new_merchant()))).json()["data"] == []
