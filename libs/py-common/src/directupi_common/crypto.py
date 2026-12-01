"""Field-level encryption for sensitive columns (docs/06 §3.3): AES-256-GCM, bound to the row by
AAD.

Blob layout: version (1 byte) | key-id length (1) | key id | nonce (12) | ciphertext+tag. Keys come
from `StrongSecret`s and are stretched with HKDF; several key ids may be configured so old rows stay
readable while new rows use `current` (rotate by re-encrypting rows where `needs_rotation` is true).

Before live launch this sits behind a KMS-backed key provider (docs/06 §3.3, M6/M7); the interface
stays the same. `aad` must name the table, column and row (e.g. "users.email:usr_…") so a ciphertext
copied to another row or column fails to decrypt.
"""

import os
import re
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from directupi_common.settings import check_secret_strength

VERSION = 1
_NONCE = 12
_KID_RE = re.compile(r"[A-Za-z0-9_-]{1,32}", re.ASCII)


class CryptoError(Exception):
    """Decryption failed. Deliberately says nothing about why."""


def _derive(secret: SecretStr) -> bytes:
    check_secret_strength(secret)
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"directupi-field-encryption-v1"
    ).derive(secret.get_secret_value().encode())


class FieldEncryptor:
    def __init__(self, keys: Mapping[str, SecretStr], *, current: str) -> None:
        for kid in keys:
            if not _KID_RE.fullmatch(kid):
                raise ValueError(f"invalid key id {kid!r}")
        if current not in keys:
            raise ValueError("current key id is not among the configured keys")
        self._keys = {kid: AESGCM(_derive(secret)) for kid, secret in keys.items()}
        self._current = current

    def _header(self, kid: str) -> bytes:
        raw = kid.encode()
        return bytes([VERSION, len(raw)]) + raw

    def encrypt(self, plaintext: bytes, *, aad: str) -> bytes:
        header = self._header(self._current)
        nonce = os.urandom(_NONCE)
        sealed = self._keys[self._current].encrypt(nonce, plaintext, header + aad.encode())
        return header + nonce + sealed

    def _parse(self, blob: bytes) -> tuple[str, bytes, bytes, bytes]:
        if len(blob) < 2 or blob[0] != VERSION:  # noqa: PLR2004
            raise CryptoError("cannot decrypt")
        end = 2 + blob[1]
        if len(blob) < end + _NONCE + 16:
            raise CryptoError("cannot decrypt")
        kid = blob[2:end].decode("ascii", errors="replace")
        return kid, blob[:end], blob[end : end + _NONCE], blob[end + _NONCE :]

    def decrypt(self, blob: bytes, *, aad: str) -> bytes:
        kid, header, nonce, sealed = self._parse(blob)
        key = self._keys.get(kid)
        if key is None:
            raise CryptoError("cannot decrypt")
        try:
            return key.decrypt(nonce, sealed, header + aad.encode())
        except InvalidTag:
            raise CryptoError("cannot decrypt") from None

    def needs_rotation(self, blob: bytes) -> bool:
        return self._parse(blob)[0] != self._current
