# ruff: noqa: S608 - test SQL is built from constants and generated ids only
"""Events become chain entries: routing, idempotency, minimisation, isolation between chains."""

import json
from typing import Any

import pytest

from app.domain.chain import AUDIT_CHAIN, ledger_chain, payload_hash
from app.events.handlers import HANDLERS
from app.repo.verify import verify_chain
from directupi_common.db import TenantContext, tenant_session, worker_session
from tests.helpers import CLEAR_VPA, IDS, Harness, make_event, order_event

pytestmark = pytest.mark.integration


async def _verify(h: Harness, chain: str) -> Any:
    owner = chain.split(":")
    if owner[0] == "ledger":
        scope = tenant_session(h.svc.sessions, TenantContext(owner[1], owner[2] == "true"))
    else:
        scope = worker_session(h.svc.sessions)
    async with scope as db:
        return await verify_chain(db, chain)


async def test_order_event_is_recorded_with_hash_of_the_full_payload(h: Harness) -> None:
    mid = IDS.new("mer")
    event = order_event(mid)
    assert await h.deliver(event)
    (row,) = await h.rows("SELECT * FROM ledger_entries")
    assert row.merchant_id == mid and row.livemode is False
    assert row.entry_type == "order.paid" and row.ref_id == event.payload["order_id"]
    assert row.source_event_id == event.event_id
    assert bytes(row.payload_hash) == payload_hash(event.payload)
    assert bytes(row.prev_hash) == bytes(32)
    assert row.payload["amount_paise"] == 49900 and row.payload["utr"] == "412345678901"
    assert not await h.rows("SELECT 1 FROM audit_log")  # an order fact is not a security fact
    assert (await _verify(h, ledger_chain(mid, False))).ok


async def test_entries_chain_in_order_and_each_merchant_and_mode_has_its_own_chain(
    h: Harness,
) -> None:
    a, b = IDS.new("mer"), IDS.new("mer")
    for _ in range(3):
        await h.deliver(order_event(a))
    await h.deliver(order_event(a, livemode=True))
    await h.deliver(order_event(b))
    rows = await h.rows("SELECT * FROM ledger_entries ORDER BY seq")
    mine = [r for r in rows if r.merchant_id == a and not r.livemode]
    assert [bytes(r.prev_hash) for r in mine[1:]] == [bytes(r.entry_hash) for r in mine[:-1]]
    for other in (r for r in rows if r not in mine):
        assert bytes(other.prev_hash) == bytes(32)  # genesis: a separate chain
    for chain in (ledger_chain(a, False), ledger_chain(a, True), ledger_chain(b, False)):
        assert (await _verify(h, chain)).ok
    assert (await _verify(h, ledger_chain(a, False))).entries == 3


async def test_same_event_twice_is_one_entry(h: Harness) -> None:
    mid = IDS.new("mer")
    event = order_event(mid)
    assert await h.deliver(event) is True
    assert await h.deliver(event) is False  # inbox
    # Bypass the inbox: the UNIQUE(source_event_id) is the second line of defence.
    handler = HANDLERS[event.event_type](h.svc)
    async with tenant_session(h.svc.sessions, TenantContext(mid, False)) as db:
        await handler(db, event)
    assert len(await h.rows("SELECT 1 FROM ledger_entries")) == 1
    (head,) = await h.rows("SELECT * FROM chain_heads")
    (entry,) = await h.rows("SELECT * FROM ledger_entries")
    assert head.last_seq == entry.seq and bytes(head.last_hash) == bytes(entry.entry_hash)


async def test_review_resolved_and_payee_changes_go_to_both_tables(h: Harness) -> None:
    mid = IDS.new("mer")
    resolved = make_event(
        "match.review_resolved",
        {
            "case_id": IDS.new("cas"),
            "order_id": IDS.new("ord"),
            "outcome": "paid",
            "match_id": IDS.new("mat"),
            "utr": "412345678901",
            "trust_tier": "bank_verified",
            "payer_vpa_masked": "pay***@okaxis",
            "resolved_by": IDS.new("usr"),
            "checker_user_id": IDS.new("usr"),
        },
        mid,
    )
    pid = IDS.new("pye")
    added = make_event(
        "payee.added",
        {"payee_id": pid, "vpa_masked": "ram***@okicici", "name": "Ramesh", "status": "verified"},
        mid,
    )
    other_audit_only = make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, mid)
    for e in (resolved, added, other_audit_only):
        assert await h.deliver(e)
    ledger = {r.source_event_id: r for r in await h.rows("SELECT * FROM ledger_entries")}
    audit = {r.source_event_id: r for r in await h.rows("SELECT * FROM audit_log")}
    assert set(ledger) == {resolved.event_id, added.event_id}
    assert set(audit) == {resolved.event_id, added.event_id, other_audit_only.event_id}
    assert ledger[resolved.event_id].ref_id == resolved.payload["case_id"]
    assert audit[added.event_id].payload == {
        "payee_id": pid,
        "vpa_masked": "ram***@okicici",
        "status": "verified",
    }
    assert audit[added.event_id].merchant_id == mid


