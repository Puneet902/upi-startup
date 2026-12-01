"""Second factors: TOTP (replay-protected), single-use recovery codes, WebAuthn (clone-detected)."""

import base64
import secrets
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import passkeys, totp
from app.domain import security as sec
from app.repo.tables import recovery_codes, totp_secrets, webauthn_credentials
from app.services import Services

RECOVERY_CODE_COUNT = 10
Method = Literal["totp", "recovery", "webauthn"]


class FactorProof(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: Method
    code: str | None = Field(default=None, max_length=32)
    credential: dict[str, Any] | None = None


def totp_aad(user_id: str) -> str:
    return f"totp_secrets.secret:{user_id}"


def _normalise_recovery(code: str) -> str:
    return code.strip().replace("-", "").replace(" ", "").lower()


def _recovery_hash(svc: Services, code: str) -> str:
    return sec.lookup_hash(svc.lookup_pepper, f"recovery:{_normalise_recovery(code)}")


async def new_recovery_codes(db: AsyncSession, svc: Services, user_id: str) -> list[str]:
    """Replace all recovery codes. Each is 10 base32 chars (50 bits), shown once, stored as a keyed
    hash."""
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = base64.b32encode(secrets.token_bytes(10)).decode()[:10].lower()
        codes.append(f"{raw[:5]}-{raw[5:]}")
    await db.execute(delete(recovery_codes).where(recovery_codes.c.user_id == user_id))
    await db.execute(
        insert(recovery_codes),
        [{"user_id": user_id, "code_hash": _recovery_hash(svc, c)} for c in codes],
    )
    return codes


async def factor_summary(db: AsyncSession, user_id: str) -> dict[str, Any]:
    has_totp = (
        await db.execute(select(totp_secrets.c.user_id).where(totp_secrets.c.user_id == user_id))
    ).first() is not None
    creds = (
        await db.execute(
            select(webauthn_credentials.c.id, webauthn_credentials.c.name).where(
                webauthn_credentials.c.user_id == user_id
            )
        )
    ).all()
    remaining = len(
        (
            await db.execute(
                select(recovery_codes.c.code_hash).where(
                    recovery_codes.c.user_id == user_id, recovery_codes.c.used_at.is_(None)
                )
            )
        ).all()
    )
    return {
        "totp": has_totp,
        "passkeys": [{"id": c.id, "name": c.name} for c in creds],
        "recovery_codes_remaining": remaining,
    }


async def passkey_ids(db: AsyncSession, user_id: str) -> list[str]:
    rows = await db.execute(
        select(webauthn_credentials.c.id).where(webauthn_credentials.c.user_id == user_id)
    )
    return list(rows.scalars())


async def verify_factor(  # noqa: PLR0911 - one early exit per failure
    db: AsyncSession,
    svc: Services,
    user_id: str,
    proof: FactorProof,
    *,
    webauthn_challenge: bytes | None,
) -> bool:
    now = svc.clock.now()
    if proof.method == "totp":
        row = (
            await db.execute(
                select(totp_secrets).where(totp_secrets.c.user_id == user_id).with_for_update()
            )
        ).first()
        if row is None or proof.code is None:
            return False
        secret = svc.encryptor.decrypt(row.secret_encrypted, aad=totp_aad(user_id)).decode()
        step = totp.verify(secret, proof.code, now, last_used_step=row.last_used_step)
        if step is None:
            return False
        await db.execute(
            update(totp_secrets)
            .where(totp_secrets.c.user_id == user_id)
            .values(last_used_step=step)
        )
        return True

    if proof.method == "recovery":
        if proof.code is None:
            return False
        used = await db.execute(
            update(recovery_codes)
            .where(
                recovery_codes.c.user_id == user_id,
                recovery_codes.c.code_hash == _recovery_hash(svc, proof.code),
                recovery_codes.c.used_at.is_(None),
            )
            .values(used_at=now)
            .returning(recovery_codes.c.code_hash)
        )
        return used.first() is not None

    if proof.credential is None or webauthn_challenge is None:
        return False
    cred_id = passkeys.credential_id_of(proof.credential)
    row = (
        await db.execute(
            select(webauthn_credentials)
            .where(webauthn_credentials.c.id == cred_id, webauthn_credentials.c.user_id == user_id)
            .with_for_update()
        )
    ).first()
    if row is None:
        return False
    try:
        new_count = passkeys.verify_authentication(
            proof.credential,
            challenge=webauthn_challenge,
            rp_id=svc.webauthn_rp_id,
            origin=svc.dashboard_origin,
            public_key=row.public_key,
            sign_count=row.sign_count,
        )
    except passkeys.PasskeyError:
        return False
    await db.execute(
        update(webauthn_credentials)
        .where(webauthn_credentials.c.id == row.id)
        .values(sign_count=new_count, last_used_at=now)
    )
    return True
