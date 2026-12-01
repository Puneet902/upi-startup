"""API keys (M1.4, identity spec §2/§3). The secret is shown once; only an HMAC is stored.

Live keys are refused (`merchant_not_live`) until the go-live checklist exists (KYC, payee, adapter:
M5/M6); the dashboard only shows live keys once every step is green (docs/14 §2), so failing closed
here is correct.
"""

import ipaddress
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.common import Principal, Svc, require_session
from app.domain import apikeys
from app.domain.roles import Action
from app.repo.scope import scoped
from app.repo.tables import api_keys
from app.services import Services
from directupi_common.clock import to_wire
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.outbox import add_event

router = APIRouter(prefix="/api-keys")
Viewer = Annotated[Principal, Depends(require_session(Action.MANAGE_API_KEYS, step_up=False))]
Manager = Annotated[Principal, Depends(require_session(Action.MANAGE_API_KEYS))]
MAX_ALLOWLIST = 20


def _allowlist(values: list[str]) -> list[str]:
    out = []
    for v in values:
        try:
            out.append(str(ipaddress.ip_network(v, strict=False)))
        except ValueError:
            raise ApiError("invalid_parameter", param="ip_allowlist") from None
    return sorted(set(out))


class CreateKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["sk", "pk"]
    name: Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]
    scopes: list[str] | None = Field(default=None, max_length=20)
    ip_allowlist: list[str] = Field(default_factory=list, max_length=MAX_ALLOWLIST)


def _view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "id": row.id,
        "object": "api_key",
        "livemode": row.livemode,
        "kind": row.kind,
        "name": row.name,
        "prefix": f"du_{'live' if row.livemode else 'test'}_{row.kind}_{row.id}_",
        "scopes": list(row.scopes),
        "ip_allowlist": list(row.ip_allowlist),
        "status": row.status,
        "expires_at": to_wire(row.expires_at) if row.expires_at else None,
        "created_at": to_wire(row.created_at),
        "last_used_at": to_wire(row.last_used_at) if row.last_used_at else None,
    }


async def _insert(
    db: AsyncSession,
    svc: Services,
    principal: Principal,
    *,
    kind: apikeys.Kind,
    name: str,
    scopes: list[str],
    allowlist: list[str],
) -> tuple[str, str]:
    key_id, secret = svc.ids.new("key"), apikeys.new_secret()
    await db.execute(
        insert(api_keys).values(
            id=key_id,
            merchant_id=principal.merchant_id,
            livemode=principal.livemode,
            kind=kind,
            name=name,
            secret_hmac=apikeys.secret_hmac(svc.api_key_pepper, secret),
            scopes=scopes,
            ip_allowlist=allowlist,
            status="active",
            created_by=principal.user_id,
            created_at=svc.clock.now(),
        )
    )
    return key_id, apikeys.format_key(principal.livemode, kind, key_id, secret)


def _require_test_mode(principal: Principal) -> None:
    if principal.livemode:
        raise ApiError("merchant_not_live")


@router.post("", status_code=201)
async def create_key(body: CreateKey, svc: Svc, principal: Manager) -> dict[str, Any]:
    _require_test_mode(principal)
    try:
        scopes = apikeys.validate_scopes(body.kind, body.scopes)
    except ValueError:
        raise ApiError("invalid_parameter", param="scopes") from None
    allowlist = _allowlist(body.ip_allowlist)
    async with scoped(
        svc.sessions, merchant_id=principal.merchant_id, livemode=principal.livemode
    ) as db:
        key_id, raw = await _insert(
            db, svc, principal, kind=body.kind, name=body.name, scopes=scopes, allowlist=allowlist
        )
        row = (await db.execute(select(api_keys).where(api_keys.c.id == key_id))).one()
        await add_event(
            db,
            svc.event(
                "apikey.created",
                {"key_id": key_id, "kind": body.kind, "created_by": principal.user_id},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    return {**_view(row), "secret": raw}


@router.get("")
async def list_keys(svc: Svc, principal: Viewer) -> dict[str, Any]:
    async with scoped(
        svc.sessions, merchant_id=principal.merchant_id, livemode=principal.livemode
    ) as db:
        rows = (
            await db.execute(
                select(api_keys)
                .where(
                    api_keys.c.merchant_id == principal.merchant_id,
                    api_keys.c.livemode == principal.livemode,
                )
                .order_by(api_keys.c.created_at.desc())
            )
        ).all()
    return {"data": [_view(r) for r in rows]}


async def _own_active_key(db: AsyncSession, principal: Principal, key_id: str) -> Any:  # noqa: ANN401
    if not is_valid_id(key_id, "key"):
        raise ApiError("resource_missing")
    row = (
        await db.execute(
            select(api_keys)
            .where(
                api_keys.c.id == key_id,
                api_keys.c.merchant_id == principal.merchant_id,
                api_keys.c.livemode == principal.livemode,
            )
            .with_for_update()
        )
    ).first()
    if row is None or row.status != "active":
        raise ApiError("resource_missing")
    return row


class RollKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grace_hours: int = Field(default=0, ge=0, le=24)


@router.post("/{key_id}/roll", status_code=201)
async def roll_key(key_id: str, body: RollKey, svc: Svc, principal: Manager) -> dict[str, Any]:
    _require_test_mode(principal)
    now = svc.clock.now()
    async with scoped(
        svc.sessions, merchant_id=principal.merchant_id, livemode=principal.livemode
    ) as db:
        old = await _own_active_key(db, principal, key_id)
        new_id, raw = await _insert(
            db,
            svc,
            principal,
            kind=old.kind,
            name=old.name,
            scopes=list(old.scopes),
            allowlist=list(old.ip_allowlist),
        )
        grace_end = now + timedelta(hours=body.grace_hours)
        changes: dict[str, object] = (
            {"status": "revoked"} if body.grace_hours == 0 else {"expires_at": grace_end}
        )
        await db.execute(
            update(api_keys).where(api_keys.c.id == key_id).values(rolled_to=new_id, **changes)
        )
        await add_event(
            db,
            svc.event(
                "apikey.rolled",
                {"key_id": key_id, "new_key_id": new_id, "old_key_valid_until": to_wire(grace_end)},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
        if body.grace_hours == 0:
            await add_event(
                db,
                svc.event(
                    "apikey.revoked",
                    {"key_id": key_id, "reason": "rolled"},
                    merchant_id=principal.merchant_id,
                    livemode=principal.livemode,
                ),
            )
        row = (await db.execute(select(api_keys).where(api_keys.c.id == new_id))).one()
    return {**_view(row), "secret": raw}


@router.delete("/{key_id}")
async def revoke_key(key_id: str, svc: Svc, principal: Manager) -> dict[str, str]:
    async with scoped(
        svc.sessions, merchant_id=principal.merchant_id, livemode=principal.livemode
    ) as db:
        await _own_active_key(db, principal, key_id)
        await db.execute(update(api_keys).where(api_keys.c.id == key_id).values(status="revoked"))
        await add_event(
            db,
            svc.event(
                "apikey.revoked",
                {"key_id": key_id, "reason": "revoked"},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    return {"id": key_id, "status": "revoked"}
