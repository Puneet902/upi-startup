# ruff: noqa: S608 - test SQL is built from constants and generated ids only
"""Tamper detection: every way of changing history is reported (ledger spec §3)."""

import json

import pytest

import app.repo.verify as verify_module
from app.domain.chain import AUDIT_CHAIN, Entry, entry_hash, ledger_chain
from app.jobs import anchor_chains
from app.repo.verify import VerifyResult, verify_chain
from directupi_common.db import TenantContext, tenant_session, worker_session
from tests.helpers import IDS, Harness, make_event, order_event

pytestmark = pytest.mark.integration
NO_TRIGGER = "ALTER TABLE {t} DISABLE TRIGGER USER"
TRIGGER = "ALTER TABLE {t} ENABLE TRIGGER USER"


async def verify(h: Harness, chain: str) -> VerifyResult:
    parts = chain.split(":")
    scope = (
        tenant_session(h.svc.sessions, TenantContext(parts[1], parts[2] == "true"))
        if parts[0] == "ledger"
        else worker_session(h.svc.sessions)
    )
    async with scope as db:
        return await verify_chain(db, chain)


async def build(h: Harness, n: int = 6) -> tuple[str, str, list[int]]:
    mid = IDS.new("mer")
    for i in range(n):
        await h.deliver(order_event(mid, amount=100 + i))
    chain = ledger_chain(mid, False)
    seqs = [r.seq for r in await h.rows("SELECT seq FROM ledger_entries ORDER BY seq")]
    return mid, chain, seqs


async def tamper(h: Harness, table: str, *statements: str) -> None:
    await h.admin_exec(NO_TRIGGER.format(t=table), *statements, TRIGGER.format(t=table))


async def test_untouched_chain_verifies(h: Harness) -> None:
    _, chain, seqs = await build(h)
    result = await verify(h, chain)
    assert result.ok and result.entries == 6 and result.last_seq == seqs[-1]
    assert result.first_bad_seq is None and result.last_anchor_at is None
    assert not result.anchor_mismatch and not result.head_mismatch


async def test_empty_chain_verifies(h: Harness) -> None:
    result = await verify(h, ledger_chain(IDS.new("mer"), False))
    assert result.ok and result.entries == 0 and result.last_seq is None


async def test_edited_payload_is_found_at_the_edited_entry(h: Harness) -> None:
    _, chain, seqs = await build(h)
    await tamper(
        h,
        "ledger_entries",
        f"UPDATE ledger_entries SET payload = jsonb_set(payload, '{{amount_paise}}', '1') "
        f"WHERE seq = {seqs[2]}",
    )
    result = await verify(h, chain)
    assert not result.ok and result.first_bad_seq == seqs[2]


async def test_edited_ref_or_timestamps_are_found_too(h: Harness) -> None:
    _, chain, seqs = await build(h, 3)
    await tamper(
        h,
        "ledger_entries",
        f"UPDATE ledger_entries SET recorded_at = recorded_at + interval '1 second' "
        f"WHERE seq = {seqs[1]}",
    )
    assert (await verify(h, chain)).first_bad_seq == seqs[1]


async def test_deleted_middle_entry_is_found_at_its_successor(h: Harness) -> None:
    _, chain, seqs = await build(h)
    await tamper(h, "ledger_entries", f"DELETE FROM ledger_entries WHERE seq = {seqs[3]}")
    result = await verify(h, chain)
    assert not result.ok and result.first_bad_seq == seqs[4]


async def test_deleted_first_entry_is_found(h: Harness) -> None:
    _, chain, seqs = await build(h)
    await tamper(h, "ledger_entries", f"DELETE FROM ledger_entries WHERE seq = {seqs[0]}")
    assert (await verify(h, chain)).first_bad_seq == seqs[1]


async def test_truncated_tail_is_caught_by_the_head_pointer_and_by_the_anchor(h: Harness) -> None:
    _, chain, seqs = await build(h)
    await tamper(h, "ledger_entries", f"DELETE FROM ledger_entries WHERE seq = {seqs[-1]}")
    result = await verify(h, chain)
    assert not result.ok and result.first_bad_seq is None and result.head_mismatch
    assert not result.anchor_mismatch  # nothing anchored yet


async def test_truncated_tail_with_the_pointer_rewound_is_caught_by_the_anchor(
    h: Harness,
) -> None:
    _, chain, seqs = await build(h)
    assert await anchor_chains(h.svc) == 1
    await tamper(h, "ledger_entries", f"DELETE FROM ledger_entries WHERE seq = {seqs[-1]}")
    prev = (await h.rows(f"SELECT entry_hash FROM ledger_entries WHERE seq = {seqs[-2]}"))[0]
    await h.admin_exec(
        f"UPDATE chain_heads SET last_seq = {seqs[-2]}, "
        f"last_hash = decode('{bytes(prev.entry_hash).hex()}', 'hex') WHERE chain_key = '{chain}'"
    )
    result = await verify(h, chain)
    assert not result.ok and result.first_bad_seq is None and not result.head_mismatch
    assert result.anchor_mismatch and result.last_anchor_at is not None


