import base64

import pytest
from pydantic import SecretStr

from directupi_common.crypto import CryptoError, FieldEncryptor

KEY_A = SecretStr("q7Vx2pLr9Kd4Nw8Zs1Hf6Tj3Bm5Yc0Ge")  # test-only
KEY_B = SecretStr("Zr8Kq1Wm4Xt7Lp2Vn9Hc5Fj3Bd6Gs0Ya")  # test-only


def test_round_trip_and_randomised() -> None:
    enc = FieldEncryptor({"k1": KEY_A}, current="k1")
    a = enc.encrypt(b"secret", aad="users.email:usr_1")
    b = enc.encrypt(b"secret", aad="users.email:usr_1")
    assert a != b  # random nonce
    assert enc.decrypt(a, aad="users.email:usr_1") == b"secret"
    assert b"secret" not in a


def test_aad_binds_ciphertext_to_its_row() -> None:
    enc = FieldEncryptor({"k1": KEY_A}, current="k1")
    blob = enc.encrypt(b"secret", aad="users.email:usr_1")
    with pytest.raises(CryptoError):
        enc.decrypt(blob, aad="users.email:usr_2")


def test_tamper_detected() -> None:
    enc = FieldEncryptor({"k1": KEY_A}, current="k1")
    blob = bytearray(enc.encrypt(b"secret", aad="x"))
    blob[-1] ^= 1
    with pytest.raises(CryptoError):
        enc.decrypt(bytes(blob), aad="x")


def test_key_rotation_reads_old_writes_new() -> None:
    old = FieldEncryptor({"k1": KEY_A}, current="k1")
    blob = old.encrypt(b"v", aad="x")
    new = FieldEncryptor({"k1": KEY_A, "k2": KEY_B}, current="k2")
    assert new.decrypt(blob, aad="x") == b"v"
    assert new.needs_rotation(blob)
    assert not new.needs_rotation(new.encrypt(b"v", aad="x"))


@pytest.mark.parametrize("blob", [b"", b"\x01", b"\x09k1:abc", base64.b64encode(b"junk")])
def test_malformed_and_unknown_key(blob: bytes) -> None:
    with pytest.raises(CryptoError):
        FieldEncryptor({"k1": KEY_A}, current="k1").decrypt(blob, aad="x")


def test_unknown_key_id_rejected() -> None:
    blob = FieldEncryptor({"k9": KEY_B}, current="k9").encrypt(b"v", aad="x")
    with pytest.raises(CryptoError):
        FieldEncryptor({"k1": KEY_A}, current="k1").decrypt(blob, aad="x")


def test_config_errors() -> None:
    with pytest.raises(ValueError, match="current"):
        FieldEncryptor({"k1": KEY_A}, current="k2")
    with pytest.raises(ValueError, match="key id"):
        FieldEncryptor({"bad:id": KEY_A}, current="bad:id")


def test_error_never_contains_plaintext_or_key() -> None:
    enc = FieldEncryptor({"k1": KEY_A}, current="k1")
    blob = enc.encrypt(b"top-secret-value", aad="x")
    with pytest.raises(CryptoError) as exc:
        enc.decrypt(blob, aad="y")
    assert "top-secret" not in str(exc.value)
    assert KEY_A.get_secret_value() not in str(exc.value)
