"""Public error envelope and catalogue (docs/04 §5). Codes not in the catalogue cannot be raised:
add a code here and to docs/04 in the same PR."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from directupi_common.logging import redact

DOC_URL_BASE = "https://docs.directupi.in/errors/"


class ErrorType(StrEnum):
    INVALID_REQUEST = "invalid_request_error"
    AUTHENTICATION = "authentication_error"
    PERMISSION = "permission_error"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict_error"
    IDEMPOTENCY = "idempotency_error"
    RATE_LIMIT = "rate_limit_error"
    API = "api_error"


@dataclass(frozen=True, slots=True)
class CatalogueEntry:
    type: ErrorType
    http_status: int
    message: str


def _e(t: ErrorType, status: int, message: str) -> CatalogueEntry:
    return CatalogueEntry(t, status, message)


_IR, _AU, _PE = ErrorType.INVALID_REQUEST, ErrorType.AUTHENTICATION, ErrorType.PERMISSION
_NF, _CO, _ID = ErrorType.NOT_FOUND, ErrorType.CONFLICT, ErrorType.IDEMPOTENCY
_RL, _API = ErrorType.RATE_LIMIT, ErrorType.API

CATALOGUE: dict[str, CatalogueEntry] = {
    "unknown_field": _e(_IR, 400, "The request contains a field that is not allowed."),
    "amount_out_of_range": _e(_IR, 400, "The amount is outside the allowed range."),
    "invalid_reference": _e(_IR, 400, "The reference is not valid."),
    "return_url_not_allowed": _e(
        _IR, 400, "The return URL is not on the merchant's allowed domains."
    ),
    "invalid_idempotency_key": _e(
        _IR, 400, "Idempotency-Key must be 1-255 printable ASCII characters without spaces."
    ),
    "invalid_parameter": _e(_IR, 400, "A request parameter is missing or has the wrong type."),
    "weak_password": _e(_IR, 400, "Choose a stronger password."),
    "invalid_token": _e(_IR, 400, "This link is invalid or has expired."),
    "request_too_large": _e(_IR, 413, "The request body is too large."),
    "missing_api_key": _e(_AU, 401, "No API key was provided."),
    "invalid_credentials": _e(_AU, 401, "The email or password is incorrect."),
    "invalid_second_factor": _e(_AU, 401, "The verification code is incorrect or expired."),
    "session_invalid": _e(_AU, 401, "Your session has ended. Log in again."),
    "invalid_api_key": _e(_AU, 401, "The API key is not valid."),
    "api_key_revoked": _e(_AU, 401, "The API key has been revoked."),
    "invalid_signature": _e(_AU, 401, "The request signature is invalid."),
    # Internal-only (service-to-service); edge-gateway never forwards these to merchants.
    "invalid_internal_token": _e(_AU, 401, "The internal token is missing or invalid."),
    "insufficient_scope": _e(_PE, 403, "The caller is not allowed to perform this action."),
    "step_up_required": _e(_PE, 403, "Confirm with two-factor authentication to continue."),
    "email_not_verified": _e(_PE, 403, "Verify your email address before logging in."),
    "csrf_failed": _e(
        _PE, 403, "The request could not be verified. Reload the page and try again."
    ),
    "secret_key_not_allowed_in_browser": _e(
        _PE, 403, "Secret keys can't be used from a browser. Call the API from your server."
    ),
    "publishable_key_not_allowed": _e(_PE, 403, "A publishable key cannot call this endpoint."),
    "merchant_not_live": _e(_PE, 403, "The merchant is not enabled for live mode."),
    "merchant_suspended": _e(_PE, 403, "The merchant account is suspended."),
    "ip_not_allowed": _e(_PE, 403, "Requests from this IP address are not allowed."),
    "test_mode_only": _e(_PE, 403, "This endpoint is only available in test mode."),
    "resource_missing": _e(_NF, 404, "The requested resource does not exist."),
    "reference_in_use": _e(_CO, 409, "An order with this reference already exists."),
    "amount_slots_exhausted": _e(
        _CO, 409, "No unique amount is available right now. Try again shortly."
    ),
    "already_member": _e(_CO, 409, "This person is already on the team."),
    "last_owner": _e(_CO, 409, "A team must keep at least one owner."),
    "idempotency_request_in_progress": _e(
        _CO, 409, "A request with this idempotency key is still being processed. Retry shortly."
    ),
    "order_not_cancellable": _e(_CO, 409, "The order can no longer be cancelled."),
    "payee_exists": _e(_CO, 409, "This UPI ID is already added."),
    "payee_not_verified": _e(_CO, 409, "Verify this UPI ID before activating it."),
    "payee_cooling_period": _e(
        _CO, 409, "A new UPI ID can receive live payments 24 hours after it was added."
    ),
    "no_active_payee": _e(_CO, 409, "Add and activate a payee UPI ID before creating orders."),
    "case_not_open": _e(
        _CO, 409, "This case is already resolved or waiting for a second approver."
    ),
    "maker_checker_same_user": _e(_CO, 409, "A second team member must approve this decision."),
    "adapter_not_connected": _e(
        _CO, 409, "Connect a confirmation source (PhonePe or your bank) first."
    ),
    "idempotency_key_reused": _e(
        _ID, 422, "This idempotency key was used with a different request."
    ),
    "idempotency_key_missing": _e(_ID, 422, "This request requires an Idempotency-Key header."),
    "rate_limited": _e(_RL, 429, "Too many requests. Slow down and retry later."),
    "internal_error": _e(_API, 500, "Something went wrong on our side. Retry, or contact support."),
    "service_unavailable": _e(_API, 503, "The service is temporarily unavailable. Retry shortly."),
    "upstream_timeout": _e(_API, 504, "An upstream dependency timed out. Retry shortly."),
}


class ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: ErrorType
    code: str
    message: str
    param: str | None = None
    request_id: str
    doc_url: str


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    error: ErrorBody


class ApiError(Exception):
    """Raise from handlers; the HTTP layer turns it into the envelope with the request id."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        param: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        entry = CATALOGUE.get(code)
        if entry is None:
            raise ValueError(f"error code {code!r} is not in the error catalogue (docs/04 §5)")
        self.code = code
        self.error_type = entry.type
        self.http_status = entry.http_status
        self.message = redact(message) if message else entry.message
        self.param = param
        self.headers = dict(headers or {})  # e.g. Retry-After on rate_limited
        super().__init__(f"{code}: {self.message}")

    def to_envelope(self, request_id: str) -> ErrorEnvelope:
        return ErrorEnvelope(
            error=ErrorBody(
                type=self.error_type,
                code=self.code,
                message=self.message,
                param=self.param,
                request_id=request_id,
                doc_url=DOC_URL_BASE + self.code,
            )
        )

    def to_body(self, request_id: str) -> dict[str, Any]:
        return self.to_envelope(request_id).model_dump(mode="json", exclude_none=True)


def internal_error(cause: BaseException | None = None) -> ApiError:
    """Generic 500. Takes the cause so callers can log it; it never reaches the response."""
    return ApiError("internal_error")
