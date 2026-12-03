"""The public inbound pipeline, hit directly with crafted requests."""

import hashlib
import json
import logging
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest

from app.domain import signing
from app.repo.tables import credits, raw_evidence
from app.services import evidence_aad
from directupi_common.testing import TemporaryDatabase
from tests.helpers import Harness
from tests.support import credit_rows, events, new_merchant, rows

pytestmark = pytest.mark.integration


async def rejected(db: TemporaryDatabase) -> list[str]:
    return [str(e["reason"]) for e in await events(db, "security.callback.rejected")]


async def test_valid_callback_is_stored_encrypted_before_the_credit(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    body = h.callback_body(mid, utr="987654321098")
    raw, headers = h.signed(body)
    r = await h.post_callback(mid, raw, headers)
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    (ev,) = await rows(db, raw_evidence)
    assert ev.signature_valid and ev.adapter == "simulator" and ev.connection_id == f"sim_{mid}"
    assert b"987654321098" not in ev.body_encrypted  # ciphertext, not the body
    assert bytes(ev.body_sha256) == hashlib.sha256(raw).digest()
    assert h.svc.encryptor.decrypt(ev.body_encrypted, aad=evidence_aad(ev.id)) == raw
    assert ev.delete_after - ev.received_at == timedelta(days=180)
    (credit,) = await credit_rows(db)
    assert credit.evidence_ids == [ev.id] and credit.source_event_id == body["source_event_id"]


async def test_duplicate_callback_five_times_is_one_evidence_one_credit(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    for _ in range(5):
        assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert len(await rows(db, raw_evidence)) == 1 and len(await credit_rows(db)) == 1
    assert len(await events(db, "credit.observed")) == 1
    assert await rejected(db) == []  # a replay is a no-op, not an attack event


async def test_same_utr_new_source_event_is_still_one_credit(
    h: Harness, db: TemporaryDatabase
) -> None:
    mid = new_merchant()
    first = h.callback_body(mid, utr="111111111111")
    second = h.callback_body(mid, utr="111111111111")
    for body in (first, second):
        raw, headers = h.signed(body)
        assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert len(await rows(db, raw_evidence)) == 2 and len(await credit_rows(db)) == 1
    (credit,) = await credit_rows(db)
    assert len(credit.evidence_ids) == 2 and not credit.conflict


async def test_utr_is_normalised(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid, utr="ab 12 cd 34 56"))
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert [c.utr for c in await credit_rows(db)] == ["AB12CD3456"]


async def test_replay_outside_the_window_is_rejected(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid), at=h.clock.now() - timedelta(seconds=301))
    r = await h.post_callback(mid, raw, headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_signature"
    raw, headers = h.signed(h.callback_body(mid), at=h.clock.now() + timedelta(seconds=301))
    assert (await h.post_callback(mid, raw, headers)).status_code == 401
    assert await rejected(db) == ["stale_timestamp", "stale_timestamp"]
    assert await credit_rows(db) == [] and await rows(db, raw_evidence) == []


async def test_edge_of_the_window_is_accepted(h: Harness) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid), at=h.clock.now() - timedelta(seconds=300))
    assert (await h.post_callback(mid, raw, headers)).status_code == 200


