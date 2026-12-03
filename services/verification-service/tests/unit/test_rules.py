import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.domain import rules
from app.domain.rules import CallbackBody, OrderFacts, Scenario
from directupi_common.ids import RandomIdGenerator

MID = RandomIdGenerator().new("mer")
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
HASH = "a" * 64


def body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "source_event_id": "spy_01",
        "merchant_id": MID,
        "livemode": False,
        "utr": "123456789012",
        "amount_paise": 10_000,
        "payee_vpa_hash": HASH,
        "payee_vpa_masked": "tes***@simulator",
        "payer_vpa_masked": "pay***@okaxis",
        "tr": "DUABCDEFGHIJKL",
        "credited_at": "2026-12-03T10:00:00Z",
    }
    return {**base, **changes}


def parse(**changes: Any) -> CallbackBody:
    return CallbackBody.model_validate_json(json.dumps(body(**changes)))


class TestUtr:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("123456789012", "123456789012"),
            (" ab 12 cd\t34 ", "AB12CD34"),
            ("x\n9y8z7w", "X9Y8Z7W"),
        ],
    )
    def test_normalise(self, raw: str, expected: str) -> None:
        assert rules.normalise_utr(raw) == expected

    def test_body_normalises_utr(self) -> None:
        assert parse(utr="ab 12 34 cd").utr == "AB1234CD"

    @pytest.mark.parametrize("utr", ["", "12345", "a" * 36, "12-34-56-78", "१२३४५६७८"])
    def test_bad_utr_rejected(self, utr: str) -> None:
        with pytest.raises(ValidationError):
            parse(utr=utr)


