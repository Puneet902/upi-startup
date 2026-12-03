"""Orders API (order spec §2). Called through edge-gateway with an internal JWT minted for an API
key; the key's mode and merchant become the tenant context, so other merchants' and the other
mode's orders are simply invisible (404)."""

import hashlib
import secrets
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Svc, tenant
from app.api.views import order_view
from app.domain import orders as rules
from app.domain.states import Status
from app.repo import ops
from app.repo.tables import (
    active_payees,
    checkout_routes,
    merchant_profiles,
    merchant_settings,
    orders,
)
from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.idempotency import Replay, request_fingerprint, validate_idempotency_key
from directupi_common.ids import is_valid_id
from directupi_common.scheduler import schedule
from directupi_common.web import require_scopes

router = APIRouter()
Writer = Annotated[InternalClaims, Depends(require_scopes("orders:write"))]
Reader = Annotated[InternalClaims, Depends(require_scopes("orders:read"))]
AnyKey = Annotated[InternalClaims, Depends(require_scopes())]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _rule(exc: rules.OrderRuleError) -> ApiError:
    return ApiError(exc.code, str(exc), param=exc.param)


async def _create(
    db: AsyncSession, svc: Services, ctx: TenantContext, actor: str, body: rules.CreateOrder
) -> dict[str, Any]:
    profile = (
        await db.execute(
            select(merchant_profiles).where(
                merchant_profiles.c.merchant_id == ctx.merchant_id,
                merchant_profiles.c.livemode == ctx.livemode,
            )
        )
    ).first()
    cfg = (
        await db.execute(
            select(merchant_settings).where(
                merchant_settings.c.merchant_id == ctx.merchant_id,
                merchant_settings.c.livemode == ctx.livemode,
            )
        )
    ).first()
    if profile is None or cfg is None:
        # merchant.created / settings have not reached us yet: transient, never default to open.
        raise ApiError("service_unavailable", headers={"Retry-After": "5"})
    blocked = rules.merchant_block(profile.status, ctx.livemode)
    if blocked is not None:
        raise ApiError(blocked)
    payee = (
        await db.execute(
            select(active_payees).where(
                active_payees.c.merchant_id == ctx.merchant_id,
                active_payees.c.livemode == ctx.livemode,
            )
        )
    ).first()
    if payee is None:
        raise ApiError("no_active_payee")
    try:
        rules.check_amount(body.amount_paise, cfg.max_order_paise)
        if body.return_url is not None:
            rules.check_return_url(body.return_url, list(cfg.allowed_domains))
    except rules.OrderRuleError as exc:
        raise _rule(exc) from None
    taken = (
        await db.execute(
            select(orders.c.id).where(
                orders.c.merchant_id == ctx.merchant_id,
                orders.c.livemode == ctx.livemode,
                orders.c.reference == body.reference,
                orders.c.status != Status.CANCELLED.value,
            )
        )
    ).first()
    if taken is not None:
        raise ApiError("reference_in_use", param="reference")

    order_id = svc.ids.new("ord")
    offset = 0
    if cfg.matching_mode == "unique_amount":
        slot = await ops.allocate_slot(
            db, svc, ctx, order_id=order_id, base_paise=body.amount_paise
        )
        if slot is None:
            raise ApiError("amount_slots_exhausted")
        offset = slot
    seconds = (
        body.expires_in_seconds
        if "expires_in_seconds" in body.model_fields_set
        else cfg.order_expiry_seconds
    )
    now = svc.clock.now()
    expires_at = now + timedelta(seconds=seconds)
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).digest()
    vpa = svc.decrypt_active_vpa(payee.payee_id, payee.vpa_encrypted)
    created = (
        await db.execute(
            insert(orders)
            .values(
                id=order_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                tr=rules.new_tr(),
                reference=body.reference,
                amount_paise=body.amount_paise,
                payable_amount_paise=body.amount_paise + offset,
                currency=body.currency,
                payee_id=payee.payee_id,
                payee_vpa_encrypted=svc.encrypt_order_vpa(order_id, vpa),
                payee_vpa_hash=payee.vpa_hash,
                payee_vpa_masked=payee.vpa_masked,
                payee_name=payee.name,
                merchant_display_name=profile.display_name,
                mcc=profile.mcc,
                status=Status.CREATED.value,
                description=body.description,
                metadata=body.metadata,
                customer=body.customer.model_dump(exclude_none=True) if body.customer else None,
                return_url=body.return_url,
                checkout_token_hash=token_hash,
                expires_at=expires_at,
                created_at=now,
                updated_at=now,
            )
            .returning(orders)
        )
    ).one()
    await db.execute(
        insert(checkout_routes).values(
            token_hash=token_hash,
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            order_id=order_id,
        )
    )
    await ops.record_created(db, svc, created, actor)
    # "order returned to merchant" opens the checkout: created -> awaiting_payment (docs/05 §3).
    row = await ops.transition(db, svc, created, Status.AWAITING, actor=actor)
    if row is None:  # unreachable: created -> awaiting_payment is always allowed
        raise RuntimeError("new order could not move to awaiting_payment")
    await schedule(db, "expire", ctx, order_id, expires_at)
    return order_view(svc, row, checkout_url=f"{svc.checkout_base_url}/c/{token}")


