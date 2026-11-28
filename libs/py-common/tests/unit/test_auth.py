import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key

from directupi_common.auth import (
    AuthError,
    InternalJwtSigner,
    InternalJwtVerifier,
    jwk_from_public_key,
    keys_from_jwks,
)
from directupi_common.clock import FakeClock

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
MER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(T0)


@pytest.fixture
def key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


@pytest.fixture
def signer(key: Ed25519PrivateKey, clock: FakeClock) -> InternalJwtSigner:
    return InternalJwtSigner(key, kid="k1", clock=clock)


@pytest.fixture
def verifier(key: Ed25519PrivateKey, clock: FakeClock) -> InternalJwtVerifier:
    return InternalJwtVerifier({"k1": key.public_key()}, audience="order-service", clock=clock)


def _mint(signer: InternalJwtSigner, **kw: object) -> str:
    args: dict[str, object] = {
        "sub": "key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
        "merchant_id": MER,
        "livemode": False,
        "actor_type": "api_key",
        "scopes": ["orders:write"],
        "audience": "order-service",
    }
    args.update(kw)
    return signer.mint(**args)  # type: ignore[arg-type]


def _b64(data: dict[str, object]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def test_valid_token(signer: InternalJwtSigner, verifier: InternalJwtVerifier) -> None:
    claims = verifier.verify(_mint(signer))
    assert claims.merchant_id == MER
    assert claims.livemode is False
    assert claims.scopes == ["orders:write"]
    assert claims.aud == "order-service"
    assert claims.exp - claims.iat == 300
    assert claims.jti


def test_jti_unique(signer: InternalJwtSigner, verifier: InternalJwtVerifier) -> None:
    assert verifier.verify(_mint(signer)).jti != verifier.verify(_mint(signer)).jti


def test_expired(
    signer: InternalJwtSigner, verifier: InternalJwtVerifier, clock: FakeClock
) -> None:
    token = _mint(signer)
    clock.advance(minutes=5, seconds=6)  # past exp + 5 s leeway
    with pytest.raises(AuthError, match="expired"):
        verifier.verify(token)


def test_within_leeway(
    signer: InternalJwtSigner, verifier: InternalJwtVerifier, clock: FakeClock
) -> None:
    token = _mint(signer)
    clock.advance(minutes=5, seconds=4)
    assert verifier.verify(token)


def test_issued_in_future(key: Ed25519PrivateKey, verifier: InternalJwtVerifier) -> None:
    future = InternalJwtSigner(key, kid="k1", clock=FakeClock(T0 + timedelta(minutes=1)))
    with pytest.raises(AuthError, match="future"):
        verifier.verify(_mint(future))


def test_wrong_audience(signer: InternalJwtSigner, verifier: InternalJwtVerifier) -> None:
    with pytest.raises(AuthError):
        verifier.verify(_mint(signer, audience="ledger-service"))


def test_ttl_longer_than_policy(
    key: Ed25519PrivateKey, clock: FakeClock, verifier: InternalJwtVerifier
) -> None:
    long_lived = InternalJwtSigner(key, kid="k1", clock=clock, ttl=timedelta(hours=1))
    with pytest.raises(AuthError, match="lifetime"):
        verifier.verify(_mint(long_lived))


def test_unknown_kid(
    key: Ed25519PrivateKey, clock: FakeClock, verifier: InternalJwtVerifier
) -> None:
    other = InternalJwtSigner(key, kid="k9", clock=clock)
    with pytest.raises(AuthError, match="kid"):
        verifier.verify(_mint(other))


def test_signed_by_other_key(clock: FakeClock, verifier: InternalJwtVerifier) -> None:
    attacker = InternalJwtSigner(Ed25519PrivateKey.generate(), kid="k1", clock=clock)
    with pytest.raises(AuthError):
        verifier.verify(_mint(attacker))


def test_alg_none_rejected(signer: InternalJwtSigner, verifier: InternalJwtVerifier) -> None:
    real = jwt.decode(_mint(signer), options={"verify_signature": False})
    token = _b64({"alg": "none", "typ": "JWT", "kid": "k1"}) + "." + _b64(real) + "."
    with pytest.raises(AuthError, match="alg"):
        verifier.verify(token)


def test_hs256_confusion_with_public_key(
    key: Ed25519PrivateKey, signer: InternalJwtSigner, verifier: InternalJwtVerifier
) -> None:
    real = jwt.decode(_mint(signer), options={"verify_signature": False})
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    forged = jwt.encode(real, pub, algorithm="HS256", headers={"kid": "k1"})
    with pytest.raises(AuthError, match="alg"):
        verifier.verify(forged)


def test_tampered_payload(signer: InternalJwtSigner, verifier: InternalJwtVerifier) -> None:
    header, _, sig = _mint(signer).split(".")
    real = jwt.decode(_mint(signer), options={"verify_signature": False})
    real["merchant_id"] = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T9"
    with pytest.raises(AuthError):
        verifier.verify(f"{header}.{_b64(real)}.{sig}")


@pytest.mark.parametrize("token", ["", "not-a-jwt", "a.b.c", "a.b"])
def test_malformed(verifier: InternalJwtVerifier, token: str) -> None:
    with pytest.raises(AuthError):
        verifier.verify(token)


def test_bad_claims_rejected(key: Ed25519PrivateKey, verifier: InternalJwtVerifier) -> None:
    now = int(T0.timestamp())
    base = {
        "sub": "key_x",
        "merchant_id": MER,
        "livemode": False,
        "actor_type": "api_key",
        "scopes": [],
        "aud": "order-service",
        "jti": "j",
        "iat": now,
        "exp": now + 300,
        "iss": "identity-service",
    }
    for bad in (
        {"livemode": "false"},
        {"merchant_id": "not-a-merchant"},
        {"actor_type": "admin"},
        {"iss": "someone-else"},
        {"extra": 1},
    ):
        token = jwt.encode({**base, **bad}, key, algorithm="EdDSA", headers={"kid": "k1"})
        with pytest.raises(AuthError):
            verifier.verify(token)
    missing = {k: v for k, v in base.items() if k != "jti"}
    with pytest.raises(AuthError):
        verifier.verify(jwt.encode(missing, key, algorithm="EdDSA", headers={"kid": "k1"}))


def test_jwks_round_trip(
    key: Ed25519PrivateKey, signer: InternalJwtSigner, clock: FakeClock
) -> None:
    jwks = {"keys": [jwk_from_public_key("k1", key.public_key())]}
    assert jwks["keys"][0]["kty"] == "OKP"
    assert "d" not in jwks["keys"][0]
    verifier = InternalJwtVerifier(keys_from_jwks(jwks), audience="order-service", clock=clock)
    assert verifier.verify(_mint(signer)).sub.startswith("key_")
    assert signer.public_jwk() == jwks["keys"][0]


@pytest.mark.parametrize(
    "jwk",
    [
        {"kty": "RSA", "kid": "r1", "n": "x", "e": "AQAB"},
        {"kty": "OKP", "crv": "X25519", "kid": "x1", "x": "AAAA"},
        {"kty": "OKP", "crv": "Ed25519", "x": "AAAA"},
        {"kty": "OKP", "crv": "Ed25519", "kid": "bad", "x": "!!"},
    ],
)
def test_jwks_rejects_non_ed25519(jwk: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="JWK"):
        keys_from_jwks({"keys": [jwk]})


def test_rsa_key_cannot_be_used_as_verifier_key(clock: FakeClock) -> None:
    rsa = generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(TypeError):
        InternalJwtVerifier({"r": rsa.public_key()}, audience="x", clock=clock)  # type: ignore[dict-item]
