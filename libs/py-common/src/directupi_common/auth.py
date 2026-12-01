"""Internal JWTs (identity-service spec §3, docs/01 §4): EdDSA (Ed25519) only, 5-minute lifetime,
audience = the target service. Services verify every call; headers alone are never trusted.

Only `EdDSA` is accepted, so `alg: none` and HS256-with-the-public-key confusion are rejected before
any signature check. Expiry is checked against the injected `Clock` so tests are deterministic.
"""

import base64
import binascii
import secrets
from collections.abc import Mapping
from datetime import timedelta
from typing import Annotated, Any, Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from directupi_common.clock import Clock, SystemClock
from directupi_common.ids import is_valid_id

ISSUER = "identity-service"
ALGORITHM = "EdDSA"
MAX_TTL = timedelta(minutes=5)
DEFAULT_LEEWAY = timedelta(seconds=5)
_REQUIRED = ["sub", "aud", "jti", "iat", "exp", "iss"]
ActorType = Literal["api_key", "user", "service"]
# Dashboard roles (identity-service spec §2); permissions per role are in docs/02-services/identity-
# service.md.
Role = Literal["owner", "admin", "developer", "finance", "viewer"]


class AuthError(Exception):
    """Token rejected. The message is for logs only; callers return a generic 401."""


def _merchant(value: str) -> str:
    if not is_valid_id(value, "mer"):
        raise ValueError("merchant_id must be a mer_ ID")
    return value


class InternalClaims(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    sub: Annotated[str, Field(min_length=1, max_length=64)]
    merchant_id: Annotated[str, AfterValidator(_merchant)] | None
    livemode: bool
    actor_type: ActorType
    scopes: list[str]
    aud: str
    jti: Annotated[str, Field(min_length=1, max_length=64)]
    iat: int
    exp: int
    iss: Literal["identity-service"]
    # Only for actor_type "user": the member's role and when they last completed 2FA (unix seconds).
    role: Role | None = None
    mfa_at: int | None = None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwk_from_public_key(kid: str, key: Ed25519PublicKey) -> dict[str, str]:
    raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "x": _b64url(raw),
        "kid": kid,
        "use": "sig",
        "alg": ALGORITHM,
    }


def keys_from_jwks(jwks: Mapping[str, Any]) -> dict[str, Ed25519PublicKey]:
    """Parse identity-service's `/.well-known/jwks.json`. Anything but an Ed25519 OKP key is an
    error."""
    keys: dict[str, Ed25519PublicKey] = {}
    for jwk in jwks.get("keys", []):
        kid = jwk.get("kid")
        if (
            jwk.get("kty") != "OKP"
            or jwk.get("crv") != "Ed25519"
            or not isinstance(kid, str)
            or not kid
        ):
            raise ValueError("invalid JWK: only Ed25519 OKP keys with a kid are accepted")
        try:
            raw = base64.urlsafe_b64decode(str(jwk.get("x", "")) + "==")
        except (binascii.Error, ValueError):
            raise ValueError("invalid JWK: x is not base64url") from None
        if len(raw) != 32:  # noqa: PLR2004 - Ed25519 public keys are 32 bytes
            raise ValueError("invalid JWK: x must be 32 bytes")
        keys[kid] = Ed25519PublicKey.from_public_bytes(raw)
    return keys


class InternalJwtSigner:
    """Used by identity-service to mint tokens (and by tests)."""

    def __init__(
        self,
        private_key: Ed25519PrivateKey,
        *,
        kid: str,
        clock: Clock | None = None,
        ttl: timedelta = MAX_TTL,
    ) -> None:
        self._key = private_key
        self._kid = kid
        self._clock = clock or SystemClock()
        self._ttl = ttl

    def public_jwk(self) -> dict[str, str]:
        return jwk_from_public_key(self._kid, self._key.public_key())

    def mint(
        self,
        *,
        sub: str,
        merchant_id: str | None,
        livemode: bool,
        actor_type: ActorType,
        scopes: list[str],
        audience: str,
        role: Role | None = None,
        mfa_at: int | None = None,
    ) -> str:
        iat = int(self._clock.now().timestamp())
        payload = {
            "sub": sub,
            "merchant_id": merchant_id,
            "livemode": livemode,
            "actor_type": actor_type,
            "scopes": scopes,
            "aud": audience,
            "jti": secrets.token_urlsafe(16),
            "iat": iat,
            "exp": iat + int(self._ttl.total_seconds()),
            "iss": ISSUER,
        }
        if role is not None:
            payload["role"] = role
        if mfa_at is not None:
            payload["mfa_at"] = mfa_at
        return jwt.encode(payload, self._key, algorithm=ALGORITHM, headers={"kid": self._kid})


class InternalJwtVerifier:
    def __init__(
        self,
        keys: Mapping[str, Ed25519PublicKey],
        *,
        audience: str,
        clock: Clock | None = None,
        leeway: timedelta = DEFAULT_LEEWAY,
        max_ttl: timedelta = MAX_TTL,
    ) -> None:
        for key in keys.values():
            if not isinstance(key, Ed25519PublicKey):
                raise TypeError("internal JWT keys must be Ed25519 public keys")
        self._keys = dict(keys)
        self._audience = audience
        self._clock = clock or SystemClock()
        self._leeway = int(leeway.total_seconds())
        self._max_ttl = int(max_ttl.total_seconds())

    @property
    def clock(self) -> Clock:
        return self._clock

    def verify(self, token: str) -> InternalClaims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthError("malformed token") from None
        if header.get("alg") != ALGORITHM:
            raise AuthError("alg not allowed")
        kid = header.get("kid")
        key = self._keys.get(kid) if isinstance(kid, str) else None
        if key is None:
            raise AuthError("unknown kid")
        try:
            payload = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                audience=self._audience,
                issuer=ISSUER,
                options={
                    "verify_exp": False,  # checked below against the injected clock
                    "verify_iat": False,
                    "verify_nbf": False,
                    "require": _REQUIRED,
                },
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {type(exc).__name__}") from None
        try:
            claims = InternalClaims.model_validate(payload)
        except ValidationError:
            raise AuthError("invalid claims") from None
        now = int(self._clock.now().timestamp())
        if claims.exp + self._leeway < now:
            raise AuthError("token expired")
        if claims.iat - self._leeway > now:
            raise AuthError("token issued in the future")
        if not 0 < claims.exp - claims.iat <= self._max_ttl:
            raise AuthError("token lifetime exceeds policy")
        return claims