async def test_audit_chain_is_one_per_environment_and_keeps_merchant_columns(h: Harness) -> None:
    m1, m2 = IDS.new("mer"), IDS.new("mer")
    events = [
        make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, m1),
        make_event(
            "apikey.created", {"key_id": IDS.new("key"), "kind": "secret", "created_by": "u"}, m2
        ),
        make_event(
            "security.callback.rejected",
            {"adapter": "phonepe", "connection_id": "c", "reason": "bad_signature"},
            m1,
            livemode=True,
        ),
        make_event("user.login.failed", {"user_id": IDS.new("usr"), "locked": False}, None),
    ]
    for e in events:
        assert await h.deliver(e)
    rows = await h.rows("SELECT * FROM audit_log ORDER BY seq")
    assert [r.merchant_id for r in rows] == [m1, m2, m1, None]
    assert [r.livemode for r in rows] == [False, False, True, False]
    assert [bytes(r.prev_hash) for r in rows[1:]] == [bytes(r.entry_hash) for r in rows[:-1]]
    assert (await _verify(h, AUDIT_CHAIN)).entries == 4
    assert (await _verify(h, AUDIT_CHAIN)).ok
    assert [r.chain_key for r in await h.rows("SELECT chain_key FROM chain_heads")] == [AUDIT_CHAIN]


async def test_a_ledger_fact_without_a_merchant_is_rejected_and_recorded_nowhere(
    h: Harness,
) -> None:
    event = order_event(IDS.new("mer"))
    orphan = make_event(event.event_type, dict(event.payload), None)
    with pytest.raises(ValueError, match="belong to a merchant"):
        await h.deliver(orphan)
    assert not await h.rows("SELECT 1 FROM ledger_entries")
    assert not await h.rows("SELECT 1 FROM inbox")  # rolled back: it will be redelivered/DLQ'd


async def test_no_clear_vpa_or_contact_data_reaches_the_database(h: Harness) -> None:
    mid = IDS.new("mer")
    pid = IDS.new("pye")
    activated = make_event(
        "payee.activated",
        {
            "payee_id": pid,
            "vpa_encrypted": "c2VjcmV0LWJsb2I=",
            "vpa_hash": "c" * 64,
            "vpa_masked": "ram***@okicici",
            "name": "Ramesh Kumar",
            "replaced_payee_id": None,
            "debug": {"vpa": CLEAR_VPA, "email": "ramesh@example.com", "phone": "+919876543210"},
        },
        mid,
    )
    buggy_match = make_event(
        "match.confirmed",
        {
            "match_id": IDS.new("mat"),
            "order_id": IDS.new("ord"),
            "credit_id": IDS.new("crd"),
            "utr": "412345678901",
            "amount_paise": 100,
            "trust_tier": "bank_verified",
            "method": "reference",
            "payer_vpa_masked": CLEAR_VPA,
            "decided_by": "system",
        },
        mid,
    )
    for e in (activated, buggy_match):
        assert await h.deliver(e)
    dump = ""
    for table in ("ledger_entries", "audit_log", "inbox", "chain_heads", "outbox"):
        for row in await h.rows(f"SELECT t::text AS body FROM {table} t"):
            dump += row.body
    for needle in (
        CLEAR_VPA,
        "ramesh.kumar",
        "c2VjcmV0",
        "Ramesh",
        "example.com",
        "98765",
    ):
        assert needle not in dump, needle
    (stored,) = await h.rows(
        "SELECT payload, payload_hash FROM ledger_entries WHERE source_event_id = :e",
        e=buggy_match.event_id,
    )
    assert stored.payload["payer_vpa_masked"] == "[redacted]"
    assert bytes(stored.payload_hash) == payload_hash(buggy_match.payload)  # proof without the data
    assert json.dumps(stored.payload).count("@") == 0