async def test_bad_signatures(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    tampered = raw.replace(b"10000", b"99999")
    forged_key = h.signed(h.callback_body(mid), secret=b"k" * 40)
    cases = [
        (tampered, headers),
        forged_key,
        (raw, {"content-type": "application/json"}),
        (raw, {**headers, signing.HEADER_NAME: "garbage"}),
        (raw, {**headers, signing.HEADER_NAME: ""}),
    ]
    for body, hdrs in cases:
        r = await h.post_callback(mid, body, hdrs)
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_signature"
    assert await rejected(db) == ["bad_signature"] * 5
    assert await credit_rows(db) == [] and await rows(db, raw_evidence) == []


async def test_rejection_leaks_nothing(
    h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    mid = new_merchant()
    body = h.callback_body(mid, utr="424242424242")
    raw, headers = h.signed(body, secret=b"k" * 40)
    with caplog.at_level(logging.DEBUG):
        assert (await h.post_callback(mid, raw, headers)).status_code == 401
    secret_bits = [
        "424242424242",
        headers[signing.HEADER_NAME],
        headers[signing.HEADER_NAME].split("v1=")[1],
        body["payee_vpa_hash"],
        "pay***@okaxis",
    ]
    (event,) = await events(db, "security.callback.rejected")
    blob = json.dumps(event) + caplog.text
    assert all(bit not in blob for bit in secret_bits)


async def test_accepted_callback_logs_no_body(
    h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid, utr="313131313131"))
    with caplog.at_level(logging.DEBUG):
        assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert "313131313131" not in caplog.text and headers[signing.HEADER_NAME] not in caplog.text


async def test_body_over_64kb(h: Harness, db: TemporaryDatabase) -> None:
    mid = new_merchant()
    raw, headers = h.signed(b"x" * (65 * 1024))
    r = await h.post_callback(mid, raw, headers)
    assert r.status_code == 413 and r.json()["error"]["code"] == "request_too_large"
    assert await credit_rows(db) == []


async def test_body_over_64kb_without_content_length(h: Harness) -> None:
    mid = new_merchant()
    raw, headers = h.signed(b"x" * (65 * 1024))

    async def chunks() -> AsyncIterator[bytes]:
        for i in range(0, len(raw), 8192):
            yield raw[i : i + 8192]

    r = await h.client().post(f"/callbacks/simulator/sim_{mid}", content=chunks(), headers=headers)
    assert r.status_code == 413


@pytest.mark.parametrize("content_type", ["text/plain", "application/xml", "", "application/jsonx"])
async def test_only_json_content_type(h: Harness, content_type: str) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    headers["content-type"] = content_type
    r = await h.post_callback(mid, raw, headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"


async def test_json_with_charset_is_fine(h: Harness) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    headers["content-type"] = "application/json; charset=utf-8"
    assert (await h.post_callback(mid, raw, headers)).status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"extra_field": 1},
        {"livemode": True},
        {"amount_paise": 100.5},
        {"amount_paise": "100"},
        {"amount_paise": 0},
        {"utr": "x"},
        {"credited_at": "not a date"},
        {"payee_vpa_hash": "nothex"},
    ],
)
async def test_malformed_after_valid_signature(
    h: Harness, db: TemporaryDatabase, changes: dict[str, object]
) -> None:
    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid, **changes))
    r = await h.post_callback(mid, raw, headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_parameter"
    assert await rejected(db) == ["malformed"]
    assert await credit_rows(db) == [] and await rows(db, raw_evidence) == []


@pytest.mark.parametrize("raw", [b"not json", b"[]", b"null", b"{"])
async def test_non_object_bodies_are_malformed(
    h: Harness, db: TemporaryDatabase, raw: bytes
) -> None:
    mid = new_merchant()
    raw, headers = h.signed(raw)
    assert (await h.post_callback(mid, raw, headers)).status_code == 400
    assert await rejected(db) == ["malformed"]


async def test_body_for_another_merchant_is_refused(h: Harness, db: TemporaryDatabase) -> None:
    mine, other = new_merchant(), new_merchant()
    raw, headers = h.signed(h.callback_body(other))
    r = await h.post_callback(mine, raw, headers)
    assert r.status_code == 400
    assert await rejected(db) == ["malformed"] and await credit_rows(db) == []


@pytest.mark.parametrize(
    "path",
    ["/callbacks/simulator/nonsense", "/callbacks/simulator/sim_mer_nope", "/callbacks/phonepe/x"],
)
async def test_unknown_connection_is_404_without_events(
    h: Harness, db: TemporaryDatabase, path: str
) -> None:
    raw, headers = h.signed(b"{}")
    r = await h.client().post(path, content=raw, headers=headers)
    assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing"
    assert await events(db) == []


async def test_credit_is_per_tenant_and_utr(h: Harness, db: TemporaryDatabase) -> None:
    a, b = new_merchant(), new_merchant()
    for mid in (a, b):
        raw, headers = h.signed(h.callback_body(mid, utr="555555555555"))
        assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert {c.merchant_id for c in await credit_rows(db)} == {a, b}


async def test_rls_hides_everything_without_a_tenant_context(
    h: Harness, db: TemporaryDatabase
) -> None:
    from sqlalchemy import func, select

    mid = new_merchant()
    raw, headers = h.signed(h.callback_body(mid))
    assert (await h.post_callback(mid, raw, headers)).status_code == 200
    assert len(await credit_rows(db)) == 1
    async with db.app.connect() as conn:
        for table in (credits, raw_evidence):
            assert (await conn.execute(select(func.count()).select_from(table))).scalar_one() == 0
