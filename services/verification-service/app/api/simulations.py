"""Test-mode simulator trigger (public as POST /v1/test/simulations, M2.6)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.domain.rules import Scenario
from app.repo import ops
from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.web import require_scopes

router = APIRouter()
Writer = Annotated[InternalClaims, Depends(require_scopes("simulations:write"))]


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: Annotated[str, Field(max_length=64)]
    scenario: Scenario


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


@router.post("/simulations", status_code=202)
async def create_simulation(body: SimulationRequest, svc: Svc, claims: Writer) -> dict[str, str]:
    if claims.livemode:
        raise ApiError("test_mode_only")
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    ctx = TenantContext(claims.merchant_id, claims.livemode)
    if not is_valid_id(body.order_id, "ord"):
        raise ApiError("resource_missing")
    async with tenant_session(svc.sessions, ctx) as db:
        simulation_id = await ops.start_simulation(db, svc, ctx, body.order_id, body.scenario)
    if simulation_id is None:
        raise ApiError("resource_missing")
    return {
        "id": simulation_id,
        "object": "simulation",
        "order_id": body.order_id,
        "scenario": body.scenario.value,
        "status": "accepted",
    }
