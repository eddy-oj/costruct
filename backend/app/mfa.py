from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from .config import settings
from .security import token_digest


TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6


class MFAError(ValueError):
    pass


def _fernet() -> Fernet:
    secret = settings.mfa_credential_secret or settings.jwt_secret
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_totp_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("ascii")).decode("ascii")


def decrypt_totp_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeDecodeError, ValueError) as error:
        raise MFAError("The saved MFA credential could not be decrypted") from error


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_code(secret: str, counter: int) -> str:
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**TOTP_DIGITS)).zfill(TOTP_DIGITS)


def verify_totp(secret: str, code: str, *, at_time: int | None = None) -> bool:
    candidate = "".join(character for character in code if character.isdigit())
    if len(candidate) != TOTP_DIGITS:
        return False
    counter = int(at_time if at_time is not None else time.time()) // TOTP_PERIOD_SECONDS
    return any(
        hmac.compare_digest(_totp_code(secret, counter + offset), candidate)
        for offset in (-1, 0, 1)
    )


def provisioning_uri(email: str, secret: str) -> str:
    label = quote(f"Costruct:{email}", safe="")
    issuer = quote("Costruct", safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"


def generate_recovery_codes(count: int = 10) -> tuple[list[str], list[str]]:
    raw = [f"{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}" for _ in range(count)]
    return raw, [token_digest(normalize_recovery_code(code)) for code in raw]


def normalize_recovery_code(code: str) -> str:
    return "".join(character for character in code.upper() if character.isalnum())


def consume_recovery_code(code: str, digests: list[str]) -> tuple[bool, list[str]]:
    candidate = token_digest(normalize_recovery_code(code))
    remaining: list[str] = []
    matched = False
    for digest in digests:
        if not matched and hmac.compare_digest(digest, candidate):
            matched = True
        else:
            remaining.append(digest)
    return matched, remaining
