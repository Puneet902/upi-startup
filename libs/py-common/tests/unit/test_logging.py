import io
import json
import logging
from collections.abc import Iterator

import pytest

from directupi_common.clock import FakeClock
from directupi_common.logging import configure_logging, log_context, redact, redact_value

# Test-only fake values; none of these are real credentials.
SENSITIVE = {
    "vpa": "ramesh.kumar@okicici",
    "vpa2": "9876543210@ybl",
    "email": "priya.sharma+test@example.co.in",
    "phone": "+91 9876543210",
    "phone2": "98765 43210",
    "sk": "du_live_sk_4f8Kq2Zp9Lx7Vw3Nm1Rt",
    "pk": "du_test_pk_9Zx8Cv7Bn6Mm5Ll4Kk3J",
    # Real format: du_{mode}_{kind}_{key_id}_{secret}; key_id itself contains an underscore.
    # Assembled at runtime so secret scanners don't flag a key-shaped literal in source.
    "full_key": "_".join(
        [
            "du",
            "test",
            "sk",
            "key",
            "01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "4f8Kq2Zp9Lx7Vw3Nm1Rt5Yb8Cd2Ef6Gh0Jk3Lm7Np9",
        ]
    ),
    "whsec": "whsec_Q2l2aWxpemVkU2VjcmV0VmFsdWUxMjM0",
    # Assembled at runtime so secret scanners do not flag a JWT-shaped literal in source.
    "jwt": ".".join(["eyJhbGciOiJFZERTQSJ9", "eyJzdWIiOiJtZXJfMSJ9", "c2lnbmF0dXJlLXZhbHVl"]),
    "bearer": "Bearer abcDEF123ghiJKL456",
}


class TestRedactText:
    @pytest.mark.parametrize("name", list(SENSITIVE))
    def test_sensitive_values_removed(self, name: str) -> None:
        value = SENSITIVE[name]
        out = redact(f"before {value} after")
        core = value.split()[-1]
        assert core not in out, out
        assert out.startswith("before ")
        assert out.endswith(" after")

    def test_vpa_keeps_handle_only(self) -> None:
        assert redact("pay ramesh.kumar@okicici now") == "pay ***@okicici now"

    def test_email_keeps_domain_only(self) -> None:
        assert redact("mail a.b@example.com") == "mail ***@example.com"

    def test_key_keeps_mode_and_kind(self) -> None:
        assert redact(SENSITIVE["sk"]) == "du_live_sk_[REDACTED]"

    def test_full_key_format_fully_redacted(self) -> None:
        out = redact(f"bad key {SENSITIVE['full_key']} rejected")
        assert out == "bad key du_test_sk_[REDACTED] rejected"
        assert "01JDQ8Z3" not in out and "4f8Kq2Zp" not in out

    @pytest.mark.parametrize(
        "text",
        [
            "password=hunter2hunter2",
            "api_key: abcd1234",
            'secret="s3cr3t-value"',
            "csrf_token=zzz999",
            "Authorization: Basic dXNlcjpwYXNz",
        ],
    )
    def test_key_value_pairs(self, text: str) -> None:
        out = redact(text)
        assert "[REDACTED]" in out
        for secret in ("hunter2hunter2", "abcd1234", "s3cr3t-value", "zzz999", "dXNlcjpwYXNz"):
            assert secret not in out

    @pytest.mark.parametrize(
        "text",
        [
            "ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "amount_paise=45007",
            "status changed paid -> refunded",
            "merchant mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1 livemode=false",
        ],
    )
    def test_ordinary_text_unchanged(self, text: str) -> None:
        assert redact(text) == text


