"""Dependencies shared by the routers."""

from typing import Annotated

from fastapi import Depends, Request

from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.db import TenantContext
from directupi_common.errors import ApiError


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def tenant(claims: InternalClaims) -> TenantContext:
    if claims.merchant_id is None:
        raise ApiError("insufficient_scope")
    return TenantContext(claims.merchant_id, claims.livemode)
