"""EXAMPLE API showing the standard write path: idempotency key, tenant transaction (RLS), business
row and outbox event committed together."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.domain.notes import NewNote, normalise_text
from app.repo import notes as repo
from app.settings import DOMAIN, SERVICE_NAME
from directupi_common.auth import InternalClaims
from directupi_common.clock import SystemClock
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.events import new_event
from directupi_common.idempotency import IdempotencyStore, Proceed, request_fingerprint
from directupi_common.ids import RandomIdGenerator, is_valid_id
from directupi_common.outbox import add_event
from directupi_common.web import require_scopes

router = APIRouter(prefix="/v1/notes")
CLOCK = SystemClock()
NOTE_PREFIX = "nte"  # EXAMPLE: a prefix owned by this service
IDS = RandomIdGenerator(CLOCK, extra_prefixes=frozenset({NOTE_PREFIX}))
IDEMPOTENCY = IdempotencyStore(clock=CLOCK)
MAX_BODY = 16 * 1024


def _tenant(claims: InternalClaims) -> TenantContext:
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    return TenantContext(claims.merchant_id, claims.livemode)


@router.post("")
async def create_note(
    request: Request,
    claims: Annotated[InternalClaims, Depends(require_scopes("notes:write"))],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")] = "",
) -> JSONResponse:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise ApiError("invalid_parameter")
    try:
        body = NewNote.model_validate_json(raw)
        text = normalise_text(body.text)
    except ValidationError as exc:
        extra = any(e["type"] == "extra_forbidden" for e in exc.errors())
        raise ApiError("unknown_field" if extra else "invalid_parameter", param="text") from None
    except ValueError:
        raise ApiError("invalid_parameter", param="text") from None

    ctx = _tenant(claims)
    fingerprint = request_fingerprint("POST", "/v1/notes", raw)
    async with tenant_session(request.app.state.sessions, ctx) as session:
        outcome = await IDEMPOTENCY.begin(session, ctx, idempotency_key, fingerprint)
        if not isinstance(outcome, Proceed):
            return JSONResponse(outcome.response, status_code=outcome.status_code)
        now = CLOCK.now()
        note_id = IDS.new(NOTE_PREFIX)
        await repo.insert_note(session, ctx, note_id, text, now)
        await add_event(
            session,
            new_event(
                f"{DOMAIN}.note_created",
                {"note_id": note_id},
                producer=SERVICE_NAME,
                livemode=ctx.livemode,
                merchant_id=ctx.merchant_id,
                ids=IDS,
                clock=CLOCK,
                correlation_id=str(getattr(request.state, "request_id", "")) or None,
            ),
        )
        response: dict[str, Any] = {"id": note_id, "object": "note", "text": text}
        await IDEMPOTENCY.complete(session, ctx, idempotency_key, 201, response)
    return JSONResponse(response, status_code=201)


def _note_id(note_id: str) -> str:
    if not is_valid_id(note_id, NOTE_PREFIX, extra_prefixes=frozenset({NOTE_PREFIX})):
        raise ApiError("resource_missing")
    return note_id


@router.get("/{note_id}")
async def get_note(
    request: Request,
    note_id: str,
    claims: Annotated[InternalClaims, Depends(require_scopes("notes:read"))],
) -> dict[str, Any]:
    ctx = _tenant(claims)
    async with tenant_session(request.app.state.sessions, ctx) as session:
        note = await repo.get_note(session, ctx, _note_id(note_id))
        receipt = await repo.get_receipt(session, ctx, note_id)
    if note is None:
        raise ApiError("resource_missing")  # also what other tenants and the other mode see
    return {
        "id": note["id"],
        "object": "note",
        "text": note["text"],
        "event_processed": receipt is not None,
    }
