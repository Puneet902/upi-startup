"""Sign-up, email verification, login (password then second factor), logout, password reset (M1.1,
M1.2).

Enumeration resistance (docs/10 §3): sign-up and reset always answer 202; login does the same
password-hash work whether or not the account exists, and lockout is tracked per email hash so a
locked account and an unknown email behave the same.
"""

import re
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import Template
from app.api.common import (
    Principal,
    Svc,
    browser_origin,
    clear_session_cookies,
    client_ip,
    create_session,
    require_session,
    set_session_cookies,
)
from app.api.factors import (
    FactorProof,
    factor_summary,
    new_recovery_codes,
    passkey_ids,
    totp_aad,
    verify_factor,
)
from app.domain import passkeys, totp
from app.domain import security as sec
from app.domain.passwords import PasswordRejected, check_policy
from app.repo.scope import scoped
from app.repo.tables import (
    accounts,
    email_tokens,
    login_attempts,
    login_challenges,
    memberships,
    sessions,
    totp_secrets,
    users,
)
from app.services import Services
from directupi_common.errors import ApiError
from directupi_common.outbox import add_event

router = APIRouter()
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}$")
Email = Annotated[str, StringConstraints(max_length=254)]
Password = Annotated[str, StringConstraints(max_length=1024)]
Token = Annotated[str, StringConstraints(min_length=16, max_length=128)]


def _email(svc: Services, raw: str) -> tuple[str, str]:
    email = sec.normalise_email(raw)
    if not _EMAIL_RE.match(email):
        raise ApiError("invalid_parameter", param="email")
    return email, sec.lookup_hash(svc.lookup_pepper, f"email:{email}")


def email_aad(user_id: str) -> str:
    return f"users.email:{user_id}"


def _link(svc: Services, path: str, token: str) -> str:
    return f"{svc.dashboard_origin}/{path}#token={token}"  # fragment: never sent to servers or logs


def _policy(svc: Services, password: str, email: str) -> None:
    try:
        check_policy(password, svc.breach, email=email)
    except PasswordRejected as exc:
        raise ApiError("weak_password", exc.reason, param="password") from None


async def _issue_email_token(
    db: AsyncSession, svc: Services, user_id: str, purpose: str, ttl: timedelta
) -> str:
    token = sec.new_token()
    now = svc.clock.now()
    await db.execute(
        insert(email_tokens).values(
            token_hash=sec.token_hash(token),
            user_id=user_id,
            purpose=purpose,
            expires_at=now + ttl,
            created_at=now,
        )
    )
    return token


async def _consume_email_token(db: AsyncSession, svc: Services, token: str, purpose: str) -> str:
    now = svc.clock.now()
    row = (
        await db.execute(
            update(email_tokens)
            .where(
                email_tokens.c.token_hash == sec.token_hash(token),
                email_tokens.c.purpose == purpose,
                email_tokens.c.used_at.is_(None),
                email_tokens.c.expires_at > now,
            )
            .values(used_at=now)
            .returning(email_tokens.c.user_id)
        )
    ).first()
    if row is None:
        raise ApiError("invalid_token", param="token")
    return str(row.user_id)


# --- sign-up and verification ---


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: Password
    business_name: Annotated[
        str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)
    ]


