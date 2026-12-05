"""Hourly anchoring: object-locked store first, database rows only after the store accepted."""

import asyncio
import json
import logging
import re

import pytest

from app import jobs
from app.domain.chain import AUDIT_CHAIN, ledger_chain
from app.jobs import RETENTION, anchor_chains
from tests.helpers import IDS, Harness, make_event, order_event

pytestmark = pytest.mark.integration
KEY = re.compile(r"anchors/test/2026/12/03/10-anr_[0-9A-Z]{26}\.json")


async def outbox_types(h: Harness) -> list[str]:
    return [r.event_type for r in await h.rows("SELECT event_type FROM outbox ORDER BY created_at")]


async def test_anchor_writes_one_object_for_all_changed_chains(h: Harness) -> None:
    m1, m2 = IDS.new("mer"), IDS.new("mer")
    await h.deliver(order_event(m1))
    await h.deliver(order_event(m1))
    await h.deliver(order_event(m2, livemode=True))
    await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, m1))

    assert await anchor_chains(h.svc) == 3
    ((key, (body, retain_until)),) = h.store.objects.items()
    assert KEY.fullmatch(key)
    assert retain_until == h.clock.now() + RETENTION
    assert RETENTION.days >= 7 * 365
    listed = json.loads(body)
    assert {a["chain"] for a in listed} == {
        ledger_chain(m1, False),
        ledger_chain(m2, True),
        AUDIT_CHAIN,
    }
    heads = {r.chain_key: r for r in await h.rows("SELECT * FROM chain_heads")}
    for a in listed:
        assert a["seq"] == heads[a["chain"]].last_seq
        assert a["entry_hash"] == bytes(heads[a["chain"]].last_hash).hex()
        assert a["anchored_at"] == "2026-12-03T10:00:00Z"
    rows = await h.rows("SELECT * FROM anchors")
    assert len(rows) == 3 and {r.s3_key for r in rows} == {key}
    assert await outbox_types(h) == ["ledger.anchor.created"]
    (event,) = await h.rows("SELECT payload FROM outbox")
    assert event.payload["merchant_id"] is None and event.payload["livemode"] is False
    assert event.payload["payload"]["chain_count"] == 3
    assert event.payload["payload"]["object_key"] == key


async def test_unchanged_chains_are_not_anchored_again(h: Harness) -> None:
    m1, m2 = IDS.new("mer"), IDS.new("mer")
    await h.deliver(order_event(m1))
    await h.deliver(order_event(m2))
    assert await anchor_chains(h.svc) == 2
    assert await anchor_chains(h.svc) == 0
    assert len(h.store.objects) == 1
    h.clock.advance(hours=1)
    await h.deliver(order_event(m2))
    assert await anchor_chains(h.svc) == 1  # only the chain whose head moved
    assert len(h.store.objects) == 2
    assert len(await h.rows("SELECT 1 FROM anchors")) == 3
    latest = (
        await h.rows(
            "SELECT * FROM anchors WHERE chain_key = :c ORDER BY seq DESC",
            c=ledger_chain(m2, False),
        )
    )[0]
    head = (
        await h.rows("SELECT * FROM chain_heads WHERE chain_key = :c", c=ledger_chain(m2, False))
    )[0]
    assert latest.seq == head.last_seq and bytes(latest.entry_hash) == bytes(head.last_hash)


async def test_nothing_to_anchor_stores_nothing(h: Harness) -> None:
    assert await anchor_chains(h.svc) == 0
    assert not h.store.objects and not await h.rows("SELECT 1 FROM outbox")


async def test_failed_store_records_nothing_and_the_next_run_retries(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    mid = IDS.new("mer")
    await h.deliver(order_event(mid))
    h.store.fail = True
    with caplog.at_level(logging.ERROR):
        assert await anchor_chains(h.svc) == 0
    assert not await h.rows("SELECT 1 FROM anchors")  # fail closed: no anchor that was not stored
    assert not await h.rows("SELECT 1 FROM outbox")
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors and "anchoring failed" in errors[0].getMessage()
    assert mid not in caplog.text and "amount" not in caplog.text  # no payloads in logs
    h.store.fail = False
    h.clock.advance(hours=1)
    assert await anchor_chains(h.svc) == 1
    assert len(await h.rows("SELECT 1 FROM anchors")) == 1


async def test_large_runs_are_split_into_numbered_parts(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "BATCH", 1)
    for _ in range(3):
        await h.deliver(order_event(IDS.new("mer")))
    assert await anchor_chains(h.svc) == 3
    keys = sorted(h.store.objects)
    assert len(keys) == 3
    assert sum(k.endswith("-2.json") or k.endswith("-3.json") for k in keys) == 2
    events = await h.rows("SELECT payload FROM outbox")
    assert sorted(e.payload["payload"]["part"] for e in events) == [1, 2, 3]


async def test_overlapping_runs_do_not_anchor_the_same_heads_twice(h: Harness) -> None:
    for _ in range(4):
        await h.deliver(order_event(IDS.new("mer")))
    results = await asyncio.gather(anchor_chains(h.svc), anchor_chains(h.svc))
    assert sum(results) == 4
    assert len(await h.rows("SELECT 1 FROM anchors")) == 4
