"""Shared request plumbing: services lookup, origin checks, cookies, session creation and the
session policy.

Dashboard sessions (identity spec §3): opaque token in a `__Host-` cookie (Secure, HttpOnly,
SameSite=Strict), 12 h absolute / 30 min idle, bound to the browser family, rotated on privilege
change. Unsafe methods need the double-submit CSRF token (bound to the session) and an Origin equal
to the dashboard origin.
"""

import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Cookie, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import security as sec
from app.domain.roles import STEP_UP_ACTIONS, Action, can
from app.repo.scope import scoped
from app.repo.tables import memberships, sessions
from app.services import Services
from directupi_common.errors import ApiError
from directupi_common.outbox import add_event
from directupi_common.web import mark_policy

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_origin(request: Request, svc: Services) -> None:
    """Browsers send Origin on every POST; anything else is a cross-site or scripted request."""
    origin = request.headers.get("origin")
    if origin is None or not hmac.compare_digest(origin, svc.dashboard_origin):
        raise ApiError("csrf_failed")


def browser_origin() -> Callable[[Request], Awaitable[None]]:
    """Policy for unauthenticated cookie-issuing routes (signup, login): Origin must be the
    dashboard. Stops login CSRF; the routes themselves need no session."""

    async def dependency(request: Request) -> None:
        check_origin(request, services(request))

    return mark_policy(dependency, "public+origin")


def set_session_cookies(response: Response, svc: Services, token: str) -> None:
    common = {"secure": True, "samesite": "strict", "path": "/"}
    response.set_cookie(
        sec.SESSION_COOKIE,
        token,
        httponly=True,
        max_age=int(sec.SESSION_ABSOLUTE.total_seconds()),
        **common,  # type: ignore[arg-type]
    )
    response.set_cookie(
        sec.CSRF_COOKIE,
        sec.csrf_token(svc.lookup_pepper, sec.token_hash(token)),
        httponly=False,  # the dashboard reads it and echoes it in X-CSRF-Token
        max_age=int(sec.SESSION_ABSOLUTE.total_seconds()),
        **common,  # type: ignore[arg-type]
    )


def clear_session_cookies(response: Response) -> None:
    for name in (sec.SESSION_COOKIE, sec.CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=True, samesite="strict")


async def create_session(
    db: AsyncSession,
    svc: Services,
    request: Request,
    *,
    user_id: str,
    merchant_id: str,
    livemode: bool = False,
    mfa_at: datetime | None,
) -> str:
    token = sec.new_token()
    now = svc.clock.now()
    await db.execute(
        sessions.insert().values(
            token_hash=sec.token_hash(token),
            user_id=user_id,
            merchant_id=merchant_id,
            livemode=livemode,
            mfa_at=mfa_at,
            ua_family=sec.ua_family(request.headers.get("user-agent")),
            ip_hash=sec.lookup_hash(svc.lookup_pepper, client_ip(request)),
            created_at=now,
            expires_at=now + sec.SESSION_ABSOLUTE,
            last_seen_at=now,
        )
    )
    return token


async def rotate_session(
    db: AsyncSession,
    svc: Services,
    request: Request,
    response: Response,
    principal: "Principal",
    **changes: object,
) -> str:
    """Privilege change: revoke the old token, issue a new one carrying `changes`."""
    now = svc.clock.now()
    await db.execute(
        update(sessions)
        .where(sessions.c.token_hash == principal.session_hash)
        .values(revoked_at=now)
    )
    token = await create_session(
        db,
        svc,
        request,
        user_id=principal.user_id,
        merchant_id=str(changes.get("merchant_id", principal.merchant_id)),
        livemode=bool(changes.get("livemode", principal.livemode)),
        mfa_at=changes.get("mfa_at", principal.mfa_at),  # type: ignore[arg-type]
    )
    set_session_cookies(response, svc, token)
    return token


@dataclass(frozen=True)
class Principal:
    user_id: str
    merchant_id: str
    livemode: bool
    role: str
    mfa_at: datetime | None
    session_hash: str


async def _load_principal(request: Request, svc: Services, raw_token: str | None) -> Principal:
    if not raw_token:
        raise ApiError("session_invalid")
    token_hash = sec.token_hash(raw_token)
    now = svc.clock.now()
    async with scoped(svc.sessions) as db:
        row = (
            await db.execute(select(sessions).where(sessions.c.token_hash == token_hash))
        ).first()
        if row is None or not sec.session_valid(
            now,
            expires_at=row.expires_at,
            last_seen_at=row.last_seen_at,
            revoked=row.revoked_at is not None,
        ):
            raise ApiError("session_invalid")
        if row.ua_family != sec.ua_family(request.headers.get("user-agent")):
            await db.execute(
                update(sessions).where(sessions.c.token_hash == token_hash).values(revoked_at=now)
            )
            await add_event(
                db,
                svc.event(
                    "security.session.anomaly",
                    {"user_id": row.user_id, "reason": "browser_changed"},
                    merchant_id=row.merchant_id,
                    livemode=row.livemode,
                ),
            )
            hijacked = True  # raise after the commit, or the revocation would roll back
        else:
            hijacked = False
            await db.execute(
                update(sessions).where(sessions.c.token_hash == token_hash).values(last_seen_at=now)
            )
    if hijacked:
        raise ApiError("session_invalid")
    async with scoped(svc.sessions, user_id=row.user_id) as db:
        role: str | None = (
            await db.execute(
                select(memberships.c.role).where(
                    memberships.c.user_id == row.user_id,
                    memberships.c.merchant_id == row.merchant_id,
                )
            )
        ).scalar_one_or_none()
    if role is None:  # removed from the team since the session started
        raise ApiError("session_invalid")
    return Principal(row.user_id, row.merchant_id, row.livemode, role, row.mfa_at, token_hash)


def require_session(
    action: Action | None = None, *, step_up: bool | None = None
) -> Callable[..., Awaitable[Principal]]:
    """Logged-in dashboard user; with `action`, their role must allow it (docs: role matrix).
    Step-up is required for the spec's sensitive actions unless overridden."""
    needs_step_up = (action in STEP_UP_ACTIONS) if step_up is None else step_up

    async def dependency(
        request: Request,
        du_session: Annotated[str | None, Cookie(alias=sec.SESSION_COOKIE)] = None,
    ) -> Principal:
        svc = services(request)
        principal = await _load_principal(request, svc, du_session)
        if request.method not in SAFE_METHODS:
            check_origin(request, svc)
            supplied = request.headers.get(sec.CSRF_HEADER, "")
            expected = sec.csrf_token(svc.lookup_pepper, principal.session_hash)
            if not hmac.compare_digest(supplied, expected):
                raise ApiError("csrf_failed")
        if action is not None and not can(principal.role, action):
            raise ApiError("insufficient_scope")
        if needs_step_up and not sec.has_recent_2fa(svc.clock.now(), principal.mfa_at):
            raise ApiError("step_up_required")
        request.state.principal = principal
        return principal

    name = (
        "session" + (f":{action.value}" if action else "") + ("+step_up" if needs_step_up else "")
    )
    return mark_policy(dependency, name)