@router.post("/signup", status_code=202, dependencies=[Depends(browser_origin())])
async def signup(body: SignupRequest, svc: Svc) -> dict[str, str]:
    email, email_hash = _email(svc, body.email)
    _policy(svc, body.password, email)
    password_hash = svc.hasher.hash(
        body.password
    )  # always, so timing doesn't reveal existing accounts
    now = svc.clock.now()
    user_id, merchant_id = svc.ids.new("usr"), svc.ids.new("mer")
    template, token_purpose = Template.VERIFY_EMAIL, "verify_email"
    try:
        async with scoped(svc.sessions, merchant_id=merchant_id, user_id=user_id) as db:
            existing = (
                await db.execute(
                    select(users.c.id, users.c.status).where(users.c.email_hash == email_hash)
                )
            ).first()
            if existing is not None:
                if existing.status == "pending":  # never verified: resend the verification link
                    token = await _issue_email_token(
                        db, svc, existing.id, token_purpose, sec.EMAIL_VERIFY_TTL
                    )
                    link = _link(svc, "verify-email", token)
                else:
                    template = Template.SIGNUP_EXISTING
                    link = f"{svc.dashboard_origin}/login"
            else:
                await db.execute(
                    insert(accounts).values(
                        id=merchant_id, name=body.business_name, status="active", created_at=now
                    )
                )
                await db.execute(
                    insert(users).values(
                        id=user_id,
                        email_hash=email_hash,
                        email_encrypted=svc.encryptor.encrypt(
                            email.encode(), aad=email_aad(user_id)
                        ),
                        password_hash=password_hash,
                        status="pending",
                        created_at=now,
                        updated_at=now,
                    )
                )
                await db.execute(
                    insert(memberships).values(
                        merchant_id=merchant_id, user_id=user_id, role="owner", created_at=now
                    )
                )
                token = await _issue_email_token(
                    db, svc, user_id, token_purpose, sec.EMAIL_VERIFY_TTL
                )
                link = _link(svc, "verify-email", token)
                await add_event(
                    db,
                    svc.event(
                        "user.created",
                        {
                            "user_id": user_id,
                            "merchant_id": merchant_id,
                            "role": "owner",
                            "business_name": body.business_name,
                        },
                        merchant_id=merchant_id,
                        livemode=False,
                    ),
                )
    except IntegrityError:  # concurrent sign-up with the same email won the race
        template, link = Template.SIGNUP_EXISTING, f"{svc.dashboard_origin}/login"
    await svc.email.send(email, template, {"link": link})
    return {"status": "check_your_email"}


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Token


@router.post("/email/verify", dependencies=[Depends(browser_origin())])
async def verify_email(body: TokenRequest, svc: Svc) -> dict[str, str]:
    async with scoped(svc.sessions) as db:
        user_id = await _consume_email_token(db, svc, body.token, "verify_email")
        now = svc.clock.now()
        await db.execute(
            update(users)
            .where(users.c.id == user_id, users.c.status == "pending")
            .values(status="active", email_verified_at=now, updated_at=now)
        )
    return {"status": "verified"}


# --- login ---


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: Password


async def _attempt_counts(
    db: AsyncSession, email_hash: str, ip_hash: str, now: datetime
) -> sec.Throttle:
    since = now - sec.FAILURE_WINDOW
    last_success = (
        await db.execute(
            select(func.max(login_attempts.c.at)).where(
                login_attempts.c.email_hash == email_hash, login_attempts.c.success.is_(True)
            )
        )
    ).scalar_one_or_none()
    start = max(since, last_success) if last_success else since
    failures = (
        await db.execute(
            select(func.count(), func.max(login_attempts.c.at)).where(
                login_attempts.c.email_hash == email_hash,
                login_attempts.c.success.is_(False),
                login_attempts.c.at > start,
            )
        )
    ).one()
    ip_failures = (
        await db.execute(
            select(func.count()).where(
                login_attempts.c.ip_hash == ip_hash,
                login_attempts.c.success.is_(False),
                login_attempts.c.at > since,
            )
        )
    ).scalar_one()
    count, last_failure = int(failures[0]), failures[1]
    locked_until = (
        last_failure + sec.LOCK_DURATION if sec.should_lock(count) and last_failure else None
    )
    return sec.check_login_allowed(
        now,
        locked_until=locked_until,
        recent_failures=count,
        last_failure_at=last_failure,
        ip_recent_failures=int(ip_failures),
    )


def _rate_limited(retry_after: int) -> ApiError:
    return ApiError("rate_limited", headers={"Retry-After": str(max(retry_after, 1))})


