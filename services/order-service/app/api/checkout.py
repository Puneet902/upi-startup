"""Public checkout (order spec §2, §7). No authentication: the 32-byte random token is the only
credential, it maps to exactly one order, and every unknown or malformed token is a plain 404.
The payer sees display data only; claims and simulations never change an order's status."""

import hashlib
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, insert, select

from app.api.deps import Svc
from app.api.views import checkout_view
from app.repo import ops
from app.repo.tables import checkout_routes, utr_claims
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.errors import ApiError
from directupi_common.outbox import add_event
from directupi_common.web import public

router = APIRouter(dependencies=[Depends(public())])
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,64}")
UTR_RE = re.compile(r"[0-9]{12}")
MAX_CLAIMS_PER_ORDER = 5
Scenario = Literal[
    "paid",
    "paid_wrong_amount",
    "paid_late",
    "paid_twice",
    "callback_lost",
    "callback_forged",
    "adapter_down",
    "payee_mismatch",
]


class Simulate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Scenario


class UtrClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utr: Annotated[str, StringConstraints(max_length=64)]


async def _resolve(svc: Svc, token: str) -> tuple[TenantContext, str]:
    if not TOKEN_RE.fullmatch(token):
        raise ApiError("resource_missing")
    digest = hashlib.sha256(token.encode()).digest()
    async with worker_session(svc.sessions) as db:
        route = (
            await db.execute(select(checkout_routes).where(checkout_routes.c.token_hash == digest))
        ).first()
    if route is None:
        raise ApiError("resource_missing")
    return TenantContext(route.merchant_id, route.livemode), route.order_id


@router.get("/checkout/{token}")
async def get_checkout(token: str, svc: Svc) -> dict[str, Any]:
    ctx, order_id = await _resolve(svc, token)
    async with tenant_session(svc.sessions, ctx) as db:
        order = await ops.locked_order(db, ctx, order_id=order_id, lock=False)
    if order is None:
        raise ApiError("resource_missing")
    return checkout_view(svc, order)


@router.post("/checkout/{token}/simulate", status_code=202)
async def simulate(token: str, body: Simulate, svc: Svc) -> dict[str, str]:
    """Test mode only. verification-service decides what the scenario does."""
    ctx, order_id = await _resolve(svc, token)
    if ctx.livemode:
        raise ApiError("test_mode_only")
    async with tenant_session(svc.sessions, ctx) as db:
        order = await ops.locked_order(db, ctx, order_id=order_id)
        if order is None:
            raise ApiError("resource_missing")
        if order.status != "paid":
            await add_event(
                db,
                svc.event(
                    "order.simulation_requested",
                    {"order_id": order.id, "scenario": body.scenario},
                    merchant_id=ctx.merchant_id,
                    livemode=ctx.livemode,
                ),
            )
    return {"status": "accepted"}


@router.post("/checkout/{token}/utr-claims", status_code=202)
async def claim_utr(token: str, body: UtrClaim, svc: Svc) -> JSONResponse:
    """A payer-typed UTR is a hint for bounded lookups, never evidence: it is stored and published
    and changes nothing about the order."""
    utr = re.sub(r"\s+", "", body.utr)
    if not UTR_RE.fullmatch(utr):
        raise ApiError("invalid_parameter", param="utr")
    ctx, order_id = await _resolve(svc, token)
    async with tenant_session(svc.sessions, ctx) as db:
        order = await ops.locked_order(db, ctx, order_id=order_id)  # row lock: counts can't race
        if order is None:
            raise ApiError("resource_missing")
        count = (
            await db.execute(
                select(func.count())
                .select_from(utr_claims)
                .where(utr_claims.c.order_id == order.id)
            )
        ).scalar_one()
        if count >= MAX_CLAIMS_PER_ORDER:
            raise ApiError("rate_limited", headers={"Retry-After": "3600"})
        claim_id = svc.ids.new("clm")
        await db.execute(
            insert(utr_claims).values(
                id=claim_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                order_id=order.id,
                utr=utr,
                created_at=svc.clock.now(),
            )
        )
        await add_event(
            db,
            svc.event(
                "order.utr_claimed",
                {"order_id": order.id, "claim_id": claim_id, "utr": utr},
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
            ),
        )
    return JSONResponse({"status": "received"}, status_code=202)
