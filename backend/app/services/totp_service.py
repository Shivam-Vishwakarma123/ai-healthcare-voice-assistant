from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

_TOTP_DIGITS = 6
_TOTP_PERIOD = 30
_TOTP_ISSUER = "CareVoice Health"
_BACKUP_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # Unambiguous chars (no 0/O/1/I)
_BACKUP_CODE_COUNT = 8


def _fernet() -> Fernet:
    key_material = hashlib.sha256(f"carevoice-totp:{settings.jwt_secret_key}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key_material))


def encrypt_totp_secret(secret_base32: str) -> str:
    cleaned = (secret_base32 or "").strip().upper()
    return _fernet().encrypt(cleaned.encode("utf-8")).decode("ascii")


def decrypt_totp_secret(encrypted_value: str) -> str:
    try:
        return _fernet().decrypt(encrypted_value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise ValueError("Stored TOTP secret could not be decrypted.") from exc


def generate_totp_secret() -> str:
    # 160-bit RFC 4226 / RFC 6238 recommended secret size
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def build_otpauth_uri(secret_base32: str, account_email: str, issuer: str = _TOTP_ISSUER) -> str:
    label = quote(f"{issuer}:{account_email}", safe=":")
    return (
        f"otpauth://totp/{label}"
        f"?secret={quote(secret_base32)}"
        f"&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={_TOTP_DIGITS}&period={_TOTP_PERIOD}"
    )


def _decode_base32(secret_base32: str) -> bytes:
    cleaned = "".join((secret_base32 or "").split()).upper()
    padding = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def compute_totp(secret_base32: str, step: int) -> str:
    key = _decode_base32(secret_base32)
    counter = struct.pack(">Q", step)
    digest = hmac.new(key, counter, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**_TOTP_DIGITS)
    return str(code_int).zfill(_TOTP_DIGITS)


def verify_totp_code(
    secret_base32: str,
    code: str,
    *,
    last_used_step: int | None = None,
    window: int = 1,
    at_time: float | None = None,
) -> int | None:
    """Verifies a 6-digit RFC 6238 TOTP code with clock-skew window and replay protection.

    Returns the matched 30-second time step on success, or None if invalid or replayed.
    """
    normalized = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(normalized) != _TOTP_DIGITS:
        return None
    current_step = int((at_time if at_time is not None else time.time()) // _TOTP_PERIOD)
    for offset in range(-window, window + 1):
        step = current_step + offset
        if step < 0:
            continue
        expected = compute_totp(secret_base32, step)
        if hmac.compare_digest(expected, normalized):
            if last_used_step is not None and step <= last_used_step:
                return None
            return step
    return None


def _normalize_backup_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _hash_backup_code(normalized_code: str, salt_hex: str) -> str:
    pepper = hashlib.sha256(f"carevoice-backup:{settings.jwt_secret_key}".encode("utf-8")).digest()
    digest = hmac.new(pepper, f"{salt_hex}:{normalized_code}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{salt_hex}:{digest}"


def generate_backup_codes(count: int = _BACKUP_CODE_COUNT) -> tuple[list[str], list[str]]:
    """Generates plaintext single-use recovery codes (shown ONCE) and salted HMAC hashes."""
    plain_codes: list[str] = []
    hashed_codes: list[str] = []
    for _ in range(count):
        raw = "".join(secrets.choice(_BACKUP_CODE_ALPHABET) for _ in range(8))
        formatted = f"{raw[:4]}-{raw[4:]}"
        salt_hex = secrets.token_hex(12)
        plain_codes.append(formatted)
        hashed_codes.append(_hash_backup_code(raw, salt_hex))
    return plain_codes, hashed_codes


def consume_backup_code(stored_hashes: list[str] | None, candidate: str) -> tuple[bool, list[str]]:
    """Checks candidate against stored salted backup code hashes; removes matched hash on success."""
    hashes = list(stored_hashes or [])
    normalized = _normalize_backup_code(candidate)
    if len(normalized) != 8 or not hashes:
        return False, hashes
    matched_idx: int | None = None
    for idx, entry in enumerate(hashes):
        if not isinstance(entry, str) or ":" not in entry:
            continue
        salt_hex, _ = entry.split(":", 1)
        expected = _hash_backup_code(normalized, salt_hex)
        if hmac.compare_digest(expected, entry):
            matched_idx = idx
            break
    if matched_idx is None:
        return False, hashes
    remaining = [h for i, h in enumerate(hashes) if i != matched_idx]
    return True, remaining


__all__ = [
    "build_otpauth_uri",
    "compute_totp",
    "consume_backup_code",
    "decrypt_totp_secret",
    "encrypt_totp_secret",
    "generate_backup_codes",
    "generate_totp_secret",
    "verify_totp_code",
]
