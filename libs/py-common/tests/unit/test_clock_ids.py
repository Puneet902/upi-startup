from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from directupi_common.clock import FakeClock, SystemClock, ensure_utc, to_wire
from directupi_common.ids import (
    KNOWN_PREFIXES,
    IdError,
    RandomIdGenerator,
    SequentialIdGenerator,
    is_valid_id,
    ulid_timestamp,
)

T0 = datetime(2026, 11, 28, 10, 0, 0, tzinfo=UTC)


class TestClock:
    def test_system_clock_is_utc_aware(self) -> None:
        now = SystemClock().now()
        assert now.tzinfo is not None
        assert now.utcoffset() == timedelta(0)

    def test_fake_clock_advance(self) -> None:
        clock = FakeClock(T0)
        assert clock.now() == T0
        clock.advance(seconds=90)
        assert clock.now() == T0 + timedelta(seconds=90)

    def test_fake_clock_rejects_naive(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            FakeClock(datetime(2026, 1, 1))  # noqa: DTZ001

    def test_fake_clock_rejects_going_backwards(self) -> None:
        with pytest.raises(ValueError, match="backwards"):
            FakeClock(T0).advance(seconds=-1)

    def test_ensure_utc_converts_offsets(self) -> None:
        ist = timezone(timedelta(hours=5, minutes=30))
        assert ensure_utc(datetime(2026, 11, 28, 15, 30, tzinfo=ist)) == T0

    def test_to_wire_uses_z(self) -> None:
        assert to_wire(T0) == "2026-11-28T10:00:00Z"
        assert to_wire(T0.replace(microsecond=123456)) == "2026-11-28T10:00:00.123Z"

    def test_to_wire_rejects_naive(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            to_wire(datetime(2026, 1, 1))  # noqa: DTZ001


class TestIds:
    def test_documented_prefixes_present(self) -> None:
        assert {"mer", "ord", "crd", "mat", "whk", "evt", "key", "req"} <= KNOWN_PREFIXES

    def test_random_id_shape(self) -> None:
        gen = RandomIdGenerator(FakeClock(T0))
        new_id = gen.new("ord")
        assert new_id.startswith("ord_")
        assert len(new_id) == 4 + 26
        assert is_valid_id(new_id, "ord")
        assert ulid_timestamp(new_id) == T0

    def test_unknown_prefix_rejected(self) -> None:
        gen = RandomIdGenerator()
        with pytest.raises(IdError):
            gen.new("xyz")
        with pytest.raises(IdError):
            gen.new("ord_")

    def test_ids_unique_and_sortable_by_time(self) -> None:
        clock = FakeClock(T0)
        gen = RandomIdGenerator(clock)
        first = [gen.new("evt") for _ in range(500)]
        assert len(set(first)) == 500
        clock.advance(milliseconds=1)
        later = gen.new("evt")
        assert all(later > x for x in first)

    def test_sequential_generator_is_deterministic(self) -> None:
        a = SequentialIdGenerator(FakeClock(T0))
        b = SequentialIdGenerator(FakeClock(T0))
        assert [a.new("mer") for _ in range(3)] == [b.new("mer") for _ in range(3)]
        assert a.new("mer") != a.new("mer")

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "ord",
            "ord_",
            "ord_01JDXYZ",
            "ORD_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0TU",
            "ord_81JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "foo_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "ord-01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
        ],
    )
    def test_invalid_ids(self, value: str) -> None:
        assert not is_valid_id(value)

    def test_prefix_mismatch(self) -> None:
        new_id = RandomIdGenerator().new("ord")
        assert not is_valid_id(new_id, "mer")

    @given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1)))  # noqa: DTZ001
    def test_timestamp_round_trip(self, dt: datetime) -> None:
        aware = dt.replace(tzinfo=UTC, microsecond=(dt.microsecond // 1000) * 1000)
        new_id = RandomIdGenerator(FakeClock(aware)).new("crd")
        assert ulid_timestamp(new_id) == aware


def test_extra_prefixes() -> None:
    gen = RandomIdGenerator(extra_prefixes=frozenset({"nte"}))
    note = gen.new("nte")
    assert is_valid_id(note, "nte", extra_prefixes=frozenset({"nte"}))
    assert not is_valid_id(note)
    with pytest.raises(IdError):
        RandomIdGenerator(extra_prefixes=frozenset({"BAD!"}))
    with pytest.raises(IdError):
        RandomIdGenerator().new("nte")