@router.post("/orders", status_code=201)
async def create_order(
    request: Request,
    body: rules.CreateOrder,
    svc: Svc,
    claims: Writer,
    idempotency_key: IdemKey = None,
) -> Response:
    ctx = tenant(claims)
    key = validate_idempotency_key(idempotency_key or "")
    fingerprint = request_fingerprint("POST", request.url.path, await request.body())
    try:
        async with tenant_session(svc.sessions, ctx) as db:
            decision = await svc.idempotency.begin(db, ctx, key, fingerprint)
            if isinstance(decision, Replay):
                return JSONResponse(decision.response, status_code=decision.status_code)
            result = await _create(db, svc, ctx, claims.sub, body)
            await svc.idempotency.complete(db, ctx, key, 201, result)
    except IntegrityError as exc:  # a concurrent create with the same reference committed first
        if "orders_ref_active" in str(exc.orig):
            raise ApiError("reference_in_use", param="reference") from None
        raise
    return JSONResponse(result, status_code=201)


async def _order(db: AsyncSession, ctx: TenantContext, order_id: str, *, lock: bool = False) -> Any:  # noqa: ANN401
    if not is_valid_id(order_id, "ord"):
        raise ApiError("resource_missing")
    row = await ops.locked_order(db, ctx, order_id=order_id, lock=lock)
    if row is None:
        raise ApiError("resource_missing")
    return row


@router.get("/orders/{order_id}")
async def get_order(order_id: str, svc: Svc, claims: Reader) -> dict[str, Any]:
    ctx = tenant(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        return order_view(svc, await _order(db, ctx, order_id))


@router.get("/orders/{order_id}/status")
async def get_order_status(order_id: str, svc: Svc, claims: AnyKey) -> dict[str, Any]:
    ctx = tenant(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _order(db, ctx, order_id)
    return {
        "id": row.id,
        "object": "order_status",
        "status": row.status,
        "livemode": row.livemode,
        "amount_paise": row.amount_paise,
        "payable_amount_paise": row.payable_amount_paise,
    }


@router.get("/orders")
async def list_orders(
    svc: Svc,
    claims: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    starting_after: Annotated[str | None, Query(max_length=64)] = None,
    status: Annotated[Status | None, Query()] = None,
    reference: Annotated[str | None, Query(max_length=64)] = None,
    created_gte: Annotated[AwareDatetime | None, Query(alias="created[gte]")] = None,
    created_lte: Annotated[AwareDatetime | None, Query(alias="created[lte]")] = None,
) -> dict[str, Any]:
    ctx = tenant(claims)
    if starting_after is not None and not is_valid_id(starting_after, "ord"):
        raise ApiError("invalid_parameter", param="starting_after")
    stmt = select(orders).where(
        orders.c.merchant_id == ctx.merchant_id, orders.c.livemode == ctx.livemode
    )
    if status is not None:
        stmt = stmt.where(orders.c.status == status.value)
    if reference is not None:
        stmt = stmt.where(orders.c.reference == reference)
    if created_gte is not None:
        stmt = stmt.where(orders.c.created_at >= created_gte)
    if created_lte is not None:
        stmt = stmt.where(orders.c.created_at <= created_lte)
    if starting_after is not None:
        stmt = stmt.where(orders.c.id < starting_after)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (await db.execute(stmt.order_by(orders.c.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    has_more = len(rows) > limit
    return {
        "object": "list",
        "data": [order_view(svc, r) for r in page],
        "has_more": has_more,
        "next_cursor": page[-1].id if has_more else None,
    }


@router.post("/orders/{order_id}/cancel")
async def cancel_order(
    order_id: str, request: Request, svc: Svc, claims: Writer, idempotency_key: IdemKey = None
) -> Response:
    ctx = tenant(claims)
    key = validate_idempotency_key(idempotency_key or "")
    fingerprint = request_fingerprint("POST", request.url.path, await request.body())
    async with tenant_session(svc.sessions, ctx) as db:
        decision = await svc.idempotency.begin(db, ctx, key, fingerprint)
        if isinstance(decision, Replay):
            return JSONResponse(decision.response, status_code=decision.status_code)
        order = await _order(db, ctx, order_id, lock=True)
        if order.status not in (Status.CREATED.value, Status.AWAITING.value):
            raise ApiError("order_not_cancellable")
        row = await ops.transition(db, svc, order, Status.CANCELLED, actor=claims.sub)
        if row is None:  # unreachable: both source states may be cancelled
            raise ApiError("order_not_cancellable")
        result = order_view(svc, row)
        await svc.idempotency.complete(db, ctx, key, 200, result)
    return JSONResponse(result, status_code=200)
