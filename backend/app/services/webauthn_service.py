from __future__ import annotations

import base64
import json
import secrets
from typing import Any

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
    WebAuthnException,
)
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.core.config import settings
from app.models.security import UserPasskey
from app.models.user import User

_ALLOWED_TRANSPORTS = {member.value: member for member in AuthenticatorTransport}


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    cleaned = (value or "").strip()
    padding = "=" * (-len(cleaned) % 4)
    return base64.urlsafe_b64decode((cleaned + padding).encode("ascii"))


def generate_challenge_bytes(length: int = 32) -> bytes:
    return secrets.token_bytes(length)


def sanitize_device_label(label: str | None) -> str:
    clean = " ".join(str(label or "").replace("\x00", " ").split()).strip()
    return (clean or "My passkey device")[:120]


def _credential_descriptors(passkeys: list[UserPasskey]) -> list[PublicKeyCredentialDescriptor]:
    descriptors: list[PublicKeyCredentialDescriptor] = []
    for item in passkeys:
        if item.revoked_at is not None:
            continue
        try:
            cred_bytes = b64url_decode(item.credential_id)
        except (ValueError, TypeError):
            continue
        transports = None
        if isinstance(item.transports, list):
            parsed = [
                _ALLOWED_TRANSPORTS[str(t).lower()]
                for t in item.transports
                if str(t).lower() in _ALLOWED_TRANSPORTS
            ]
            transports = parsed or None
        descriptors.append(PublicKeyCredentialDescriptor(id=cred_bytes, transports=transports))
    return descriptors


def transports_from_credential(credential: dict[str, Any]) -> list[str] | None:
    response = credential.get("response") if isinstance(credential, dict) else None
    raw_transports = None
    if isinstance(response, dict) and isinstance(response.get("transports"), list):
        raw_transports = response["transports"]
    elif isinstance(credential.get("transports"), list):
        raw_transports = credential["transports"]
    if not raw_transports:
        return None
    cleaned = [str(t).lower()[:32] for t in raw_transports if str(t).lower() in _ALLOWED_TRANSPORTS]
    return cleaned or None


def extract_challenge_from_credential(credential: dict[str, Any]) -> str:
    if not isinstance(credential, dict):
        raise ValueError("Invalid WebAuthn credential payload.")
    response = credential.get("response")
    if not isinstance(response, dict):
        raise ValueError("Missing WebAuthn credential response.")
    client_data_b64 = response.get("clientDataJSON")
    if not isinstance(client_data_b64, str) or not client_data_b64:
        raise ValueError("Missing clientDataJSON in WebAuthn response.")
    raw_client_data = b64url_decode(client_data_b64)
    client_data = json.loads(raw_client_data.decode("utf-8"))
    challenge = client_data.get("challenge")
    if not isinstance(challenge, str) or not challenge:
        raise ValueError("Missing challenge in clientDataJSON.")
    return challenge


def extract_credential_id(credential: dict[str, Any]) -> str:
    if not isinstance(credential, dict):
        raise ValueError("Invalid WebAuthn credential payload.")
    raw_id = credential.get("rawId") or credential.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError("Missing credential identifier.")
    # Normalize to unpadded base64url
    return b64url_encode(b64url_decode(raw_id))


def build_registration_options(
    *,
    user: User,
    existing_passkeys: list[UserPasskey],
    challenge_bytes: bytes,
) -> dict[str, Any]:
    options = generate_registration_options(
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        user_id=f"cv-user-{user.id}".encode("utf-8"),
        user_name=user.email,
        user_display_name=user.full_name,
        challenge=challenge_bytes,
        timeout=60_000,
        attestation=AttestationConveyancePreference.NONE,
        exclude_credentials=_credential_descriptors(existing_passkeys),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    return json.loads(options_to_json(options))


def build_authentication_options(
    *,
    allow_passkeys: list[UserPasskey],
    challenge_bytes: bytes,
) -> dict[str, Any]:
    options = generate_authentication_options(
        rp_id=settings.webauthn_rp_id,
        challenge=challenge_bytes,
        timeout=60_000,
        allow_credentials=_credential_descriptors(allow_passkeys) if allow_passkeys else None,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    return json.loads(options_to_json(options))


def verify_registration(
    *,
    credential: dict[str, Any],
    expected_challenge_bytes: bytes,
) -> Any:
    return verify_registration_response(
        credential=credential,
        expected_challenge=expected_challenge_bytes,
        expected_origin=settings.webauthn_origins,
        expected_rp_id=settings.webauthn_rp_id,
        require_user_presence=True,
        require_user_verification=False,
    )


def verify_authentication(
    *,
    credential: dict[str, Any],
    expected_challenge_bytes: bytes,
    credential_public_key_bytes: bytes,
    current_sign_count: int,
) -> Any:
    return verify_authentication_response(
        credential=credential,
        expected_challenge=expected_challenge_bytes,
        expected_rp_id=settings.webauthn_rp_id,
        expected_origin=settings.webauthn_origins,
        credential_public_key=credential_public_key_bytes,
        credential_current_sign_count=current_sign_count,
        require_user_verification=False,
    )


__all__ = [
    "InvalidAuthenticationResponse",
    "InvalidRegistrationResponse",
    "WebAuthnException",
    "b64url_decode",
    "b64url_encode",
    "build_authentication_options",
    "build_registration_options",
    "extract_challenge_from_credential",
    "extract_credential_id",
    "generate_challenge_bytes",
    "sanitize_device_label",
    "transports_from_credential",
    "verify_authentication",
    "verify_registration",
]
