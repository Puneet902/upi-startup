from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from directupi_common.clock import FakeClock
from directupi_common.db import TenantContext, disable_tenant_rls_sql, enable_tenant_rls_sql
from directupi_common.errors import ApiError
from directupi_common.events import EventEnvelope, new_event
from directupi_common.idempotency import request_fingerprint, validate_idempotency_key
from directupi_common.ids import SequentialIdGenerator
from directupi_common.outbox import retry_delay

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
MER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"


class TestTenantContext:
    def test_valid(self) -> None:
        ctx = TenantContext(MER, livemode=False)
        assert ctx.livemode is False

    @pytest.mark.parametrize(
        "merchant_id", ["", "mer_", "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1", "x' OR 1=1 --"]
    )
    def test_rejects_bad_merchant_id(self, merchant_id: str) -> None:
        with pytest.raises(ValueError, match="merchant_id"):
            TenantContext(merchant_id, livemode=True)

    def test_rejects_non_bool_livemode(self) -> None:
        with pytest.raises(ValueError, match="livemode"):
            TenantContext(MER, livemode="false")  # type: ignore[arg-type]


class TestRlsSql:
    def test_enable_statements(self) -> None:
        stmts = enable_tenant_rls_sql("orders")
        assert stmts[0] == 'ALTER TABLE "orders" ENABLE ROW LEVEL SECURITY'
        assert stmts[1] == 'ALTER TABLE "orders" FORCE ROW LEVEL SECURITY'
        policy = stmts[2]
        assert 'CREATE POLICY tenant_isolation ON "orders"' in policy
        assert policy.count("current_setting('app.merchant_id', true)") == 2  # USING and WITH CHECK
        assert policy.count("current_setting('app.livemode', true), '')::boolean") == 2

    def test_disable_statements(self) -> None:
        assert disable_tenant_rls_sql("orders") == [
            'DROP POLICY IF EXISTS tenant_isolation ON "orders"',
            'ALTER TABLE "orders" NO FORCE ROW LEVEL SECURITY',
            'ALTER TABLE "orders" DISABLE ROW LEVEL SECURITY',
        ]

    @pytest.mark.parametrize(
        "name", ["", "Orders", "orders; DROP TABLE x", 'o"rders', "1orders", "a" * 64]
    )
    def test_rejects_unsafe_identifiers(self, name: str) -> None:
        with pytest.raises(ValueError, match="identifier"):
            enable_tenant_rls_sql(name)


class TestEvents:
    def _event(self, **kw: object) -> EventEnvelope:
        ids = SequentialIdGenerator(FakeClock(T0))
        args: dict[str, object] = {
            "producer": "order-service",
            "livemode": False,
            "merchant_id": MER,
            "ids": ids,
            "clock": FakeClock(T0),
        }
        args.update(kw)
        return new_event("order.paid", {"order_id": "ord_x"}, **args)  # type: ignore[arg-type]

    def test_new_event_fields(self) -> None:
        ev = self._event()
        assert ev.event_id.startswith("evt_")
        assert ev.schema_version == 1
        assert ev.occurred_at == T0
        assert ev.subject == "test.order.paid"
        assert self._event(livemode=True).subject == "live.order.paid"

    def test_wire_format_uses_z(self) -> None:
        assert '"occurred_at":"2026-11-28T10:00:00Z"' in self._event().to_json()

    def test_round_trip(self) -> None:
        ev = self._event()
        assert EventEnvelope.model_validate_json(ev.to_json()) == ev

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("event_type", "OrderPaid"),
            ("event_type", "order"),
            ("event_id", "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"),
            ("merchant_id", "not-a-merchant"),
            ("schema_version", 0),
            ("producer", "Order Service"),
            ("occurred_at", datetime(2026, 1, 1)),  # noqa: DTZ001
            ("livemode", "false"),
        ],
    )
    def test_rejects_invalid(self, field: str, value: object) -> None:
        data = self._event().model_dump()
        data[field] = value
        with pytest.raises(ValidationError):
            EventEnvelope.model_validate(data)

    def test_rejects_unknown_fields(self) -> None:
        data = self._event().model_dump()
        data["extra"] = 1
        with pytest.raises(ValidationError):
            EventEnvelope.model_validate(data)


class TestIdempotencyHelpers:
    def test_fingerprint_is_stable_and_sensitive(self) -> None:
        a = request_fingerprint("post", "/v1/orders", b'{"amount_paise":45000}')
        assert a == request_fingerprint("POST", "/v1/orders", b'{"amount_paise":45000}')
        assert a != request_fingerprint("POST", "/v1/orders", b'{"amount_paise":45001}')
        assert a != request_fingerprint("POST", "/v1/orders/x", b'{"amount_paise":45000}')
        assert len(a) == 64

    @pytest.mark.parametrize("key", ["a", "7f9c2d1e-uuid-like", "x" * 255])
    def test_valid_keys(self, key: str) -> None:
        assert validate_idempotency_key(key) == key

    def test_missing_key(self) -> None:
        with pytest.raises(ApiError) as exc:
            validate_idempotency_key("")
        assert exc.value.code == "idempotency_key_missing"

    @pytest.mark.parametrize("key", ["x" * 256, "has space", "tab\there", "ünicode"])
    def test_invalid_keys(self, key: str) -> None:
        with pytest.raises(ApiError) as exc:
            validate_idempotency_key(key)
        assert exc.value.code == "invalid_idempotency_key"


class TestRetryDelay:
    def test_grows_and_caps(self) -> None:
        cap = timedelta(minutes=5)
        delays = [retry_delay(n, cap=cap, jitter=lambda: 1.0) for n in range(1, 12)]
        assert delays[0] == timedelta(seconds=1)
        assert delays[1] == timedelta(seconds=2)
        assert delays[-1] == cap
        assert delays == sorted(delays)

    def test_jitter_shrinks_only(self) -> None:
        assert retry_delay(3, cap=timedelta(minutes=5), jitter=lambda: 0.5) == timedelta(seconds=2)