@router.post("/login", dependencies=[Depends(browser_origin())])
async def login(body: LoginRequest, request: Request, svc: Svc) -> dict[str, Any]:
    email, email_hash = _email(svc, body.email)
    ip_hash = sec.lookup_hash(svc.lookup_pepper, f"ip:{client_ip(request)}")
    now = svc.clock.now()
    async with scoped(svc.sessions) as db:
        throttle = await _attempt_counts(db, email_hash, ip_hash, now)
        user = (await db.execute(select(users).where(users.c.email_hash == email_hash))).first()
    # Hash work happens even when throttled or unknown, so timing is the same in every case.
    ok = svc.hasher.verify(user.password_hash if user else None, body.password)
    if not throttle.allowed:
        raise _rate_limited(throttle.retry_after)
    async with scoped(svc.sessions) as db:
        await db.execute(
            insert(login_attempts).values(
                email_hash=email_hash, ip_hash=ip_hash, success=ok, at=now
            )
        )
        if not ok:
            after = await _attempt_counts(db, email_hash, ip_hash, now + timedelta(microseconds=1))
            just_locked = after.locked and not throttle.locked and user is not None
            await add_event(
                db,
                svc.event(
                    "user.login.failed",
                    {"user_id": user.id if user else None, "locked": just_locked},
                    merchant_id=None,
                    livemode=False,
                ),
            )
    if not ok:
        if just_locked:
            await svc.email.send(
                email, Template.ACCOUNT_LOCKED, {"link": f"{svc.dashboard_origin}/reset-password"}
            )
        raise ApiError("invalid_credentials")
    if user is None:  # unreachable: verify() is False without a stored hash; fail closed anyway
        raise ApiError("invalid_credentials")
    if user.status != "active":
        raise ApiError("email_not_verified")
    if svc.hasher.needs_rehash(user.password_hash):
        async with scoped(svc.sessions) as db:
            await db.execute(
                update(users)
                .where(users.c.id == user.id)
                .values(password_hash=svc.hasher.hash(body.password))
            )
    token = sec.new_token()
    async with scoped(svc.sessions) as db:
        await db.execute(
            insert(login_challenges).values(
                token_hash=sec.token_hash(token),
                user_id=user.id,
                attempts=0,
                expires_at=now + sec.CHALLENGE_TTL,
                created_at=now,
            )
        )
        factors = await factor_summary(db, user.id)
    methods = (["webauthn"] if factors["passkeys"] else []) + (["totp"] if factors["totp"] else [])
    if methods and factors["recovery_codes_remaining"]:
        methods.append("recovery")
    return {
        "challenge": token,
        "next": "verify_2fa" if methods else "enroll_2fa",
        "methods": methods,
    }


async def _challenge(db: AsyncSession, svc: Services, token: str) -> Any:  # noqa: ANN401 - Row
    row = (
        await db.execute(
            select(login_challenges)
            .where(login_challenges.c.token_hash == sec.token_hash(token))
            .with_for_update()
        )
    ).first()
    if (
        row is None
        or row.used_at is not None
        or row.expires_at <= svc.clock.now()
        or row.attempts >= sec.CHALLENGE_MAX_ATTEMPTS
    ):
        raise ApiError("invalid_second_factor")
    return row