async def test_reordered_seq_is_found(h: Harness) -> None:
    _, chain, seqs = await build(h)
    a, b = seqs[1], seqs[2]
    await tamper(
        h,
        "ledger_entries",
        f"UPDATE ledger_entries SET seq = -1 WHERE seq = {a}",
        f"UPDATE ledger_entries SET seq = {a} WHERE seq = {b}",
        f"UPDATE ledger_entries SET seq = {b} WHERE seq = -1",
    )
    result = await verify(h, chain)
    assert not result.ok and result.first_bad_seq == a


async def test_a_consistently_rewritten_history_is_caught_only_by_the_anchor(h: Harness) -> None:
    """An attacker with write access recomputes every hash after the edit and fixes the head."""
    _, chain, seqs = await build(h)
    assert await anchor_chains(h.svc) == 1
    rows = await h.rows("SELECT * FROM ledger_entries ORDER BY seq")
    prev = bytes(rows[1].prev_hash)
    statements = []
    for i, row in enumerate(rows[1:], start=1):
        payload = dict(row.payload)
        if i == 1:
            payload["amount_paise"] = 1  # the forged fact
        entry = Entry(
            merchant_id=row.merchant_id,
            livemode=row.livemode,
            entry_type=row.entry_type,
            ref_id=row.ref_id,
            source_event_id=row.source_event_id,
            payload_hash=bytes(row.payload_hash),
            payload=payload,
            occurred_at=row.occurred_at,
            recorded_at=row.recorded_at,
        )
        digest = entry_hash(prev, entry)
        statements.append(
            f"UPDATE ledger_entries SET payload = '{json.dumps(payload)}'::jsonb, "
            f"prev_hash = decode('{prev.hex()}', 'hex'), "
            f"entry_hash = decode('{digest.hex()}', 'hex') "
            f"WHERE seq = {row.seq}"
        )
        prev = digest
    statements.append(
        f"UPDATE chain_heads SET last_hash = decode('{prev.hex()}', 'hex') "
        f"WHERE chain_key = '{chain}'"
    )
    await tamper(h, "ledger_entries", *statements[:-1])
    await h.admin_exec(statements[-1])
    result = await verify(h, chain)
    assert result.first_bad_seq is None and not result.head_mismatch  # internally consistent...
    assert result.anchor_mismatch and not result.ok  # ...but the anchor remembers the real head


async def test_anchor_for_a_missing_or_different_hash_is_a_mismatch(h: Harness) -> None:
    _, chain, seqs = await build(h, 3)
    await h.admin_exec(
        "INSERT INTO anchors (chain_key, seq, entry_hash, s3_key, created_at) VALUES "
        f"('{chain}', {seqs[-1]}, decode(repeat('ab', 32), 'hex'), 'k', now())"
    )
    assert (await verify(h, chain)).anchor_mismatch
    await h.admin_exec(
        "INSERT INTO anchors (chain_key, seq, entry_hash, s3_key, created_at) VALUES "
        f"('{chain}', {seqs[-1] + 1000}, decode(repeat('ab', 32), 'hex'), 'k', now())"
    )
    assert (await verify(h, chain)).anchor_mismatch  # latest anchor points past the chain


async def test_a_row_edited_into_something_unhashable_is_reported_not_raised(h: Harness) -> None:
    _, chain, seqs = await build(h, 3)
    await tamper(
        h,
        "ledger_entries",
        f"UPDATE ledger_entries SET payload = '{{\"x\": 1.5}}'::jsonb WHERE seq = {seqs[1]}",
    )
    assert (await verify(h, chain)).first_bad_seq == seqs[1]


async def test_audit_chain_tamper_is_found(h: Harness) -> None:
    mid = IDS.new("mer")
    for _ in range(4):
        await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, mid))
    seqs = [r.seq for r in await h.rows("SELECT seq FROM audit_log ORDER BY seq")]
    assert (await verify(h, AUDIT_CHAIN)).ok
    await tamper(h, "audit_log", f"UPDATE audit_log SET entry_type = 'x' WHERE seq = {seqs[2]}")
    result = await verify(h, AUDIT_CHAIN)
    assert not result.ok and result.first_bad_seq == seqs[2]


async def test_verify_pages_through_long_chains(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(verify_module, "PAGE", 2)
    _, chain, seqs = await build(h, 5)
    assert (await verify(h, chain)).entries == 5
    await tamper(
        h, "ledger_entries", f"UPDATE ledger_entries SET ref_id = 'x' WHERE seq = {seqs[4]}"
    )
    assert (await verify(h, chain)).first_bad_seq == seqs[4]
