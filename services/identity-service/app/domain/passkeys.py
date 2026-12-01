"""WebAuthn ceremonies (identity spec §3: "WebAuthn preferred"), wrapping py_webauthn.

User verification is required (biometric/PIN on the authenticator). A credential whose signature
counter goes backwards is treated as cloned and refused.
"""

import json
from dataclasses import dataclass
from typing import Any

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

RP_NAME = "DirectUPI"


class PasskeyError(Exception):
    """The ceremony failed. Never shown to the user in detail."""


@dataclass(frozen=True)
class NewCredential:
    credential_id: str  # base64url
    public_key: bytes
    sign_count: int


def registration_options(
    *, rp_id: str, user_id: str, user_name: str, existing: list[str]
) -> tuple[dict[str, Any], bytes]:
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_id=user_id.encode(),
        user_name=user_name,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(c)) for c in existing
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    parsed: dict[str, Any] = json.loads(options_to_json(options))
    return parsed, options.challenge


def verify_registration(
    credential: dict[str, Any], *, challenge: bytes, rp_id: str, origin: str
) -> NewCredential:
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
        )
    except Exception as exc:  # attacker-controlled input: any parse/verify failure is a rejection
        raise PasskeyError(type(exc).__name__) from None
    return NewCredential(
        bytes_to_base64url(verified.credential_id),
        verified.credential_public_key,
        verified.sign_count,
    )


def authentication_options(
    *, rp_id: str, credential_ids: list[str]
) -> tuple[dict[str, Any], bytes]:
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(c)) for c in credential_ids
        ],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    parsed: dict[str, Any] = json.loads(options_to_json(options))
    return parsed, options.challenge


def verify_authentication(
    credential: dict[str, Any],
    *,
    challenge: bytes,
    rp_id: str,
    origin: str,
    public_key: bytes,
    sign_count: int,
) -> int:
    """New signature counter on success."""
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=public_key,
            credential_current_sign_count=sign_count,
            require_user_verification=True,
        )
    except Exception as exc:  # attacker-controlled input: any parse/verify failure is a rejection
        raise PasskeyError(type(exc).__name__) from None
    return verified.new_sign_count


def credential_id_of(credential: dict[str, Any]) -> str | None:
    value = credential.get("id")
    return value if isinstance(value, str) and 0 < len(value) <= 1024 else None  # noqa: PLR2004
