"""Needs Attention queue and matches (matching spec §2). Dashboard users see cases by role; API keys
with `attention:read` see open cases. Resolving needs the owner, an admin or finance with 2FA in
the last 10 minutes (identity spec §3, RESOLVE_ATTENTION); amounts at or above the maker-checker
threshold need a second approver."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import ResolveBody
from app.domain.rules import Reason
from app.repo import projections, resolve
from app.repo.tables import attention_cases, credits_view, matches
from app.services import ID_PREFIXES, Services
from directupi_common.auth import InternalClaims
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.web import require_recent_2fa, require_role, require_scopes

router = APIRouter()
Reader = Annotated[
    InternalClaims, Depends(require_role("owner", "admin", "developer", "finance", "viewer"))
]
QueueReader = Annotated[
    InternalClaims, Depends(require_role("owner", "admin", "developer", "finance"))
]
KeyReader = Annotated[InternalClaims, Depends(require_scopes("attention:read"))]
Resolver = Annotated[InternalClaims, Depends(require_recent_2fa("owner", "admin", "finance"))]
CaseStatus = Literal["open", "pending_checker", "resolved", "all"]
ReasonFilter = Literal[
    "unmatched_credit",
    "ambiguous",
    "amount_mismatch",
    "late_payment",
    "duplicate_credit",
    "needs_approval",
    "security_review",
    "cancelled_but_paid",
    "conflict",
]
Limit = Annotated[int, Query(ge=1, le=100)]


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def _ctx(claims: InternalClaims) -> TenantContext:
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    return TenantContext(claims.merchant_id, claims.livemode)


def _case_view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "id": row.id,
        "object": "attention_case",
        "livemode": row.livemode,
        "reason": row.reason,
        "status": row.status,
        "order_id": row.order_id,
        "credit_id": row.credit_id,
        "amount_paise": row.amount_paise,
        "utr": row.utr,
        "trust_tier": row.trust_tier,
        "payer_vpa_masked": row.payer_vpa_masked,
        "maker_user_id": row.maker_user_id,
        "checker_user_id": row.checker_user_id,
        "resolution": row.resolution,
        "created_at": to_wire(row.created_at),
        "resolved_at": to_wire(row.resolved_at) if row.resolved_at else None,
    }


_CASE_COLUMNS = (
    *attention_cases.c,
    credits_view.c.utr,
    credits_view.c.trust_tier,
    credits_view.c.payer_vpa_masked,
)


def _case_select() -> Any:  # noqa: ANN401 - Select
    return select(*_CASE_COLUMNS).select_from(
        attention_cases.outerjoin(
            credits_view, credits_view.c.credit_id == attention_cases.c.credit_id
        )
    )


async def _list_cases(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    status: str,
    reason: str | None,
    limit: int,
    starting_after: str | None,
) -> dict[str, Any]:
    stmt = _case_select().where(
        attention_cases.c.merchant_id == ctx.merchant_id,
        attention_cases.c.livemode == ctx.livemode,
    )
    if status != "all":
        stmt = stmt.where(attention_cases.c.status == status)
    if reason is not None:
        stmt = stmt.where(attention_cases.c.reason == Reason(reason).value)
    if starting_after is not None:
        if not is_valid_id(starting_after, "cas", extra_prefixes=ID_PREFIXES):
            raise ApiError("invalid_parameter", param="starting_after")
        stmt = stmt.where(attention_cases.c.id < starting_after)
    rows = (await db.execute(stmt.order_by(attention_cases.c.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    return {
        "object": "list",
        "data": [_case_view(r) for r in page],
        "has_more": len(rows) > limit,
        "next_cursor": page[-1].id if len(rows) > limit else None,
    }


@router.get("/attention")
async def list_attention(
    svc: Svc,
    claims: QueueReader,
    status: CaseStatus = "open",
    reason: ReasonFilter | None = None,
    limit: Limit = 20,
    starting_after: str | None = None,
) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        return await _list_cases(
            db, ctx, status=status, reason=reason, limit=limit, starting_after=starting_after
        )


@router.get("/attention-cases")
async def list_attention_cases(
    svc: Svc,
    claims: KeyReader,
    reason: ReasonFilter | None = None,
    limit: Limit = 20,
    starting_after: str | None = None,
) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        return await _list_cases(
            db, ctx, status="open", reason=reason, limit=limit, starting_after=starting_after
        )


@router.get("/matches/{match_id}")
async def get_match(match_id: str, svc: Svc, claims: Reader) -> dict[str, Any]:
    ctx = _ctx(claims)
    if not is_valid_id(match_id, "mat"):
        raise ApiError("resource_missing")
    async with tenant_session(svc.sessions, ctx) as db:
        row = (
            await db.execute(
                select(matches, credits_view.c.amount_paise, credits_view.c.payer_vpa_masked)
                .select_from(
                    matches.outerjoin(credits_view, credits_view.c.credit_id == matches.c.credit_id)
                )
                .where(
                    matches.c.id == match_id,
                    matches.c.merchant_id == ctx.merchant_id,
                    matches.c.livemode == ctx.livemode,
                )
            )
        ).first()
    if row is None:
        raise ApiError("resource_missing")
    return {
        "id": row.id,
        "object": "match",
        "livemode": row.livemode,
        "order_id": row.order_id,
        "credit_id": row.credit_id,
        "utr": row.utr,
        "amount_paise": row.amount_paise,
        "method": row.method,
        "trust_tier": row.trust_tier,
        "payer_vpa_masked": row.payer_vpa_masked,
        "decided_by": row.decided_by,
        "decided_at": to_wire(row.decided_at),
        "reversed_at": to_wire(row.reversed_at) if row.reversed_at else None,
    }


@router.post("/attention/{case_id}/resolve")
async def resolve_attention(
    case_id: str, body: ResolveBody, svc: Svc, claims: Resolver
) -> dict[str, Any]:
    ctx = _ctx(claims)
    if not is_valid_id(case_id, "cas", extra_prefixes=ID_PREFIXES):
        raise ApiError("resource_missing")
    async with tenant_session(svc.sessions, ctx) as db:
        await projections.lock_tenant(db)
        await resolve.resolve_case(db, svc, ctx, user_id=claims.sub, case_id=case_id, body=body)
        row = (await db.execute(_case_select().where(attention_cases.c.id == case_id))).one()
        return _case_view(row)
