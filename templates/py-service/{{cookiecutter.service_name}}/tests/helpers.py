"""Test-only helpers: a throwaway signing key and settings. Nothing here is a real credential."""

import json
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from app.settings import SERVICE_NAME, Settings
from directupi_common.auth import InternalJwtSigner

SIGNING_KEY = Ed25519PrivateKey.generate()  # generated per test run
SIGNER = InternalJwtSigner(SIGNING_KEY, kid="test")
JWKS = json.dumps({"keys": [SIGNER.public_jwk()]})


def make_settings(database_url: str) -> Settings:
    return Settings(
        service_name=SERVICE_NAME,
        environment="test",
        database_url=SecretStr(database_url),
        internal_jwks=SecretStr(JWKS),
    )


def auth(
    merchant_id: str | None, *, livemode: bool = False, scopes: list[str] | None = None
) -> dict[str, str]:
    token = SIGNER.mint(
        sub="key_test",
        merchant_id=merchant_id,
        livemode=livemode,
        actor_type="api_key",
        scopes=scopes if scopes is not None else ["notes:write", "notes:read"],
        audience=SERVICE_NAME,
    )
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": secrets.token_hex(8)}
