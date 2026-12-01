import json

import pytest

from directupi_common.errors import CATALOGUE, ApiError, ErrorType, internal_error


def test_example_from_api_spec() -> None:
    err = ApiError(
        "amount_out_of_range",
        "amount_paise must be between 100 and 10000000.",
        param="amount_paise",
    )
    assert err.http_status == 400
    assert err.to_body("req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1") == {
        "error": {
            "type": "invalid_request_error",
            "code": "amount_out_of_range",
            "message": "amount_paise must be between 100 and 10000000.",
            "param": "amount_paise",
            "request_id": "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "doc_url": "https://docs.directupi.in/errors/amount_out_of_range",
        }
    }


@pytest.mark.parametrize(
    ("code", "status", "etype"),
    [
        ("unknown_field", 400, ErrorType.INVALID_REQUEST),
        ("invalid_api_key", 401, ErrorType.AUTHENTICATION),
        ("merchant_suspended", 403, ErrorType.PERMISSION),
        ("resource_missing", 404, ErrorType.NOT_FOUND),
        ("reference_in_use", 409, ErrorType.CONFLICT),
        ("idempotency_key_reused", 422, ErrorType.IDEMPOTENCY),
        ("rate_limited", 429, ErrorType.RATE_LIMIT),
        ("internal_error", 500, ErrorType.API),
        ("service_unavailable", 503, ErrorType.API),
        ("upstream_timeout", 504, ErrorType.API),
    ],
)
def test_catalogue_status_mapping(code: str, status: int, etype: ErrorType) -> None:
    err = ApiError(code)
    assert err.http_status == status
    assert err.error_type is etype
    assert err.to_body("req_x")["error"]["message"]  # default message present


def test_every_catalogue_entry_has_message() -> None:
    assert all(entry.message for entry in CATALOGUE.values())


def test_unknown_code_is_programmer_error() -> None:
    with pytest.raises(ValueError, match="not in the error catalogue"):
        ApiError("made_up_code")


def test_param_omitted_when_absent() -> None:
    body = ApiError("resource_missing").to_body("req_x")
    assert "param" not in body["error"]


def test_internal_error_never_leaks_exception_text() -> None:
    try:
        raise RuntimeError(
            "psycopg: connection to db-primary.internal:5432 failed, password=hunter2hunter2"
        )
    except RuntimeError as exc:
        err = internal_error(exc)
    dumped = json.dumps(err.to_body("req_x"))
    assert "db-primary" not in dumped
    assert "hunter2" not in dumped
    assert "psycopg" not in dumped
    assert err.http_status == 500


def test_message_is_redacted() -> None:
    err = ApiError("invalid_api_key", "Key du_live_sk_abc123DEF456 is invalid")
    assert "abc123DEF456" not in json.dumps(err.to_body("req_x"))


def test_headers_carried() -> None:
    err = ApiError("rate_limited", headers={"Retry-After": "5"})
    assert err.headers == {"Retry-After": "5"}
    assert ApiError("rate_limited").headers == {}
