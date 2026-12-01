"""Internal-JWT signing keys (identity spec §2): Ed25519, private keys stored encrypted, the newest
key signs, the two newest are published in the JWKS, rotation every 30 days (run `python -m
app.workers.rotate_keys`)."""

import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repo.tables import jwks_keys
from directupi_common.auth import InternalJwtSigner, InternalJwtVerifier, jwk_from_public_key
from directupi_common.clock import Clock
from directupi_common.crypto import FieldEncryptor
from directupi_common.db import worker_session

ROTATE_AFTER = timedelta(days=30)
PUBLISHED = 2


def _aad(kid: str) -> str:
    return f"jwks_keys.private_key:{kid}"


@dataclass
class KeyRing:
    signer: InternalJwtSigner
    public: dict[str, Ed25519PublicKey]

    def jwks(self) -> dict[str, Any]:
        return {"keys": [jwk_from_public_key(kid, key) for kid, key in sorted(self.public.items())]}


class SigningKeys:
    def __init__(
        self, factory: async_sessionmaker[AsyncSession], encryptor: FieldEncryptor, clock: Clock
    ) -> None:
        self._factory, self._enc, self._clock = factory, encryptor, clock
        self.ring: KeyRing | None = None

    async def _create(self, session: AsyncSession) -> None:
        key = Ed25519PrivateKey.generate()
        kid = f"jwt-{self._clock.now():%Y%m%d}-{secrets.token_hex(3)}"
        raw = key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        await session.execute(
            insert(jwks_keys).values(
                kid=kid,
                private_key_encrypted=self._enc.encrypt(raw, aad=_aad(kid)),
                public_jwk=jwk_from_public_key(kid, key.public_key()),
                created_at=self._clock.now(),
            )
        )

    async def rotate_if_due(self) -> bool:
        """Create a new signing key when the newest is older than 30 days; retire all but the newest
        two. Concurrent callers are serialised by a transaction-level advisory lock."""
        async with worker_session(self._factory) as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('identity.jwks'))"))
            rows = (
                await session.execute(
                    select(jwks_keys.c.kid, jwks_keys.c.created_at)
                    .where(jwks_keys.c.retired_at.is_(None))
                    .order_by(jwks_keys.c.created_at.desc())
                )
            ).all()
            rotated = not rows or self._clock.now() - rows[0].created_at >= ROTATE_AFTER
            if rotated:
                await self._create(session)
            keep = PUBLISHED - 1 if rotated else PUBLISHED
            for row in rows[keep:]:
                await session.execute(
                    update(jwks_keys)
                    .where(jwks_keys.c.kid == row.kid)
                    .values(retired_at=self._clock.now())
                )
        return rotated

    async def load(self) -> KeyRing:
        async with worker_session(self._factory) as session:
            rows = (
                await session.execute(
                    select(jwks_keys.c.kid, jwks_keys.c.private_key_encrypted)
                    .where(jwks_keys.c.retired_at.is_(None))
                    .order_by(jwks_keys.c.created_at.desc())
                    .limit(PUBLISHED)
                )
            ).all()
        if not rows:
            raise RuntimeError("no signing key: run rotate_if_due() first")
        public: dict[str, Ed25519PublicKey] = {}
        signer: InternalJwtSigner | None = None
        for row in rows:
            raw = self._enc.decrypt(row.private_key_encrypted, aad=_aad(row.kid))
            key = Ed25519PrivateKey.from_private_bytes(raw)
            public[row.kid] = key.public_key()
            if signer is None:
                signer = InternalJwtSigner(key, kid=row.kid, clock=self._clock)
        if signer is None:  # rows is non-empty, so this cannot happen
            raise RuntimeError("no signing key loaded")
        self.ring = KeyRing(signer, public)
        return self.ring

    def verifier(self, audience: str) -> InternalJwtVerifier:
        if self.ring is None:
            raise RuntimeError("signing keys not loaded")
        return InternalJwtVerifier(self.ring.public, audience=audience, clock=self._clock)