class TestCallbackBody:
    def test_valid(self) -> None:
        b = parse()
        assert b.amount_paise == 10_000 and isinstance(b.amount_paise, int)
        assert b.credited_at == NOW

    def test_nullable_fields(self) -> None:
        b = parse(tr=None, payer_vpa_masked=None)
        assert b.tr is None and b.payer_vpa_masked is None

    @pytest.mark.parametrize(
        "changes",
        [
            {"extra": 1},
            {"livemode": True},
            {"livemode": "false"},
            {"amount_paise": 0},
            {"amount_paise": -5},
            {"amount_paise": "100"},
            {"amount_paise": 100.0},
            {"amount_paise": 100.5},
            {"amount_paise": True},
            {"amount_paise": rules.MAX_AMOUNT_PAISE + 1},
            {"merchant_id": "mer_nope"},
            {"payee_vpa_hash": "A" * 64},
            {"payee_vpa_hash": "a" * 63},
            {"tr": "du-nope"},
            {"source_event_id": ""},
            {"source_event_id": "a b"},
            {"payee_vpa_masked": ""},
            {"credited_at": "2026-12-03T10:00:00"},
            {"credited_at": "yesterday"},
            {"status": "success"},
        ],
    )
    def test_rejected(self, changes: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            parse(**changes)

    def test_missing_field_rejected(self) -> None:
        raw = body()
        del raw["utr"]
        with pytest.raises(ValidationError):
            CallbackBody.model_validate_json(json.dumps(raw))

    def test_ledger_body_accepts_status(self) -> None:
        raw = json.dumps(body(status="failed"))
        assert rules.LedgerBody.model_validate_json(raw).status == "failed"
        assert rules.LedgerBody.model_validate_json(json.dumps(body())).status == "success"

    @given(amount=st.integers(min_value=1, max_value=rules.MAX_AMOUNT_PAISE))
    def test_amounts_stay_integer_paise(self, amount: int) -> None:
        b = parse(amount_paise=amount)
        assert b.amount_paise == amount and type(b.amount_paise) is int

    @given(amount=st.floats(allow_nan=False, allow_infinity=False, width=64))
    def test_floats_never_become_paise(self, amount: float) -> None:
        with pytest.raises(ValidationError):
            CallbackBody.model_validate_json(json.dumps(body(amount_paise=amount)))


def order(payable: int = 10_000) -> OrderFacts:
    return OrderFacts("ord_x", "DUABCDEFGHIJKL", payable, HASH, NOW + timedelta(minutes=15))


class TestPlans:
    def plan(self, scenario: Scenario, payable: int = 10_000) -> list[rules.PaymentPlan]:
        return rules.plan_payments(scenario, order(payable), now=NOW, other_payee_hash="b" * 64)

    def test_paid(self) -> None:
        (p,) = self.plan(Scenario.PAID)
        assert (p.amount_paise, p.payee_vpa_hash, p.status, p.callback) == (
            10_000,
            HASH,
            "success",
            "pending",
        )
        assert p.credited_at == NOW

    @pytest.mark.parametrize(
        ("payable", "expected"), [(10_000, 9_900), (101, 1), (100, 200), (1, 101)]
    )
    def test_wrong_amount(self, payable: int, expected: int) -> None:
        assert self.plan(Scenario.PAID_WRONG_AMOUNT, payable)[0].amount_paise == expected

    @given(payable=st.integers(min_value=1, max_value=rules.MAX_AMOUNT_PAISE))
    def test_wrong_amount_is_positive_and_different(self, payable: int) -> None:
        wrong = rules.wrong_amount(payable)
        assert wrong >= 1 and wrong != payable and type(wrong) is int

    def test_late(self) -> None:
        assert self.plan(Scenario.PAID_LATE)[0].credited_at == NOW + timedelta(minutes=17)

    def test_twice(self) -> None:
        assert len(self.plan(Scenario.PAID_TWICE)) == 2

    def test_lost(self) -> None:
        assert self.plan(Scenario.CALLBACK_LOST)[0].callback == "lost"

    def test_forged_is_not_a_real_payment(self) -> None:
        (p,) = self.plan(Scenario.CALLBACK_FORGED)
        assert p.status == "failed" and p.callback == "forged"

    def test_payee_mismatch(self) -> None:
        (p,) = self.plan(Scenario.PAYEE_MISMATCH)
        assert p.payee_vpa_hash == "b" * 64 and p.payee_vpa_masked == "som***@okaxis"

    def test_adapter_down_pays_normally(self) -> None:
        assert self.plan(Scenario.ADAPTER_DOWN) == self.plan(Scenario.PAID)

    def test_every_scenario_is_planned(self) -> None:
        for scenario in Scenario:
            assert self.plan(scenario)


def test_settings_need_exactly_one_key_source() -> None:
    import secrets

    from app.settings import Settings

    base: dict[str, object] = {
        "service_name": "verification-service",
        "environment": "test",
        "database_url": "postgresql+asyncpg://u@h/d",
        "field_key": secrets.token_urlsafe(32),
        "vpa_hash_key": secrets.token_urlsafe(32),
        "simulator_secret": secrets.token_urlsafe(32),
    }
    with pytest.raises(ValidationError):
        Settings.model_validate(base)
    with pytest.raises(ValidationError):
        Settings.model_validate(
            {**base, "internal_jwks": "{}", "internal_jwks_url": "http://identity/j"}
        )
    ok = Settings.model_validate(
        {**base, "internal_jwks_url": "http://identity-api:8000/.well-known/jwks.json"}
    )
    assert ok.internal_jwks is None and ok.lookup_schedule_seconds == [20, 90, 300]
    assert ok.sim_callback_delay_seconds == 2 and ok.adapter_down_seconds == 300
    bad_values: list[dict[str, list[int]]] = [
        {"lookup_schedule_seconds": [1, 2, 3, 4]},
        {"lookup_schedule_seconds": []},
    ]
    for bad in bad_values:
        with pytest.raises(ValidationError):
            Settings.model_validate({**base, "internal_jwks": "{}", **bad})
    with pytest.raises(ValidationError):
        Settings.model_validate({**base, "internal_jwks": "{}", "simulator_secret": "weak"})
