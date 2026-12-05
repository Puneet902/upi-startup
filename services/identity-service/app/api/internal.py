"""Service-facing endpoints: key introspection and internal-JWT minting for edge-gateway, the JWKS,
and an echo route used by the M1 exit check.

Callers of /internal/* prove who they are with a shared service token (constant-time compared) and
must not come through an ingress. Linkerd authorization policies replace the token in M7 (docs/06
§3.1).
"""

import hmac
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select, update

from app.api.auth import email_aad
from app.api.common import Svc, services
from app.domain import apikeys
from app.domain.roles import ROLES
from app.repo.scope import scoped
from app.repo.tables import accounts, api_keys, memberships, users
from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.clock import to_wire
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.web import mark_policy, public, require_scopes

router = APIRouter()
SERVICE_TOKEN_HEADER = "x-service-token"  # noqa: S105  # nosec B105 - header name
LAST_USED_RESOLUTION = timedelta(minutes=1)
# Services that may be the audience of a token minted for an API-key caller.
AUDIENCES = frozenset(
    {
        "identity-service",
        "order-service",
        "merchant-service",
        "matching-service",
        "verification-service",
        "webhook-service",
    }
)


def _service_only(
    token_of: Callable[[Services], str], name: str
) -> Callable[[Request], Awaitable[None]]:
    """Cluster-internal caller holding one specific shared token. Each caller has its own token so
    a leaked one only opens its own routes (least privilege)."""

    async def dependency(request: Request) -> None:
        svc = services(request)
        if "x-forwarded-for" in request.headers or "forwarded" in request.headers:
            raise ApiError("resource_missing")
        supplied = request.headers.get(SERVICE_TOKEN_HEADER, "")
        if not hmac.compare_digest(supplied.encode(), token_of(svc).encode()):
            raise ApiError("resource_missing")  # don't confirm the route exists

    return mark_policy(dependency, name)


def edge_only() -> Callable[[Request], Awaitable[None]]:
    return _service_only(lambda svc: svc.edge_service_token, "service:edge-gateway")


def notify_only() -> Callable[[Request], Awaitable[None]]:
    return _service_only(lambda svc: svc.notify_service_token, "service:notification-service")


class IntrospectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(max_length=apikeys.MAX_KEY_LEN)]
    audience: str


def _inactive(reason: str) -> dict[str, Any]:
    return {"active": False, "reason": reason}


@router.post("/internal/introspect", dependencies=[Depends(edge_only())])
async def introspect(body: IntrospectRequest, svc: Svc) -> dict[str, Any]:
    """Unknown, malformed or wrong-secret keys all answer `invalid`; `revoked` is only said to a
    caller who proved they hold the real secret, so key ids can't be probed."""
    if body.audience not in AUDIENCES:
        raise ApiError("invalid_parameter", param="audience")
    parsed = apikeys.parse_key(body.key)
    if parsed is None:
        return _inactive("invalid")
    now = svc.clock.now()
    async with scoped(svc.sessions, key_id=parsed.key_id) as db:
        row = (await db.execute(select(api_keys).where(api_keys.c.id == parsed.key_id))).first()
        if (
            row is None
            or row.kind != parsed.kind
            or row.livemode != parsed.livemode
            or not apikeys.secret_matches(svc.api_key_pepper, parsed.secret, row.secret_hmac)
        ):
            return _inactive("invalid")
        expired = row.expires_at is not None and row.expires_at <= now
        if row.status != "active" or expired:
            return _inactive("revoked")
    async with scoped(svc.sessions, merchant_id=row.merchant_id, livemode=row.livemode) as db:
        if row.last_used_at is None or now - row.last_used_at >= LAST_USED_RESOLUTION:
            await db.execute(
                update(api_keys).where(api_keys.c.id == row.id).values(last_used_at=now)
            )
        account_status = (
            await db.execute(select(accounts.c.status).where(accounts.c.id == row.merchant_id))
        ).scalar_one_or_none()
    if account_status != "active":
        return _inactive("merchant_suspended")
    ring = svc.keys.ring
    if ring is None:  # keys load at startup; refuse rather than mint nothing
        raise ApiError("service_unavailable")
    token = ring.signer.mint(
        sub=row.id,
        merchant_id=row.merchant_id,
        livemode=row.livemode,
        actor_type="api_key",
        scopes=list(row.scopes),
        audience=body.audience,
    )
    return {
        "active": True,
        "key_id": row.id,
        "merchant_id": row.merchant_id,
        "livemode": row.livemode,
        "kind": row.kind,
        "scopes": list(row.scopes),
        "ip_allowlist": list(row.ip_allowlist),
        "token": token,
        "token_expires_at": to_wire(now + timedelta(minutes=5)),
        "valid_until": to_wire(row.expires_at) if row.expires_at else None,
    }


@router.get("/.well-known/jwks.json", dependencies=[Depends(public())])
async def jwks(svc: Svc) -> dict[str, Any]:
    ring = svc.keys.ring
    if ring is None:
        raise ApiError("service_unavailable")
    return ring.jwks()


@router.get("/internal/whoami")
async def whoami(claims: Annotated[InternalClaims, Depends(require_scopes())]) -> dict[str, Any]:
    """Echo of the verified caller: the M1 exit check calls it through edge-gateway."""
    return {
        "object": "whoami",
        "key_id": claims.sub,
        "merchant_id": claims.merchant_id,
        "livemode": claims.livemode,
        "actor_type": claims.actor_type,
        "scopes": claims.scopes,
    }


@router.get("/internal/recipients", dependencies=[Depends(notify_only())])
async def recipients(svc: Svc, merchant_id: str, roles: str) -> dict[str, Any]:
    """Who should be notified: active, email-verified members of one merchant holding one of
    `roles`. Emails are decrypted only here and never logged. notification-service only."""
    wanted = {r for r in roles.split(",") if r}
    if not is_valid_id(merchant_id, "mer"):
        raise ApiError("invalid_parameter", param="merchant_id")
    if not wanted or not wanted <= set(ROLES):
        raise ApiError("invalid_parameter", param="roles")
    async with scoped(svc.sessions, merchant_id=merchant_id) as db:
        rows = (
            await db.execute(
                select(memberships.c.user_id, memberships.c.role, users.c.email_encrypted)
                .join(users, users.c.id == memberships.c.user_id)
                .where(
                    memberships.c.merchant_id == merchant_id,
                    memberships.c.role.in_(sorted(wanted)),
                    users.c.status == "active",
                    users.c.email_verified_at.is_not(None),
                )
                .order_by(memberships.c.created_at, memberships.c.user_id)
            )
        ).all()
    return {
        "data": [
            {
                "user_id": r.user_id,
                "email": svc.encryptor.decrypt(
                    r.email_encrypted, aad=email_aad(r.user_id)
                ).decode(),
                "role": r.role,
            }
            for r in rows
        ]
    }
