from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from directupi_common.money import (
    MoneyError,
    format_inr,
    paise_to_rupee_str,
    require_paise,
    rupee_str_to_paise,
)


class TestRequirePaise:
    @pytest.mark.parametrize("value", [1, 100, 45_000, 10_000_000, 50_000_000])
    def test_accepts_positive_ints(self, value: int) -> None:
        assert require_paise(value) == value

    @pytest.mark.parametrize(
        "value", [450.0, 450.5, Decimal("450"), "450", True, False, None, [450]]
    )
    def test_rejects_non_int_types(self, value: object) -> None:
        with pytest.raises(MoneyError):
            require_paise(value)

    @pytest.mark.parametrize("value", [0, -1, -45_000])
    def test_rejects_zero_and_negative(self, value: int) -> None:
        with pytest.raises(MoneyError):
            require_paise(value)

    def test_allow_zero_flag(self) -> None:
        assert require_paise(0, allow_zero=True) == 0
        with pytest.raises(MoneyError):
            require_paise(-1, allow_zero=True)


class TestRupeeStrings:
    @pytest.mark.parametrize(
        ("paise", "text"),
        [(1, "0.01"), (99, "0.99"), (100, "1.00"), (45_007, "450.07"), (10_000_000, "100000.00")],
    )
    def test_round_trip_examples(self, paise: int, text: str) -> None:
        assert paise_to_rupee_str(paise) == text
        assert rupee_str_to_paise(text) == paise

    @pytest.mark.parametrize("text", ["450", "450.0", "450.7"])
    def test_parses_short_decimals(self, text: str) -> None:
        expected = {"450": 45_000, "450.0": 45_000, "450.7": 45_070}[text]
        assert rupee_str_to_paise(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "",
            " ",
            "450.071",
            "-450.00",
            "+450",
            "1e3",
            "4,500.00",
            "450.",
            ".50",
            "NaN",
            "inf",
            "0",
            "0.00",
            "४५०",
            "450.00 ",
            "0x10",
        ],
    )
    def test_rejects_malformed_or_non_positive(self, text: str) -> None:
        with pytest.raises(MoneyError):
            rupee_str_to_paise(text)

    def test_rejects_non_string(self) -> None:
        with pytest.raises(MoneyError):
            rupee_str_to_paise(450.07)  # type: ignore[arg-type]

    @given(st.integers(min_value=1, max_value=10**15))
    def test_round_trip_property(self, paise: int) -> None:
        assert rupee_str_to_paise(paise_to_rupee_str(paise)) == paise


class TestFormatInr:
    @pytest.mark.parametrize(
        ("paise", "text"),
        [
            (1, "₹0.01"),
            (45_007, "₹450.07"),
            (100_000, "₹1,000.00"),
            (10_000_000, "₹1,00,000.00"),
            (1_234_567_890, "₹1,23,45,678.90"),
        ],
    )
    def test_indian_grouping(self, paise: int, text: str) -> None:
        assert format_inr(paise) == text

    def test_rejects_float(self) -> None:
        with pytest.raises(MoneyError):
            format_inr(450.07)  # type: ignore[arg-type]
