"""Concurrent appends to one chain stay linear (advisory lock per chain)."""

import asyncio

import pytest

from app.domain.chain import AUDIT_CHAIN, ledger_chain
from tests.helpers import IDS, Harness, make_event, order_event
from tests.integration.test_verify import verify

pytestmark = pytest.mark.integration


async def test_100_concurrent_appends_make_one_linear_chain(h: Harness) -> None:
    mid = IDS.new("mer")
    events = [order_event(mid, amount=100 + i) for i in range(100)]
    assert all(await asyncio.gather(*(h.deliver(e) for e in events)))
    rows = await h.rows("SELECT * FROM ledger_entries ORDER BY seq")
    assert len(rows) == 100 and len({r.source_event_id for r in rows}) == 100
    assert bytes(rows[0].prev_hash) == bytes(32)
    assert [bytes(r.prev_hash) for r in rows[1:]] == [bytes(r.entry_hash) for r in rows[:-1]]
    (head,) = await h.rows("SELECT * FROM chain_heads")
    assert head.last_seq == rows[-1].seq and bytes(head.last_hash) == bytes(rows[-1].entry_hash)
    result = await verify(h, ledger_chain(mid, False))
    assert result.ok and result.entries == 100


async def test_concurrent_appends_to_several_chains_and_both_tables(h: Harness) -> None:
    m1, m2 = IDS.new("mer"), IDS.new("mer")
    events = [order_event(m1) for _ in range(20)] + [order_event(m2) for _ in range(20)]
    events += [
        make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, m1) for _ in range(20)
    ]
    # review_resolved writes ledger THEN audit inside one transaction: no crosswise lock waits.
    for _ in range(20):
        events.append(
            make_event(
                "match.review_resolved",
                {
                    "case_id": IDS.new("cas"),
                    "order_id": None,
                    "outcome": "none",
                    "match_id": None,
                    "utr": None,
                    "trust_tier": None,
                    "payer_vpa_masked": None,
                    "resolved_by": IDS.new("usr"),
                    "checker_user_id": None,
                },
                m1,
            )
        )
    assert all(await asyncio.gather(*(h.deliver(e) for e in events)))
    assert (await verify(h, ledger_chain(m1, False))).entries == 40
    assert (await verify(h, ledger_chain(m2, False))).entries == 20
    audit = await verify(h, AUDIT_CHAIN)
    assert audit.ok and audit.entries == 40
