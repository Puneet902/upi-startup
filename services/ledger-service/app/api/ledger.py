"""Read-only API for the dashboard: a merchant's own chain, in the token's mode (ledger spec §4).
Owner and finance roles only. Signed CSV export is deferred to M4 (dashboard)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from app.domain.chain import ledger_chain
from app.repo.tables import ledger_entries as t
from app.repo.verify import verify_chain
from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.web import require_role

router = APIRouter()
Reader = Annotated[InternalClaims, Depends(require_role("owner", "finance"))]


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def _ctx(claims: InternalClaims) -> TenantContext:
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    return TenantContext(claims.merchant_id, claims.livemode)


def _view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "object": "ledger_entry",
        "seq": int(row.seq),
        "livemode": row.livemode,
        "entry_type": row.entry_type,
        "ref_id": row.ref_id,
        "source_event_id": row.source_event_id,
        "payload": row.payload,
        "payload_hash": bytes(row.payload_hash).hex(),
        "occurred_at": to_wire(row.occurred_at),
        "recorded_at": to_wire(row.recorded_at),
        "prev_hash": bytes(row.prev_hash).hex(),
        "entry_hash": bytes(row.entry_hash).hex(),
    }


@router.get("/verify")
async def verify(claims: Reader, svc: Svc) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        result = await verify_chain(db, ledger_chain(ctx.merchant_id, ctx.livemode))
    return {
        "object": "ledger_verification",
        "ok": result.ok,
        "entries": result.entries,
        "last_seq": result.last_seq,
        "last_anchor_at": to_wire(result.last_anchor_at) if result.last_anchor_at else None,
        "first_bad_seq": result.first_bad_seq,
        "anchor_mismatch": result.anchor_mismatch,
        "head_mismatch": result.head_mismatch,
    }


@router.get("/ledger-entries")
async def list_entries(
    claims: Reader,
    svc: Svc,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    starting_after: Annotated[int | None, Query(ge=0)] = None,
    entry_type: Annotated[str | None, Query(max_length=64)] = None,
    ref_id: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    ctx = _ctx(claims)
    query = (
        select(t)
        .where(t.c.merchant_id == ctx.merchant_id, t.c.livemode == ctx.livemode)
        .order_by(t.c.seq)
        .limit(limit + 1)
    )
    if starting_after is not None:
        query = query.where(t.c.seq > starting_after)
    if entry_type is not None:
        query = query.where(t.c.entry_type == entry_type)
    if ref_id is not None:
        query = query.where(t.c.ref_id == ref_id)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (await db.execute(query)).all()
    page = rows[:limit]
    return {
        "object": "list",
        "data": [_view(r) for r in page],
        "has_more": len(rows) > limit,
        "next_cursor": str(page[-1].seq) if len(rows) > limit else None,
    }
