"""Notification preferences for the calling user, and the signed unsubscribe link.

Preferences belong to the person (JWT `sub`), not to a merchant or mode, so the table has no tenant
and these routes use a plain transaction. `security` is shown but can never be turned off."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Row, select
from sqlalchemy.dialects.postgresql import insert

from app.domain.render import SWITCHABLE
from app.domain.tokens import TokenError, read_token
from app.repo.tables import preferences
from app.services import Services
from directupi_common.auth import InternalClaims, Role
from directupi_common.db import worker_session
from directupi_common.errors import ApiError
from directupi_common.web import public, require_role

router = APIRouter()
ALL_ROLES: tuple[Role, ...] = ("owner", "admin", "developer", "finance", "viewer")
Caller = Annotated[InternalClaims, Depends(require_role(*ALL_ROLES))]


def _services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(_services)]


class PreferencePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attention: bool | None = None
    adapter: bool | None = None
    webhooks: bool | None = None
    security: bool | None = None  # accepted only as true (it cannot be disabled)


def _view(row: Row[Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"object": "notification_preferences", "security": True}
    for category in SWITCHABLE:
        out[category] = True if row is None else bool(getattr(row, category))
    return out


async def _load(svc: Services, user_id: str) -> Row[Any] | None:
    async with worker_session(svc.sessions) as db:
        return (
            await db.execute(select(preferences).where(preferences.c.user_id == user_id))
        ).first()


@router.get("/notification-preferences")
async def get_preferences(svc: Svc, claims: Caller) -> dict[str, Any]:
    return _view(await _load(svc, claims.sub))


@router.patch("/notification-preferences")
async def patch_preferences(body: PreferencePatch, svc: Svc, claims: Caller) -> dict[str, Any]:
    if body.security is False:
        raise ApiError("invalid_parameter", param="security")
    changes = {c: getattr(body, c) for c in SWITCHABLE if getattr(body, c) is not None}
    now = svc.clock.now()
    async with worker_session(svc.sessions) as db:
        stmt = insert(preferences).values(user_id=claims.sub, updated_at=now, **changes)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=["user_id"], set_={"updated_at": now, **changes}
            )
        )
    return _view(await _load(svc, claims.sub))


@router.get("/unsubscribe/{token}", dependencies=[Depends(public())])
async def unsubscribe(token: str, svc: Svc) -> dict[str, str]:
    """The link in every non-security email. Signed and expiring; flips one category off."""
    try:
        who = read_token(svc.unsubscribe_key, token, svc.clock.now())
    except TokenError:
        raise ApiError("invalid_token") from None
    now = svc.clock.now()
    async with worker_session(svc.sessions) as db:
        stmt = insert(preferences).values(
            user_id=who.user_id, updated_at=now, **{who.category: False}
        )
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=["user_id"], set_={"updated_at": now, who.category: False}
            )
        )
    return {"status": "unsubscribed", "category": who.category}