async def _finish_login(
    db: AsyncSession, svc: Services, request: Request, response: Response, user_id: str
) -> str:
    now = svc.clock.now()
    async with scoped(svc.sessions, user_id=user_id) as mdb:
        merchant_id: str | None = (
            await mdb.execute(
                select(memberships.c.merchant_id)
                .where(memberships.c.user_id == user_id)
                .order_by(memberships.c.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()
    if merchant_id is None:  # a user always has at least one membership; fail closed if not
        raise ApiError("session_invalid")
    token = await create_session(
        db, svc, request, user_id=user_id, merchant_id=merchant_id, mfa_at=now
    )
    await add_event(
        db,
        svc.event(
            "user.login.succeeded", {"user_id": user_id}, merchant_id=merchant_id, livemode=False
        ),
    )
    set_session_cookies(response, svc, token)
    return merchant_id


class ChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge: Token


@router.post("/login/2fa/totp/enroll", dependencies=[Depends(browser_origin())])
async def enroll_totp(body: ChallengeRequest, svc: Svc) -> dict[str, str]:
    """First login only: users with no second factor must enrol one before getting a session."""
    async with scoped(svc.sessions) as db:
        row = await _challenge(db, svc, body.challenge)
        factors = await factor_summary(db, row.user_id)
        if factors["totp"] or factors["passkeys"]:
            raise ApiError("invalid_second_factor")
        secret = totp.new_secret()
        await db.execute(
            update(login_challenges)
            .where(login_challenges.c.token_hash == row.token_hash)
            .values(
                pending_totp_encrypted=svc.encryptor.encrypt(
                    secret.encode(), aad=totp_aad(row.user_id)
                )
            )
        )
        email = svc.encryptor.decrypt(
            (
                await db.execute(select(users.c.email_encrypted).where(users.c.id == row.user_id))
            ).scalar_one(),
            aad=email_aad(row.user_id),
        ).decode()
    return {"secret": secret, "otpauth_uri": totp.provisioning_uri(secret, email)}


class ConfirmTotpRequest(ChallengeRequest):
    code: Annotated[str, StringConstraints(min_length=6, max_length=6)]


@router.post("/login/2fa/totp/confirm", dependencies=[Depends(browser_origin())])
async def confirm_totp(
    body: ConfirmTotpRequest, request: Request, response: Response, svc: Svc
) -> dict[str, Any]:
    async with scoped(svc.sessions) as db:
        row = await _challenge(db, svc, body.challenge)
        if row.pending_totp_encrypted is None:
            raise ApiError("invalid_second_factor")
        secret = svc.encryptor.decrypt(
            row.pending_totp_encrypted, aad=totp_aad(row.user_id)
        ).decode()
        step = totp.verify(secret, body.code, svc.clock.now(), last_used_step=None)
        if step is None:
            await db.execute(
                update(login_challenges)
                .where(login_challenges.c.token_hash == row.token_hash)
                .values(attempts=row.attempts + 1)
            )
            failed = True
        else:
            failed = False
            now = svc.clock.now()
            await db.execute(
                insert(totp_secrets).values(
                    user_id=row.user_id,
                    secret_encrypted=svc.encryptor.encrypt(
                        secret.encode(), aad=totp_aad(row.user_id)
                    ),
                    last_used_step=step,
                    created_at=now,
                )
            )
            await db.execute(
                update(login_challenges)
                .where(login_challenges.c.token_hash == row.token_hash)
                .values(used_at=now)
            )
            codes = await new_recovery_codes(db, svc, row.user_id)
            merchant_id = await _finish_login(db, svc, request, response, row.user_id)
            await add_event(
                db,
                svc.event(
                    "security.two_factor.changed",
                    {"user_id": row.user_id, "change": "totp_enabled"},
                    merchant_id=merchant_id,
                    livemode=False,
                ),
            )
    if failed:
        raise ApiError("invalid_second_factor")
    return {"status": "logged_in", "recovery_codes": codes}


@router.post("/login/2fa/webauthn/options", dependencies=[Depends(browser_origin())])
async def login_passkey_options(body: ChallengeRequest, svc: Svc) -> dict[str, Any]:
    async with scoped(svc.sessions) as db:
        row = await _challenge(db, svc, body.challenge)
        ids = await passkey_ids(db, row.user_id)
        if not ids:
            raise ApiError("invalid_second_factor")
        options, challenge = passkeys.authentication_options(
            rp_id=svc.webauthn_rp_id, credential_ids=ids
        )
        await db.execute(
            update(login_challenges)
            .where(login_challenges.c.token_hash == row.token_hash)
            .values(webauthn_challenge=challenge)
        )
    return {"options": options}


class SecondFactorRequest(FactorProof):
    challenge: Token


@router.post("/login/2fa", dependencies=[Depends(browser_origin())])
async def login_second_factor(
    body: SecondFactorRequest, request: Request, response: Response, svc: Svc
) -> dict[str, str]:
    async with scoped(svc.sessions) as db:
        row = await _challenge(db, svc, body.challenge)
        ok = await verify_factor(
            db,
            svc,
            row.user_id,
            FactorProof(method=body.method, code=body.code, credential=body.credential),
            webauthn_challenge=row.webauthn_challenge,
        )
        now = svc.clock.now()
        await db.execute(
            update(login_challenges)
            .where(login_challenges.c.token_hash == row.token_hash)
            .values(attempts=row.attempts + 1, used_at=now if ok else None, webauthn_challenge=None)
        )
        if ok:
            await _finish_login(db, svc, request, response, row.user_id)
    if not ok:
        raise ApiError("invalid_second_factor")
    return {"status": "logged_in"}


# --- logout ---


@router.post("/logout")
async def logout(
    response: Response, svc: Svc, principal: Annotated[Principal, Depends(require_session())]
) -> dict[str, str]:
    async with scoped(svc.sessions) as db:
        await db.execute(
            update(sessions)
            .where(sessions.c.token_hash == principal.session_hash)
            .values(revoked_at=svc.clock.now())
        )
    clear_session_cookies(response)
    return {"status": "logged_out"}


@router.post("/sessions/revoke-all")
async def revoke_all(
    response: Response, svc: Svc, principal: Annotated[Principal, Depends(require_session())]
) -> dict[str, int]:
    async with scoped(svc.sessions) as db:
        result = await db.execute(
            update(sessions)
            .where(sessions.c.user_id == principal.user_id, sessions.c.revoked_at.is_(None))
            .values(revoked_at=svc.clock.now())
            .returning(sessions.c.token_hash)
        )
        count = len(result.all())
    clear_session_cookies(response)
    return {"revoked": count}


# --- password reset ---


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email


@router.post("/password/reset/request", status_code=202, dependencies=[Depends(browser_origin())])
async def reset_request(body: ResetRequest, svc: Svc) -> dict[str, str]:
    email, email_hash = _email(svc, body.email)
    token: str | None = None
    async with scoped(svc.sessions) as db:
        user_id: str | None = (
            await db.execute(select(users.c.id).where(users.c.email_hash == email_hash))
        ).scalar_one_or_none()
        if user_id is not None:
            token = await _issue_email_token(
                db, svc, user_id, "reset_password", sec.PASSWORD_RESET_TTL
            )
    if token is not None:
        await svc.email.send(
            email, Template.PASSWORD_RESET, {"link": _link(svc, "reset-password", token)}
        )
    return {"status": "check_your_email"}


class ResetConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Token
    password: Password = Field()


@router.post("/password/reset/confirm", dependencies=[Depends(browser_origin())])
async def reset_confirm(body: ResetConfirm, svc: Svc) -> dict[str, str]:
    now = svc.clock.now()
    async with scoped(svc.sessions) as db:
        user_id = await _consume_email_token(db, svc, body.token, "reset_password")
        enc: bytes = (
            await db.execute(select(users.c.email_encrypted).where(users.c.id == user_id))
        ).scalar_one()
        email = svc.encryptor.decrypt(enc, aad=email_aad(user_id)).decode()
        _policy(svc, body.password, email)
        await db.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(password_hash=svc.hasher.hash(body.password), updated_at=now)
        )
        await db.execute(
            update(sessions)
            .where(and_(sessions.c.user_id == user_id, sessions.c.revoked_at.is_(None)))
            .values(revoked_at=now)
        )
    await svc.email.send(email, Template.PASSWORD_CHANGED, {})
    return {"status": "password_changed"}
