"""Public inbound callbacks. No auth token: the HMAC signature is the authentication, checked in
constant time before any state is touched. Strict limits first: JSON only, 64 KB."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.adapters.base import CallbackRejected
from app.pipeline import UnknownConnectionError, ingest_callback
from app.services import Services
from directupi_common.errors import ApiError
from directupi_common.web import public

log = logging.getLogger(__name__)
router = APIRouter()
MAX_BODY_BYTES = 64 * 1024


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


async def _read_limited(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ApiError("request_too_large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ApiError("request_too_large")
    return bytes(body)


@router.post("/callbacks/{adapter}/{connection_id}", dependencies=[Depends(public())])
async def inbound_callback(
    adapter: str, connection_id: str, request: Request, svc: Svc
) -> dict[str, str]:
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type != "application/json":
        raise ApiError("invalid_parameter", param="content-type")
    raw = await _read_limited(request)
    try:
        await ingest_callback(svc, adapter, connection_id, request.headers, raw)
    except UnknownConnectionError:
        raise ApiError("resource_missing") from None
    except CallbackRejected as exc:
        # Same answer for every authentication failure: no oracle for what was wrong.
        if exc.reason == "malformed":
            raise ApiError("invalid_parameter") from None
        raise ApiError("invalid_signature") from None
    # Duplicates and first deliveries look the same to the caller.
    return {"status": "ok"}
