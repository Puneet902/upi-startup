import hashlib
from datetime import UTC, datetime

import pytest

from app.domain.chain import (
    GENESIS,
    CanonicalError,
    Entry,
    canonical_json,
    entry_body,
    entry_hash,
    ledger_chain,
    parse_ledger_chain,
    payload_hash,
    trunc_ms,
)

MER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"


def golden_entry() -> Entry:
    return Entry(
        merchant_id=MER,
        livemode=False,
        entry_type="order.paid",
        ref_id="ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T2",
        source_event_id="evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T3",
        payload_hash=bytes.fromhex("11" * 32),
        payload={"order_id": "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T2", "amount_paise": 49900},
        occurred_at=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        recorded_at=datetime(2026, 12, 3, 10, 0, 1, 234567, tzinfo=UTC),
    )


# The hash definition, written out by hand: if anyone changes the canonical form, this fails.
GOLDEN_BODY = (
    '{"entry_type":"order.paid","livemode":false,'
    f'"merchant_id":"{MER}",'
    '"occurred_at":"2026-12-03T10:00:00Z",'
    '"payload":{"amount_paise":49900,"order_id":"ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T2"},'
    f'"payload_hash":"{"11" * 32}",'
    '"recorded_at":"2026-12-03T10:00:01.234Z",'
    '"ref_id":"ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T2",'
    '"source_event_id":"evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T3"}'
)
GOLDEN_HASH = "ca542699f305fa65b710c72c35b6f75c90f58eae6070d1e996e12d24e2063312"


def test_canonical_form_is_exactly_the_documented_one() -> None:
    assert canonical_json(entry_body(golden_entry())).decode() == GOLDEN_BODY


def test_golden_vector() -> None:
    expected = hashlib.sha256(GENESIS + GOLDEN_BODY.encode()).hexdigest()
    assert entry_hash(GENESIS, golden_entry()).hex() == expected == GOLDEN_HASH


def test_hash_depends_on_prev_and_on_every_field() -> None:
    base = golden_entry()
    reference = entry_hash(GENESIS, base)
    assert entry_hash(b"\x01" * 32, base) != reference
    changes: dict[str, object] = {
        "merchant_id": "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T9",
        "livemode": True,
        "entry_type": "order.expired",
        "ref_id": "ord_other",
        "source_event_id": "evt_other",
        "payload_hash": b"\x22" * 32,
        "payload": {"amount_paise": 49901},
        "occurred_at": datetime(2026, 12, 3, 10, 0, 1, tzinfo=UTC),
        "recorded_at": datetime(2026, 12, 3, 10, 0, 2, tzinfo=UTC),
    }
    for name, value in changes.items():
        altered = Entry(**{**base.__dict__, name: value})
        assert entry_hash(GENESIS, altered) != reference, name


def test_hash_rejects_bad_prev() -> None:
    with pytest.raises(CanonicalError):
        entry_hash(b"short", golden_entry())


def test_canonical_json_sorted_compact_utf8_ints() -> None:
    assert canonical_json({"b": 1, "a": [True, None, "é"]}) == b'{"a":[true,null,"\xc3\xa9"],"b":1}'
    assert canonical_json({"big": 2**62}) == b'{"big":4611686018427387904}'


@pytest.mark.parametrize("bad", [1.5, {"x": 0.1}, [1.0], {1: "a"}, {"s": {1, 2}}, b"raw"])
def test_canonical_json_rejects_floats_and_odd_types(bad: object) -> None:
    with pytest.raises(CanonicalError):
        canonical_json(bad)


def test_payload_hash_is_over_the_full_payload() -> None:
    full = {"a": 1, "vpa": "x@y", "nested": {"k": ["v"]}}
    assert payload_hash(full) == hashlib.sha256(canonical_json(full)).digest()
    assert payload_hash({**full, "extra": 1}) != payload_hash(full)


def test_trunc_ms() -> None:
    dt = datetime(2026, 1, 1, 0, 0, 0, 123987, tzinfo=UTC)
    assert trunc_ms(dt).microsecond == 123000


def test_chain_keys_roundtrip() -> None:
    key = ledger_chain(MER, True)
    assert key == f"ledger:{MER}:true"
    assert parse_ledger_chain(key) == (MER, True)
    assert parse_ledger_chain(ledger_chain(MER, False)) == (MER, False)
    assert parse_ledger_chain("audit") is None
    assert parse_ledger_chain("ledger:x:maybe") is None
