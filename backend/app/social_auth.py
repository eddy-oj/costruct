from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client, OAuth2Client

from .config import settings

SocialProviderKey = Literal["google", "microsoft", "github"]


@dataclass(frozen=True)
class ProviderConfig:
    key: SocialProviderKey
    label: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    client_id: str | None
    client_secret: str | None

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)


@dataclass(frozen=True)
class SocialProfile:
    subject: str
    email: str
    display_name: str
    email_verified: bool


def _secret(value: Any) -> str | None:
    if value is None:
        return None
    getter = getattr(value, "get_secret_value", None)
    return getter() if getter else str(value)


def provider_configs() -> dict[SocialProviderKey, ProviderConfig]:
    return {
        "google": ProviderConfig(
            key="google",
            label="Google",
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",
            scopes=("openid", "email", "profile"),
            client_id=settings.google_oauth_client_id,
            client_secret=_secret(settings.google_oauth_client_secret),
        ),
        "microsoft": ProviderConfig(
            key="microsoft",
            label="Microsoft",
            authorize_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
            scopes=("openid", "email", "profile"),
            client_id=settings.microsoft_oauth_client_id,
            client_secret=_secret(settings.microsoft_oauth_client_secret),
        ),
        "github": ProviderConfig(
            key="github",
            label="GitHub",
            authorize_url="https://github.com/login/oauth/authorize",
            token_url="https://github.com/login/oauth/access_token",
            scopes=("read:user", "user:email"),
            client_id=settings.github_oauth_client_id,
            client_secret=_secret(settings.github_oauth_client_secret),
        ),
    }


def callback_url(provider: SocialProviderKey) -> str:
    return f"{settings.api_public_origin.rstrip('/')}/api/v1/auth/social/{provider}/callback"


def authorization_url(config: ProviderConfig, state: str, code_challenge: str) -> str:
    client = OAuth2Client(
        client_id=config.client_id or "",
        client_secret=config.client_secret or "",
        scope=" ".join(config.scopes),
        redirect_uri=callback_url(config.key),
        code_challenge_method="S256",
    )
    try:
        url, _state = client.create_authorization_url(
            config.authorize_url,
            state=state,
            code_challenge=code_challenge,
            code_challenge_method="S256",
            prompt="select_account",
        )
        return url
    finally:
        client.close()


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def _json(response: httpx.Response) -> dict[str, Any]:
    response.raise_for_status()
    value = response.json()
    if not isinstance(value, dict):
        raise httpx.HTTPError("OAuth provider returned an invalid response")
    return value


async def exchange_social_profile(
    provider: SocialProviderKey,
    code: str,
    verifier: str,
) -> SocialProfile:
    config = provider_configs()[provider]
    async with AsyncOAuth2Client(
        client_id=config.client_id or "",
        client_secret=config.client_secret or "",
        scope=" ".join(config.scopes),
        redirect_uri=callback_url(provider),
        code_challenge_method="S256",
        timeout=15,
        headers={"Accept": "application/json"},
    ) as client:
        token = await client.fetch_token(
            config.token_url,
            code=code,
            code_verifier=verifier,
            grant_type="authorization_code",
        )
        access_token = token.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise httpx.HTTPError("OAuth provider did not return an access token")
        if provider == "google":
            profile = await _json(await client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
            ))
            return SocialProfile(
                subject=str(profile.get("sub") or ""),
                email=str(profile.get("email") or "").lower(),
                display_name=str(profile.get("name") or ""),
                email_verified=profile.get("email_verified") is True,
            )
        if provider == "microsoft":
            profile = await _json(await client.get(
                "https://graph.microsoft.com/oidc/userinfo",
            ))
            email = str(profile.get("email") or profile.get("preferred_username") or "").lower()
            return SocialProfile(
                subject=str(profile.get("sub") or ""),
                email=email,
                display_name=str(profile.get("name") or ""),
                # Microsoft only releases this address after authenticating the
                # tenant identity and does not consistently emit email_verified.
                email_verified=bool(email),
            )
        profile = await _json(await client.get("https://api.github.com/user"))
        email_rows = await client.get("https://api.github.com/user/emails")
        email_rows.raise_for_status()
        values = email_rows.json()
        verified = [row for row in values if isinstance(row, dict) and row.get("verified") and row.get("email")]
        primary = next((row for row in verified if row.get("primary")), verified[0] if verified else None)
        email = str(primary.get("email") if primary else "").lower()
        return SocialProfile(
            subject=str(profile.get("id") or ""),
            email=email,
            display_name=str(profile.get("name") or profile.get("login") or ""),
            email_verified=bool(primary),
        )
