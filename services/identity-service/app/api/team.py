"""Teams, roles and invites (M1.3). Rules: only owners grant/change/remove the owner role, a team
always keeps an owner, and a member whose role changes or who is removed loses their sessions on
that merchant."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import Template
from app.api.auth import email_aad
from app.api.common import Principal, Svc, require_session
from app.domain import security as sec
from app.domain.roles import Action, can_assign
from app.repo.scope import scoped
from app.repo.tables import accounts, invites, memberships, sessions, users
from app.services import Services
from directupi_common.auth import Role
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id

router = APIRouter(prefix="/team")
accept_router = APIRouter()
Member = Annotated[Principal, Depends(require_session())]
Manager = Annotated[Principal, Depends(require_session(Action.MANAGE_TEAM))]
_IDS = frozenset({"usr", "inv"})


def invite_aad(invite_id: str) -> str:
    return f"invites.email:{invite_id}"


@router.get("/members")
async def list_members(svc: Svc, principal: Member) -> dict[str, Any]:
    async with scoped(svc.sessions, merchant_id=principal.merchant_id) as db:
        rows = (
            await db.execute(
                select(memberships.c.user_id, memberships.c.role, users.c.email_encrypted)
                .join(users, users.c.id == memberships.c.user_id)
                .where(memberships.c.merchant_id == principal.merchant_id)
                .order_by(memberships.c.created_at)
            )
        ).all()
        pending = (
            await db.execute(
                select(
                    invites.c.id, invites.c.role, invites.c.email_encrypted, invites.c.expires_at
                ).where(
                    invites.c.merchant_id == principal.merchant_id,
                    invites.c.accepted_at.is_(None),
                    invites.c.revoked_at.is_(None),
                    invites.c.expires_at > svc.clock.now(),
                )
            )
        ).all()
    dec = svc.encryptor.decrypt
    return {
        "members": [
            {
                "user_id": r.user_id,
                "role": r.role,
                "email": dec(r.email_encrypted, aad=email_aad(r.user_id)).decode(),
            }
            for r in rows
        ],
        "invites": [
            {
                "id": i.id,
                "role": i.role,
                "email": dec(i.email_encrypted, aad=invite_aad(i.id)).decode(),
            }
            for i in pending
        ],
    }


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[str, StringConstraints(max_length=254)]
    role: Role


@router.post("/members", status_code=201)
async def invite(body: InviteRequest, svc: Svc, principal: Manager) -> dict[str, str]:
    from app.api.auth import _email  # same normalisation and validation as sign-up

    email, email_hash = _email(svc, body.email)
    if not can_assign(principal.role, body.role, None):
        raise ApiError("insufficient_scope")
    token, invite_id, now = sec.new_token(), svc.ids.new("inv"), svc.clock.now()
    async with scoped(svc.sessions, merchant_id=principal.merchant_id) as db:
        already = (
            await db.execute(
                select(memberships.c.user_id)
                .join(users, users.c.id == memberships.c.user_id)
                .where(
                    memberships.c.merchant_id == principal.merchant_id,
                    users.c.email_hash == email_hash,
                )
            )
        ).first()
        if already is not None:
            raise ApiError("already_member")
        merchant_name: str = (
            await db.execute(select(accounts.c.name).where(accounts.c.id == principal.merchant_id))
        ).scalar_one()
        await db.execute(
            insert(invites).values(
                id=invite_id,
                merchant_id=principal.merchant_id,
                email_hash=email_hash,
                email_encrypted=svc.encryptor.encrypt(email.encode(), aad=invite_aad(invite_id)),
                role=body.role,
                token_hash=sec.token_hash(token),
                invited_by=principal.user_id,
                expires_at=now + sec.INVITE_TTL,
                created_at=now,
            )
        )
    link = f"{svc.dashboard_origin}/accept-invite#token={token}"
    await svc.email.send(
        email, Template.INVITE, {"merchant": merchant_name, "role": body.role, "link": link}
    )
    return {"id": invite_id}


async def _member_role(db: AsyncSession, merchant_id: str, user_id: str) -> str:
    role: str | None = (
        await db.execute(
            select(memberships.c.role).where(
                memberships.c.merchant_id == merchant_id, memberships.c.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if role is None:
        raise ApiError("resource_missing")
    return str(role)


async def _owners(db: AsyncSession, merchant_id: str) -> int:
    return int(
        (
            await db.execute(
                select(func.count()).where(
                    memberships.c.merchant_id == merchant_id, memberships.c.role == "owner"
                )
            )
        ).scalar_one()
    )


async def _end_sessions(db: AsyncSession, svc: Services, merchant_id: str, user_id: str) -> None:
    await db.execute(
        update(sessions)
        .where(
            sessions.c.user_id == user_id,
            sessions.c.merchant_id == merchant_id,
            sessions.c.revoked_at.is_(None),
        )
        .values(revoked_at=svc.clock.now())
    )


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


@router.patch("/members/{user_id}")
async def change_role(
    user_id: str, body: RoleChange, svc: Svc, principal: Manager
) -> dict[str, str]:
    if not is_valid_id(user_id, "usr", extra_prefixes=_IDS):
        raise ApiError("resource_missing")
    async with scoped(svc.sessions, merchant_id=principal.merchant_id) as db:
        # Serialise role changes per merchant so two concurrent demotions can't remove the last
        # owner.
        await db.execute(
            select(accounts.c.id).where(accounts.c.id == principal.merchant_id).with_for_update()
        )
        current = await _member_role(db, principal.merchant_id, user_id)
        if not can_assign(principal.role, body.role, current):
            raise ApiError("insufficient_scope")
        if (
            current == "owner"
            and body.role != "owner"
            and await _owners(db, principal.merchant_id) <= 1
        ):
            raise ApiError("last_owner")
        await db.execute(
            update(memberships)
            .where(
                memberships.c.merchant_id == principal.merchant_id, memberships.c.user_id == user_id
            )
            .values(role=body.role)
        )
        if user_id != principal.user_id:
            await _end_sessions(db, svc, principal.merchant_id, user_id)
    return {"user_id": user_id, "role": body.role}


@router.delete("/members/{user_id}")
async def remove_member(user_id: str, svc: Svc, principal: Manager) -> dict[str, str]:
    if not is_valid_id(user_id, "usr", extra_prefixes=_IDS):
        raise ApiError("resource_missing")
    async with scoped(svc.sessions, merchant_id=principal.merchant_id) as db:
        await db.execute(
            select(accounts.c.id).where(accounts.c.id == principal.merchant_id).with_for_update()
        )
        current = await _member_role(db, principal.merchant_id, user_id)
        if current == "owner" and principal.role != "owner":
            raise ApiError("insufficient_scope")
        if current == "owner" and await _owners(db, principal.merchant_id) <= 1:
            raise ApiError("last_owner")
        await db.execute(
            delete(memberships).where(
                memberships.c.merchant_id == principal.merchant_id, memberships.c.user_id == user_id
            )
        )
        await _end_sessions(db, svc, principal.merchant_id, user_id)
    return {"status": "removed"}


@router.delete("/invites/{invite_id}")
async def revoke_invite(invite_id: str, svc: Svc, principal: Manager) -> dict[str, str]:
    async with scoped(svc.sessions, merchant_id=principal.merchant_id) as db:
        done = await db.execute(
            update(invites)
            .where(
                invites.c.id == invite_id,
                invites.c.merchant_id == principal.merchant_id,
                invites.c.accepted_at.is_(None),
            )
            .values(revoked_at=svc.clock.now())
            .returning(invites.c.id)
        )
        if done.first() is None:
            raise ApiError("resource_missing")
    return {"status": "revoked"}


class AcceptInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Annotated[str, StringConstraints(min_length=16, max_length=128)]


@accept_router.post("/invites/accept")
async def accept_invite(body: AcceptInvite, svc: Svc, principal: Member) -> dict[str, str]:
    """The logged-in user must own the invited email address (people without an account sign up
    first). The token only finds the invite; accepting it and adding the membership happen in one
    transaction under that merchant's RLS scope."""
    token_hash = sec.token_hash(body.token)
    now = svc.clock.now()
    async with scoped(svc.sessions, invite_token_hash=token_hash) as db:
        found = (
            await db.execute(
                select(invites.c.merchant_id).where(invites.c.token_hash == token_hash)
            )
        ).first()
        my_hash: str = (
            await db.execute(select(users.c.email_hash).where(users.c.id == principal.user_id))
        ).scalar_one()
    if found is None:
        raise ApiError("invalid_token", param="token")
    merchant_id: str = found.merchant_id
    async with scoped(svc.sessions, merchant_id=merchant_id) as db:
        row = (
            await db.execute(
                select(invites).where(invites.c.token_hash == token_hash).with_for_update()
            )
        ).first()
        if (
            row is None
            or row.accepted_at
            or row.revoked_at
            or row.expires_at <= now
            or row.email_hash != my_hash
        ):
            raise ApiError("invalid_token", param="token")
        await db.execute(update(invites).where(invites.c.id == row.id).values(accepted_at=now))
        exists = (
            await db.execute(
                select(memberships.c.role).where(
                    memberships.c.merchant_id == merchant_id,
                    memberships.c.user_id == principal.user_id,
                )
            )
        ).first()
        if exists is None:
            await db.execute(
                insert(memberships).values(
                    merchant_id=merchant_id,
                    user_id=principal.user_id,
                    role=row.role,
                    created_at=now,
                )
            )
    return {"merchant_id": merchant_id, "role": row.role}
