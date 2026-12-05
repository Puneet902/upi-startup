# ruff: noqa: S608 - test SQL is built from constants and generated ids only
"""Nightly verification of every chain: failures are logged without payloads and emitted."""

import logging

import pytest

from app.domain.chain import AUDIT_CHAIN, ledger_chain
from app.jobs import verify_all
from tests.helpers import IDS, Harness, make_event, order_event
from tests.integration.test_verify import tamper

pytestmark = pytest.mark.integration


async def test_clean_chains_emit_nothing(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    mid = IDS.new("mer")
    await h.deliver(order_event(mid))
    await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, mid))
    with caplog.at_level(logging.ERROR):
        assert await verify_all(h.svc) == 0
    assert not caplog.records and not await h.rows("SELECT 1 FROM outbox")


async def test_failure_is_logged_and_emitted_and_recorded_in_the_audit_log(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    mid, other = IDS.new("mer"), IDS.new("mer")
    for _ in range(3):
        await h.deliver(order_event(mid))
    await h.deliver(order_event(other))
    bad = (
        await h.rows("SELECT seq FROM ledger_entries WHERE merchant_id = :m ORDER BY seq", m=mid)
    )[1].seq
    await tamper(
        h, "ledger_entries", f"UPDATE ledger_entries SET payload = '{{}}'::jsonb WHERE seq = {bad}"
    )
    with caplog.at_level(logging.ERROR):
        assert await verify_all(h.svc) == 1
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.chain == ledger_chain(mid, False)  # type: ignore[attr-defined]
    assert record.first_bad_seq == bad  # type: ignore[attr-defined]
    assert "412345678901" not in caplog.text and "amount_paise" not in caplog.text

    (row,) = await h.rows("SELECT payload FROM outbox")
    event = row.payload
    assert event["event_type"] == "ledger.verification.failed"
    assert event["merchant_id"] is None and event["livemode"] is False
    assert event["payload"]["chain"] == ledger_chain(mid, False)
    assert event["payload"]["first_bad_seq"] == bad and event["payload"]["entries"] == 1

    # The ledger consumes its own alarm into the audit chain.
    from directupi_common.events import EventEnvelope

    assert await h.deliver(EventEnvelope.model_validate(event))
    (entry,) = await h.rows(
        "SELECT * FROM audit_log WHERE entry_type = 'ledger.verification.failed'"
    )
    assert entry.payload["first_bad_seq"] == bad and entry.ref_id == ledger_chain(mid, False)


async def test_audit_chain_failure_is_reported_too(h: Harness) -> None:
    for _ in range(3):
        await h.deliver(make_event("user.login.succeeded", {"user_id": IDS.new("usr")}, None))
    seq = (await h.rows("SELECT seq FROM audit_log ORDER BY seq"))[0].seq
    await tamper(h, "audit_log", f"UPDATE audit_log SET ref_id = 'x' WHERE seq = {seq}")
    assert await verify_all(h.svc) == 1
    (row,) = await h.rows("SELECT payload FROM outbox")
    assert row.payload["payload"]["chain"] == AUDIT_CHAIN
