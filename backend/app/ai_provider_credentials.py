from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


class AIProviderCredentialError(RuntimeError):
    """Raised when a stored provider credential cannot be used safely."""


def provider_credential_binding(
    *,
    credential_source: str,
    provider: str,
    encrypted_credential: str,
    connection_id: str = "",
) -> str:
    """Return a non-secret, rotation-sensitive provider-account binding.

    The encrypted value is already randomized and high entropy. Hashing it lets
    the API admission and the worker credential resolver prove they selected
    the same stored account version without exposing the key itself.
    """
    source = credential_source.strip()
    provider_name = provider.strip()
    if source not in {"platform", "organization"} or not provider_name:
        raise AIProviderCredentialError("The AI provider credential binding is invalid.")
    identity = connection_id.strip() if source == "organization" else provider_name
    if not identity:
        raise AIProviderCredentialError("The AI provider account identity is unavailable.")
    # Metadata-only policy resolution is also used by diagnostics and tests
    # before a key is installed. The execution resolver still rejects an empty
    # credential; this marker simply keeps the non-secret binding total.
    digest_source = encrypted_credential or "<unconfigured>"
    digest = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()
    return f"{source}:{provider_name}:{identity}:{digest}"


def _fernet(secret_override: str | None = None) -> Fernet:
    secret = secret_override or settings.ai_provider_credential_secret
    if not secret:
        if settings.environment == "production":
            raise AIProviderCredentialError(
                "AI provider credentials are unavailable because their encryption secret is not configured."
            )
        secret = settings.jwt_secret
    derived = hashlib.sha256(f"costruct-ai-provider-v1:{secret}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_provider_credential(plaintext: str, *, secret: str | None = None) -> str:
    value = plaintext.strip()
    if not value:
        return ""
    return _fernet(secret).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_provider_credential(ciphertext: str, *, secret: str | None = None) -> str:
    if not ciphertext:
        return ""
    try:
        return _fernet(secret).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError, TypeError) as error:
        raise AIProviderCredentialError(
            "The saved AI provider credential could not be decrypted."
        ) from error
