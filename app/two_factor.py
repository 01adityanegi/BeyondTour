"""TOTP two-factor authentication and hashed one-time recovery code helpers."""
import json
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

MANDATORY_2FA_ROLES = frozenset({'admin', 'tourism_board'})
_RECOVERY_HASHER = PasswordHasher()


def requires_two_factor(user) -> bool:
    """Return True when 2FA is mandatory for the user's role or opted-in by the user."""
    if not user:
        return False
    role = (getattr(user, 'role', '') or '').strip().lower()
    return role in MANDATORY_2FA_ROLES or bool(getattr(user, 'two_factor_enabled', False))


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def get_totp_uri(email: str, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name='BeyondTour')


def verify_totp_code(secret: str | None, code: str | None) -> bool:
    if not secret or not code:
        return False
    cleaned = code.strip().replace(' ', '')
    if not cleaned.isdigit():
        return False
    return bool(pyotp.TOTP(secret).verify(cleaned, valid_window=1))


def generate_recovery_codes(count: int = 8) -> tuple[list[str], str]:
    """Generate plaintext one-time recovery codes and their Argon2id-hashed JSON payload."""
    plaintext = [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(count)]
    hashed = [_RECOVERY_HASHER.hash(c) for c in plaintext]
    return plaintext, json.dumps(hashed)


def consume_recovery_code(user, code: str | None) -> bool:
    """Verify and consume a single-use recovery code for user. Returns True if valid."""
    if not user or not code or not getattr(user, 'two_factor_recovery_codes', None):
        return False
    candidate = code.strip().upper()
    try:
        stored_hashes = json.loads(user.two_factor_recovery_codes)
    except (TypeError, ValueError):
        return False
    if not isinstance(stored_hashes, list):
        return False

    remaining = []
    matched = False
    for h in stored_hashes:
        if not matched and isinstance(h, str):
            try:
                if _RECOVERY_HASHER.verify(h, candidate):
                    matched = True
                    continue
            except (VerifyMismatchError, InvalidHashError):
                pass
        remaining.append(h)

    if matched:
        user.two_factor_recovery_codes = json.dumps(remaining)
    return matched