class TestRedactValue:
    def test_nested_structures_and_key_names(self) -> None:
        payload = {
            "order": {"payer_vpa": "ramesh@okaxis", "amount_paise": 45000},
            "headers": {"Authorization": "anything", "Cookie": "sid=1", "X-Request-Id": "req_1"},
            "password": "plain",
            "list": ["9876543210", 7, None, True],
            "shipping_pin": "500081",
        }
        out = redact_value(payload)
        assert out["order"] == {"payer_vpa": "***@okaxis", "amount_paise": 45000}
        assert out["headers"]["Authorization"] == "[REDACTED]"
        assert out["headers"]["Cookie"] == "[REDACTED]"
        assert out["headers"]["X-Request-Id"] == "req_1"
        assert out["password"] == "[REDACTED]"
        assert out["list"] == ["[PHONE]", 7, None, True]
        assert out["shipping_pin"] == "500081"

    def test_does_not_mutate_input(self) -> None:
        payload = {"password": "x"}
        redact_value(payload)
        assert payload == {"password": "x"}


@pytest.fixture
def captured() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    configure_logging(
        "order-service", "DEBUG", stream=stream, clock=FakeClock.at("2026-11-28T10:00:00Z")
    )
    yield stream
    logging.getLogger().handlers.clear()


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


class TestJsonLogger:
    def test_emits_json_with_required_fields(self, captured: io.StringIO) -> None:
        logging.getLogger("order").info("order created")
        (line,) = _lines(captured)
        assert line["msg"] == "order created"
        assert line["level"] == "INFO"
        assert line["service"] == "order-service"
        assert line["ts"] == "2026-11-28T10:00:00Z"
        for field in ("request_id", "merchant_id", "livemode"):
            assert field in line and line[field] is None

    def test_context_fields(self, captured: io.StringIO) -> None:
        with log_context(request_id="req_1", merchant_id="mer_1", livemode=False):
            logging.getLogger("order").info("inside")
        logging.getLogger("order").info("outside")
        inside, outside = _lines(captured)
        assert (inside["request_id"], inside["merchant_id"], inside["livemode"]) == (
            "req_1",
            "mer_1",
            False,
        )
        assert outside["request_id"] is None

    def test_nested_context_restores(self, captured: io.StringIO) -> None:
        with log_context(request_id="req_outer"):
            with log_context(merchant_id="mer_2", livemode=True):
                logging.getLogger("x").info("deep")
            logging.getLogger("x").info("shallow")
        deep, shallow = _lines(captured)
        assert deep["request_id"] == "req_outer" and deep["merchant_id"] == "mer_2"
        assert shallow["merchant_id"] is None

    def test_message_args_and_extras_redacted(self, captured: io.StringIO) -> None:
        log = logging.getLogger("verification")
        log.info(
            "credit from %s",
            SENSITIVE["vpa"],
            extra={"payload": {"token": "t0k3n", "phone": "9876543210"}},
        )
        raw = captured.getvalue()
        assert "ramesh.kumar" not in raw
        assert "t0k3n" not in raw
        assert "9876543210" not in raw
        (line,) = _lines(captured)
        assert line["payload"] == {"token": "[REDACTED]", "phone": "[PHONE]"}

    def test_exceptions_logged_redacted(self, captured: io.StringIO) -> None:
        try:
            raise ValueError(f"bad key {SENSITIVE['sk']}")
        except ValueError:
            logging.getLogger("edge").exception("boom")
        (line,) = _lines(captured)
        assert "ValueError" in str(line["exc"])
        assert "4f8Kq2Zp9Lx7Vw3Nm1Rt" not in captured.getvalue()

    def test_reserved_fields_cannot_be_spoofed(self, captured: io.StringIO) -> None:
        with log_context(merchant_id="mer_real"):
            logging.getLogger("x").info(
                "spoof", extra={"merchant_id_override": 1, "service": "evil"}
            )
        (line,) = _lines(captured)
        assert line["merchant_id"] == "mer_real"
        assert line["service"] == "order-service"

    def test_level_filtering(self) -> None:
        stream = io.StringIO()
        configure_logging("svc", "WARNING", stream=stream)
        logging.getLogger("x").info("hidden")
        logging.getLogger("x").warning("shown")
        logging.getLogger().handlers.clear()
        assert [json.loads(x)["msg"] for x in stream.getvalue().splitlines()] == ["shown"]
