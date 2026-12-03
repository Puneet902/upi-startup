"""Profile, settings and payees (merchant spec §2). Called by the dashboard BFF (M4) with an
internal JWT for a dashboard user; the role and step-up rules follow the approved matrix
(identity spec §3): reading is open to every role, settings need owner/admin, payee changes need
owner/admin with 2FA in the last 10 minutes, and activating a payee (where money goes) needs the
owner with 2FA."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import rules
from app.repo import ops
from app.repo.tables import merchants, payees, settings
from app.services import ID_PREFIXES, Services
from directupi_common.auth import InternalClaims
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.outbox import add_event
from directupi_common.web import require_recent_2fa, require_role

router = APIRouter()
Reader = Annotated[
    InternalClaims, Depends(require_role("owner", "admin", "developer", "finance", "viewer"))
]
Manager = Annotated[InternalClaims, Depends(require_role("owner", "admin"))]
PayeeManager = Annotated[InternalClaims, Depends(require_recent_2fa("owner", "admin"))]
Owner = Annotated[InternalClaims, Depends(require_recent_2fa("owner"))]


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def _ctx(claims: InternalClaims) -> TenantContext:
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    return TenantContext(claims.merchant_id, claims.livemode)


def _merchant_view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "id": row.id,
        "object": "merchant",
        "display_name": row.display_name,
        "legal_name": row.legal_name,
        "mcc": row.mcc,
        "gstin": row.gstin,
        "support_email": row.support_email,
        "support_phone": row.support_phone,
        "status": row.status,
        "created_at": to_wire(row.created_at),
    }


def _payee_view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "id": row.id,
        "object": "payee",
        "livemode": row.livemode,
        "vpa_masked": row.vpa_masked,
        "name": row.name,
        "status": row.status,
        "verified_at": to_wire(row.verified_at) if row.verified_at else None,
        "active_from": to_wire(row.active_from),
        "activated_at": to_wire(row.activated_at) if row.activated_at else None,
        "created_at": to_wire(row.created_at),
    }


async def _merchant(db: AsyncSession, merchant_id: str) -> Any:  # noqa: ANN401 - Row
    row = (await db.execute(select(merchants).where(merchants.c.id == merchant_id))).first()
    if row is None:
        raise ApiError("resource_missing")
    return row


@router.get("/merchant")
async def get_merchant(svc: Svc, claims: Reader) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        return _merchant_view(await _merchant(db, ctx.merchant_id))


@router.patch("/merchant")
async def update_merchant(body: rules.UpdateMerchant, svc: Svc, claims: Manager) -> dict[str, Any]:
    ctx = _ctx(claims)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("display_name", "") is None:
        raise ApiError("invalid_parameter", param="display_name")
    async with tenant_session(svc.sessions, ctx) as db:
        await _merchant(db, ctx.merchant_id)
        if changes:
            await db.execute(
                update(merchants)
                .where(merchants.c.id == ctx.merchant_id)
                .values(**changes, version=merchants.c.version + 1, updated_at=svc.clock.now())
            )
            await ops.publish_merchant(
                db, svc, ctx.merchant_id, "merchant.updated", back_to=ctx.livemode
            )
        return _merchant_view(await _merchant(db, ctx.merchant_id))


async def _settings(db: AsyncSession, ctx: TenantContext) -> Any:  # noqa: ANN401 - Row
    row = (
        await db.execute(
            select(settings).where(
                settings.c.merchant_id == ctx.merchant_id, settings.c.livemode == ctx.livemode
            )
        )
    ).first()
    if row is None:
        raise ApiError("resource_missing")
    return row


def _settings_view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {"object": "settings", "livemode": row.livemode, **ops.settings_snapshot(row)}


@router.get("/settings")
async def get_settings(svc: Svc, claims: Reader) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        return _settings_view(await _settings(db, ctx))


@router.patch("/settings")
async def update_settings(body: rules.UpdateSettings, svc: Svc, claims: Manager) -> dict[str, Any]:
    ctx = _ctx(claims)
    changes = body.model_dump(exclude_unset=True)
    if any(v is None for v in changes.values()):
        raise ApiError("invalid_parameter")
    async with tenant_session(svc.sessions, ctx) as db:
        await _settings(db, ctx)
        if changes:
            await db.execute(
                update(settings)
                .where(
                    settings.c.merchant_id == ctx.merchant_id, settings.c.livemode == ctx.livemode
                )
                .values(**changes, version=settings.c.version + 1, updated_at=svc.clock.now())
            )
            await ops.publish_settings(db, svc, ctx.merchant_id, ctx.livemode)
        return _settings_view(await _settings(db, ctx))


@router.get("/payees")
async def list_payees(svc: Svc, claims: Reader) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (
            await db.execute(
                select(payees)
                .where(
                    payees.c.merchant_id == ctx.merchant_id,
                    payees.c.livemode == ctx.livemode,
                    payees.c.status != rules.PayeeStatus.REMOVED,
                )
                .order_by(payees.c.created_at.desc())
            )
        ).all()
    return {"object": "list", "data": [_payee_view(r) for r in rows], "has_more": False}


@router.post("/payees", status_code=201)
async def add_payee(body: rules.AddPayee, svc: Svc, claims: PayeeManager) -> dict[str, Any]:
    ctx = _ctx(claims)
    try:
        async with tenant_session(svc.sessions, ctx) as db:
            payee_id = await ops.insert_payee(
                db,
                svc,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                vpa=body.vpa,
                name=body.name,
                created_by=claims.sub,
            )
            row = (await db.execute(select(payees).where(payees.c.id == payee_id))).one()
    except IntegrityError:
        raise ApiError("payee_exists", param="vpa") from None
    return _payee_view(row)


async def _payee(db: AsyncSession, ctx: TenantContext, payee_id: str) -> Any:  # noqa: ANN401
    if not is_valid_id(payee_id, "pye", extra_prefixes=ID_PREFIXES):
        raise ApiError("resource_missing")
    row = (
        await db.execute(
            select(payees)
            .where(
                payees.c.id == payee_id,
                payees.c.merchant_id == ctx.merchant_id,
                payees.c.livemode == ctx.livemode,
                payees.c.status != rules.PayeeStatus.REMOVED,
            )
            .with_for_update()
        )
    ).first()
    if row is None:
        raise ApiError("resource_missing")
    return row


@router.post("/payees/{payee_id}/verify")
async def verify_payee(payee_id: str, svc: Svc, claims: PayeeManager) -> dict[str, Any]:
    """Test mode: already verified on add. Live mode: a ₹1 payment observed through a connected
    adapter (M6); until adapters exist there is nothing to observe, so this fails closed."""
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _payee(db, ctx, payee_id)
        if row.status == rules.PayeeStatus.PENDING:
            raise ApiError("adapter_not_connected")
        return _payee_view(row)


@router.post("/payees/{payee_id}/activate")
async def activate_payee(payee_id: str, svc: Svc, claims: Owner) -> dict[str, Any]:
    ctx = _ctx(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _payee(db, ctx, payee_id)
        if row.status != rules.PayeeStatus.ACTIVE:
            try:
                rules.check_activation(row.status, row.active_from, svc.clock.now())
            except rules.ActivationError as exc:
                raise ApiError(exc.code) from None
            await ops.activate_payee(db, svc, row)
        return _payee_view(await _payee(db, ctx, payee_id))


@router.delete("/payees/{payee_id}")
async def remove_payee(payee_id: str, svc: Svc, claims: PayeeManager) -> dict[str, Any]:
    ctx = _ctx(claims)
    now = svc.clock.now()
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _payee(db, ctx, payee_id)
        await db.execute(
            update(payees)
            .where(payees.c.id == row.id)
            .values(status=rules.PayeeStatus.REMOVED, removed_at=now, updated_at=now)
        )
        await add_event(
            db,
            svc.event(
                "payee.removed",
                {
                    "payee_id": row.id,
                    "vpa_hash": row.vpa_hash,
                    "was_active": row.status == rules.PayeeStatus.ACTIVE,
                },
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
            ),
        )
    return {"id": row.id, "object": "payee", "deleted": True}
