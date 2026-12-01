"""The signed-in user: profile, merchant/mode switch, step-up 2FA, passkeys and recovery codes
(M1.2)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import delete, func, insert, select, update

from app.adapters.email import Template
from app.api.auth import email_aad
from app.api.common import Principal, Svc, require_session, rotate_session
from app.api.factors import (
    FactorProof,
    factor_summary,
    new_recovery_codes,
    passkey_ids,
    verify_factor,
)
from app.domain import passkeys
from app.repo.scope import scoped
from app.repo.tables import (
    accounts,
    memberships,
    sessions,
    totp_secrets,
    users,
    webauthn_credentials,
)
from app.services import Services
from directupi_common.errors import ApiError
from directupi_common.outbox import add_event

router = APIRouter()
Session = Annotated[Principal, Depends(require_session())]
StepUpSession = Annotated[Principal, Depends(require_session(step_up=True))]


async def _email_of(svc: Services, user_id: str) -> str:
    async with scoped(svc.sessions) as db:
        enc: bytes = (
            await db.execute(select(users.c.email_encrypted).where(users.c.id == user_id))
        ).scalar_one()
    return svc.encryptor.decrypt(enc, aad=email_aad(user_id)).decode()


@router.get("/me")
async def me(svc: Svc, principal: Session) -> dict[str, Any]:
    async with scoped(svc.sessions, user_id=principal.user_id) as db:
        rows = (
            await db.execute(
                select(accounts.c.id, accounts.c.name, memberships.c.role)
                .join(memberships, memberships.c.merchant_id == accounts.c.id)
                .where(memberships.c.user_id == principal.user_id)
                .order_by(memberships.c.created_at)
            )
        ).all()
        factors = await factor_summary(db, principal.user_id)
    return {
        "user_id": principal.user_id,
        "email": await _email_of(svc, principal.user_id),
        "merchant_id": principal.merchant_id,
        "livemode": principal.livemode,
        "role": principal.role,
        "merchants": [{"id": r.id, "name": r.name, "role": r.role} for r in rows],
        "two_factor": factors,
    }


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: str | None = None
    livemode: bool | None = None


@router.post("/session")
async def switch(
    body: SwitchRequest, request: Request, response: Response, svc: Svc, principal: Session
) -> dict[str, Any]:
    """Switch merchant and/or mode. A privilege change, so the session token is rotated."""
    changes: dict[str, Any] = {}
    if body.merchant_id is not None and body.merchant_id != principal.merchant_id:
        async with scoped(svc.sessions, user_id=principal.user_id) as db:
            member = (
                await db.execute(
                    select(memberships.c.role).where(
                        memberships.c.user_id == principal.user_id,
                        memberships.c.merchant_id == body.merchant_id,
                    )
                )
            ).first()
        if member is None:
            raise ApiError("resource_missing", param="merchant_id")
        changes["merchant_id"] = body.merchant_id
    if body.livemode is not None:
        changes["livemode"] = body.livemode
    if changes:
        async with scoped(svc.sessions) as db:
            await rotate_session(db, svc, request, response, principal, **changes)
    return {
        "merchant_id": changes.get("merchant_id", principal.merchant_id),
        "livemode": changes.get("livemode", principal.livemode),
    }


@router.post("/2fa/step-up/webauthn/options")
async def step_up_options(svc: Svc, principal: Session) -> dict[str, Any]:
    async with scoped(svc.sessions) as db:
        ids = await passkey_ids(db, principal.user_id)
        if not ids:
            raise ApiError("invalid_second_factor")
        options, challenge = passkeys.authentication_options(
            rp_id=svc.webauthn_rp_id, credential_ids=ids
        )
        await db.execute(
            update(sessions)
            .where(sessions.c.token_hash == principal.session_hash)
            .values(webauthn_challenge=challenge)
        )
    return {"options": options}


@router.post("/2fa/step-up")
async def step_up(
    body: FactorProof, request: Request, response: Response, svc: Svc, principal: Session
) -> dict[str, str]:
    async with scoped(svc.sessions) as db:
        challenge: bytes | None = (
            await db.execute(
                select(sessions.c.webauthn_challenge).where(
                    sessions.c.token_hash == principal.session_hash
                )
            )
        ).scalar_one()
        ok = await verify_factor(db, svc, principal.user_id, body, webauthn_challenge=challenge)
        if ok:
            await rotate_session(db, svc, request, response, principal, mfa_at=svc.clock.now())
    if not ok:
        raise ApiError("invalid_second_factor")
    return {"status": "verified"}


@router.post("/2fa/webauthn/register/options")
async def register_options(svc: Svc, principal: StepUpSession) -> dict[str, Any]:
    email = await _email_of(svc, principal.user_id)
    async with scoped(svc.sessions) as db:
        existing = await passkey_ids(db, principal.user_id)
        options, challenge = passkeys.registration_options(
            rp_id=svc.webauthn_rp_id, user_id=principal.user_id, user_name=email, existing=existing
        )
        await db.execute(
            update(sessions)
            .where(sessions.c.token_hash == principal.session_hash)
            .values(webauthn_challenge=challenge)
        )
    return {"options": options}


class RegisterPasskey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential: dict[str, Any]
    name: Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]


async def _two_factor_changed(svc: Services, principal: Principal, change: str) -> None:
    await svc.email.send(
        await _email_of(svc, principal.user_id), Template.TWO_FACTOR_CHANGED, {"change": change}
    )


@router.post("/2fa/webauthn/register", status_code=201)
async def register_passkey(
    body: RegisterPasskey, svc: Svc, principal: StepUpSession
) -> dict[str, str]:
    async with scoped(svc.sessions) as db:
        challenge: bytes | None = (
            await db.execute(
                select(sessions.c.webauthn_challenge).where(
                    sessions.c.token_hash == principal.session_hash
                )
            )
        ).scalar_one()
        if challenge is None:
            raise ApiError("invalid_second_factor")
        try:
            cred = passkeys.verify_registration(
                body.credential,
                challenge=challenge,
                rp_id=svc.webauthn_rp_id,
                origin=svc.dashboard_origin,
            )
        except passkeys.PasskeyError:
            raise ApiError("invalid_second_factor") from None
        await db.execute(
            insert(webauthn_credentials).values(
                id=cred.credential_id,
                user_id=principal.user_id,
                public_key=cred.public_key,
                sign_count=cred.sign_count,
                name=body.name,
                created_at=svc.clock.now(),
            )
        )
        await db.execute(
            update(sessions)
            .where(sessions.c.token_hash == principal.session_hash)
            .values(webauthn_challenge=None)
        )
        await add_event(
            db,
            svc.event(
                "security.two_factor.changed",
                {"user_id": principal.user_id, "change": "passkey_added"},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    await _two_factor_changed(svc, principal, "passkey added")
    return {"id": cred.credential_id}


async def _factor_count(svc: Services, user_id: str) -> int:
    async with scoped(svc.sessions) as db:
        totp_count = (
            await db.execute(select(func.count()).where(totp_secrets.c.user_id == user_id))
        ).scalar_one()
        keys = (
            await db.execute(select(func.count()).where(webauthn_credentials.c.user_id == user_id))
        ).scalar_one()
    return int(totp_count) + int(keys)


@router.delete("/2fa/webauthn/{credential_id}")
async def remove_passkey(credential_id: str, svc: Svc, principal: StepUpSession) -> dict[str, str]:
    if await _factor_count(svc, principal.user_id) <= 1:
        raise ApiError("invalid_parameter", "You must keep at least one second factor.")
    async with scoped(svc.sessions) as db:
        removed = await db.execute(
            delete(webauthn_credentials)
            .where(
                webauthn_credentials.c.id == credential_id,
                webauthn_credentials.c.user_id == principal.user_id,
            )
            .returning(webauthn_credentials.c.id)
        )
        if removed.first() is None:
            raise ApiError("resource_missing")
        await add_event(
            db,
            svc.event(
                "security.two_factor.changed",
                {"user_id": principal.user_id, "change": "passkey_removed"},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    await _two_factor_changed(svc, principal, "passkey removed")
    return {"status": "removed"}


@router.delete("/2fa/totp")
async def remove_totp(svc: Svc, principal: StepUpSession) -> dict[str, str]:
    if await _factor_count(svc, principal.user_id) <= 1:
        raise ApiError("invalid_parameter", "You must keep at least one second factor.")
    async with scoped(svc.sessions) as db:
        removed = await db.execute(
            delete(totp_secrets)
            .where(totp_secrets.c.user_id == principal.user_id)
            .returning(totp_secrets.c.user_id)
        )
        if removed.first() is None:
            raise ApiError("resource_missing")
        await add_event(
            db,
            svc.event(
                "security.two_factor.changed",
                {"user_id": principal.user_id, "change": "totp_removed"},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    await _two_factor_changed(svc, principal, "authenticator app removed")
    return {"status": "removed"}


@router.post("/2fa/recovery-codes")
async def regenerate_recovery_codes(svc: Svc, principal: StepUpSession) -> dict[str, list[str]]:
    async with scoped(svc.sessions) as db:
        codes = await new_recovery_codes(db, svc, principal.user_id)
        await add_event(
            db,
            svc.event(
                "security.two_factor.changed",
                {"user_id": principal.user_id, "change": "recovery_codes_regenerated"},
                merchant_id=principal.merchant_id,
                livemode=principal.livemode,
            ),
        )
    await _two_factor_changed(svc, principal, "recovery codes regenerated")
    return {"recovery_codes": codes}
