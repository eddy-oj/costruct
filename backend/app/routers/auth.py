from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
from authlib.integrations.base_client.errors import OAuthError
from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_session
from ..definition_platform import PLATFORM_KEY
from ..dependencies import get_current_user
from ..entitlements import ensure_personal_organization
from ..account_email import send_account_email
from ..auth_rate_limit import clear_successful_account_limit, enforce_auth_rate_limit
from ..mfa import consume_recovery_code, decrypt_totp_secret, encrypt_totp_secret, generate_recovery_codes, generate_totp_secret, provisioning_uri, verify_totp
from ..models import AccountActionToken, PlatformAuditEvent, RefreshSession, SocialIdentity, User
from ..schemas import AccountEmailRequest, AccountMessage, AccountTokenRequest, AuthResponse, LoginRequest, MFAConfirmation, MFAConfirmRequest, MFASetupResponse, MFAStatus, MFAVerifyRequest, PasswordResetConfirm, RegisterRequest, UserOnboardingPatch, UserPreferencesPatch, UserView
from ..security import create_access_token, create_mfa_setup_token, create_refresh_token, create_single_use_token, decode_token, hash_password, token_digest, verify_password
from ..social_auth import SocialProviderKey, authorization_url, exchange_social_profile, pkce_challenge, provider_configs

router = APIRouter(prefix="/auth", tags=["authentication"])
COOKIE_NAME = "costruct_refresh"
SOCIAL_STATE_COOKIE = "costruct_social_state"
logger = logging.getLogger(__name__)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def create_action_token(
    session: AsyncSession,
    user: User,
    purpose: str,
    lifetime: timedelta,
) -> str:
    now = datetime.now(timezone.utc)
    await session.execute(
        update(AccountActionToken)
        .where(
            AccountActionToken.user_id == user.id,
            AccountActionToken.purpose == purpose,
            AccountActionToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    prefix = "verify" if purpose == "email_verification" else "reset"
    raw, digest = create_single_use_token(prefix)
    session.add(AccountActionToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=digest,
        expires_at=now + lifetime,
    ))
    return raw


async def deliver_action_email(user: User, purpose: str, raw_token: str) -> None:
    if purpose == "email_verification":
        url = f"{settings.frontend_origin.rstrip('/')}/verify-email#token={raw_token}"
        subject = "Verify your Costruct email"
        text = f"Verify your Costruct email address by opening this link:\n\n{url}\n\nThis link expires in 24 hours."
    else:
        url = f"{settings.frontend_origin.rstrip('/')}/reset-password#token={raw_token}"
        subject = "Reset your Costruct password"
        text = f"Reset your Costruct password by opening this link:\n\n{url}\n\nThis link expires in one hour."
    try:
        await send_account_email(user.email, subject, text)
    except Exception:
        # Request endpoints deliberately remain enumeration-safe. Delivery
        # failures are operational signals, not public account disclosures.
        logger.exception("Account email delivery failed: purpose=%s user_id=%s", purpose, user.id)


def set_refresh_cookie(response: Response, token: str, session_hours: int) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=session_hours * 3600,
        path="/api/v1/auth",
    )


async def issue_tokens(
    session: AsyncSession,
    response: Response,
    user: User,
    *,
    family_id: UUID | None = None,
    mfa_verified_at: datetime | None = None,
) -> AuthResponse:
    session_hours = user.refresh_session_hours_override if user.is_platform_admin and user.refresh_session_hours_override is not None else settings.effective_refresh_session_hours
    refresh_token, digest, expires = create_refresh_token(user.id, session_hours)
    session.add(RefreshSession(
        user_id=user.id,
        family_id=family_id or uuid4(),
        token_hash=digest,
        expires_at=expires,
        mfa_verified_at=mfa_verified_at,
    ))
    await session.commit()
    set_refresh_cookie(response, refresh_token, session_hours)
    return AuthResponse(
        access_token=create_access_token(user.id, mfa_verified_at=mfa_verified_at),
        user=UserView.model_validate(user),
    )


def safe_return_to(value: str | None) -> str:
    candidate = value or "/projects"
    parsed = urlsplit(candidate)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return "/projects"
    return candidate


def social_provider(provider: str):
    config = provider_configs().get(provider)  # type: ignore[arg-type]
    if config is None:
        raise HTTPException(status_code=404, detail="Social sign-in provider not found")
    if not config.enabled:
        raise HTTPException(status_code=503, detail=f"{config.label} sign-in is not configured")
    return config


def social_error_response(error: str) -> RedirectResponse:
    response = RedirectResponse(
        f"{settings.frontend_origin.rstrip('/')}/login?{urlencode({'social_error': error})}"
    )
    response.delete_cookie(SOCIAL_STATE_COOKIE, path="/api/v1/auth/social")
    return response


@router.get("/social/providers")
async def social_providers() -> list[dict[str, str | bool]]:
    return [
        {"key": config.key, "label": config.label, "enabled": config.enabled}
        for config in provider_configs().values()
    ]


@router.get("/social/{provider}/start")
async def start_social_login(provider: str, return_to: str | None = None) -> RedirectResponse:
    config = social_provider(provider)
    verifier = secrets.token_urlsafe(64)
    nonce = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    state = jwt.encode({
        "iss": "costruct",
        "aud": "social-auth",
        "type": "social_state",
        "provider": config.key,
        "nonce": nonce,
        "return_to": safe_return_to(return_to),
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }, settings.jwt_secret, algorithm="HS256")
    response = RedirectResponse(authorization_url(config, state, pkce_challenge(verifier)), status_code=302)
    response.set_cookie(
        SOCIAL_STATE_COOKIE,
        f"{verifier}:{token_digest(state)}",
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=300,
        path="/api/v1/auth/social",
    )
    return response


@router.get("/social/{provider}/callback")
async def complete_social_login(
    provider: str,
    code: str = "",
    state: str = "",
    error: str = "",
    state_cookie: str | None = Cookie(default=None, alias=SOCIAL_STATE_COOKIE),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    config = social_provider(provider)
    if error:
        return social_error_response(error)
    try:
        payload = jwt.decode(
            state,
            settings.jwt_secret,
            algorithms=["HS256"],
            audience="social-auth",
            issuer="costruct",
        )
        verifier, expected_digest = (state_cookie or "").split(":", 1)
        if (
            payload.get("type") != "social_state"
            or payload.get("provider") != config.key
            or not secrets.compare_digest(expected_digest, token_digest(state))
            or not code
        ):
            raise ValueError
    except (jwt.InvalidTokenError, ValueError):
        return social_error_response("state_expired")
    try:
        profile = await exchange_social_profile(config.key, code, verifier)
    except (httpx.HTTPError, OAuthError, KeyError, ValueError):
        logger.exception("Social provider exchange failed: provider=%s", config.key)
        return social_error_response("provider_exchange_failed")
    if not profile.subject or not profile.email or not profile.email_verified:
        raise HTTPException(status_code=400, detail="The social provider did not supply a verified email address")
    identity = await session.scalar(select(SocialIdentity).where(
        SocialIdentity.provider == config.key,
        SocialIdentity.subject == profile.subject,
    ))
    user = await session.get(User, identity.user_id) if identity else None
    if user is None:
        user = await session.scalar(select(User).where(User.email == profile.email.lower()))
        if user is None:
            user = User(
                email=profile.email.lower(),
                display_name=profile.display_name.strip() or profile.email.split("@", 1)[0],
                password_hash=hash_password(secrets.token_urlsafe(48)),
                email_verified_at=datetime.now(timezone.utc),
            )
            session.add(user)
            await session.flush()
            await ensure_personal_organization(session, user)
        elif user.email_verified_at is None:
            user.email_verified_at = datetime.now(timezone.utc)
        session.add(SocialIdentity(
            user_id=user.id,
            provider=config.key,
            subject=profile.subject,
            email=profile.email.lower(),
            email_verified=True,
        ))
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This Costruct account is inactive")
    return_to = safe_return_to(str(payload.get("return_to") or "/projects"))
    response = RedirectResponse(
        f"{settings.frontend_origin.rstrip('/')}/auth/social/complete?{urlencode({'return_to': return_to})}"
    )
    await issue_tokens(session, response, user)
    response.delete_cookie(SOCIAL_STATE_COOKIE, path="/api/v1/auth/social")
    return response


@router.post("/register", response_model=AuthResponse | AccountMessage, status_code=201)
async def register(
    request: Request,
    payload: RegisterRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> AuthResponse | AccountMessage:
    email = payload.email.lower()
    await enforce_auth_rate_limit(request, "register", account_identifier=email)
    if await session.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account already exists for that email")
    user = User(
        email=email,
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password),
        email_verified_at=None if settings.email_verification_required else datetime.now(timezone.utc),
    )
    session.add(user)
    await session.flush()
    await ensure_personal_organization(session, user)
    if settings.email_verification_required:
        raw = await create_action_token(session, user, "email_verification", timedelta(hours=24))
        await session.commit()
        background_tasks.add_task(deliver_action_email, user, "email_verification", raw)
        response.status_code = status.HTTP_202_ACCEPTED
        return AccountMessage(
            message="Check your email to verify your account before signing in.",
            verification_required=True,
        )
    return await issue_tokens(session, response, user)


@router.post("/login", response_model=AuthResponse)
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> AuthResponse:
    email = payload.email.lower()
    await enforce_auth_rate_limit(request, "login", account_identifier=email)
    user = await session.scalar(select(User).where(User.email == email))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    await clear_successful_account_limit("login", email)
    if settings.email_verification_required and not user.email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before signing in")
    return await issue_tokens(session, response, user)


@router.post("/verification/request", response_model=AccountMessage, status_code=202)
async def request_email_verification(
    request: Request,
    payload: AccountEmailRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> AccountMessage:
    email = payload.email.lower()
    await enforce_auth_rate_limit(request, "recovery", account_identifier=email)
    user = await session.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if user and not user.email_verified:
        latest = await session.scalar(
            select(AccountActionToken)
            .where(AccountActionToken.user_id == user.id, AccountActionToken.purpose == "email_verification")
            .order_by(AccountActionToken.created_at.desc())
        )
        if not latest or aware(latest.created_at) <= datetime.now(timezone.utc) - timedelta(seconds=60):
            raw = await create_action_token(session, user, "email_verification", timedelta(hours=24))
            await session.commit()
            background_tasks.add_task(deliver_action_email, user, "email_verification", raw)
    return AccountMessage(message="If that account needs verification, a new link will arrive shortly.")


@router.post("/verification/confirm", response_model=AccountMessage)
async def confirm_email_verification(
    request: Request,
    payload: AccountTokenRequest,
    session: AsyncSession = Depends(get_session),
) -> AccountMessage:
    await enforce_auth_rate_limit(request, "token_action", account_identifier=payload.token)
    token = await session.scalar(select(AccountActionToken).where(
        AccountActionToken.token_hash == token_digest(payload.token),
        AccountActionToken.purpose == "email_verification",
        AccountActionToken.used_at.is_(None),
    ))
    if not token or aware(token.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="This verification link is invalid or has expired")
    user = await session.get(User, token.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="This verification link is invalid or has expired")
    now = datetime.now(timezone.utc)
    token.used_at = now
    user.email_verified_at = now
    await session.commit()
    return AccountMessage(message="Your email is verified. You can now sign in.")


@router.post("/password-reset/request", response_model=AccountMessage, status_code=202)
async def request_password_reset(
    request: Request,
    payload: AccountEmailRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> AccountMessage:
    email = payload.email.lower()
    await enforce_auth_rate_limit(request, "recovery", account_identifier=email)
    user = await session.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if user:
        latest = await session.scalar(
            select(AccountActionToken)
            .where(AccountActionToken.user_id == user.id, AccountActionToken.purpose == "password_reset")
            .order_by(AccountActionToken.created_at.desc())
        )
        if not latest or aware(latest.created_at) <= datetime.now(timezone.utc) - timedelta(seconds=60):
            raw = await create_action_token(session, user, "password_reset", timedelta(hours=1))
            await session.commit()
            background_tasks.add_task(deliver_action_email, user, "password_reset", raw)
    return AccountMessage(message="If an account exists for that email, a reset link will arrive shortly.")


@router.post("/password-reset/confirm", response_model=AccountMessage)
async def confirm_password_reset(
    request: Request,
    payload: PasswordResetConfirm,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> AccountMessage:
    await enforce_auth_rate_limit(request, "token_action", account_identifier=payload.token)
    token = await session.scalar(select(AccountActionToken).where(
        AccountActionToken.token_hash == token_digest(payload.token),
        AccountActionToken.purpose == "password_reset",
        AccountActionToken.used_at.is_(None),
    ))
    if not token or aware(token.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="This password reset link is invalid or has expired")
    user = await session.get(User, token.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="This password reset link is invalid or has expired")
    now = datetime.now(timezone.utc)
    token.used_at = now
    user.password_hash = hash_password(payload.password)
    await session.execute(
        update(RefreshSession)
        .where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await session.commit()
    response.delete_cookie(COOKIE_NAME, path="/api/v1/auth")
    return AccountMessage(message="Your password has been reset. Sign in with your new password.")


# How long after a refresh token is rotated another request with the same token still counts as
# the same browser racing itself (several tabs renewing at once) rather than a stolen token.
CONCURRENT_REFRESH_GRACE = timedelta(seconds=30)


async def _concurrent_refresh(session: AsyncSession, record: RefreshSession, now: datetime) -> bool:
    revoked_at = record.revoked_at
    if revoked_at is None:
        return False
    if revoked_at.tzinfo is None:
        revoked_at = revoked_at.replace(tzinfo=timezone.utc)
    if now - revoked_at > CONCURRENT_REFRESH_GRACE:
        return False
    # Only a rotation leaves a live successor in the family; a sign-out leaves none, so that still fails.
    successor = await session.scalar(select(RefreshSession.id).where(
        RefreshSession.family_id == record.family_id,
        RefreshSession.revoked_at.is_(None),
        RefreshSession.expires_at > now,
    ).limit(1))
    return successor is not None


@router.post("/refresh", response_model=AuthResponse)
async def refresh(
    request: Request,
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    session: AsyncSession = Depends(get_session),
) -> AuthResponse:
    await enforce_auth_rate_limit(request, "refresh")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token required")
    try:
        payload = decode_token(refresh_token, "refresh")
        user_id = UUID(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid refresh token") from None
    now = datetime.now(timezone.utc)
    consumed = (await session.execute(
        update(RefreshSession).where(
            RefreshSession.token_hash == token_digest(refresh_token),
            RefreshSession.revoked_at.is_(None),
            RefreshSession.expires_at > now,
        ).values(revoked_at=now).returning(
            RefreshSession.user_id,
            RefreshSession.family_id,
            RefreshSession.mfa_verified_at,
        )
    )).one_or_none()
    if consumed is None:
        record = await session.scalar(select(RefreshSession).where(
            RefreshSession.token_hash == token_digest(refresh_token),
        ))
        if record and record.revoked_at is not None and await _concurrent_refresh(session, record, now):
            # Two tabs (or a reload racing a background renewal) sent the same cookie moments apart.
            # The first one already rotated it, so this is not theft: carry on in the same sign-in.
            user = await session.get(User, record.user_id)
            if not user or not user.is_active:
                raise HTTPException(status_code=401, detail="Inactive user")
            return await issue_tokens(
                session,
                response,
                user,
                family_id=record.family_id,
                mfa_verified_at=record.mfa_verified_at,
            )
        if record and record.revoked_at is not None:
            await session.execute(
                update(RefreshSession)
                .where(RefreshSession.family_id == record.family_id, RefreshSession.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            session.add(PlatformAuditEvent(
                actor_id=record.user_id,
                event_type="auth.refresh_token_reused",
                entity_type="refresh_session",
                entity_id=record.id,
                data={"family_id": str(record.family_id)},
            ))
            await session.commit()
            response.delete_cookie(COOKIE_NAME, path="/api/v1/auth")
            raise HTTPException(status_code=401, detail={"code": "refresh_token_reused"})
        raise HTTPException(status_code=401, detail="Refresh token expired")
    if consumed.user_id != user_id:
        await session.execute(update(RefreshSession).where(
            RefreshSession.family_id == consumed.family_id,
            RefreshSession.revoked_at.is_(None),
        ).values(revoked_at=now))
        await session.commit()
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    user = await session.get(User, consumed.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Inactive user")
    return await issue_tokens(
        session,
        response,
        user,
        family_id=consumed.family_id,
        mfa_verified_at=consumed.mfa_verified_at,
    )


def request_mfa_verified_at(request: Request) -> datetime | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.casefold() != "bearer" or not token:
        return None
    try:
        payload = decode_token(token, "access")
        return datetime.fromtimestamp(int(payload["mfa_at"]), timezone.utc)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OSError):
        return None


@router.get("/mfa/status", response_model=MFAStatus)
async def mfa_status(
    request: Request,
    user: User = Depends(get_current_user),
) -> MFAStatus:
    verified_at = request_mfa_verified_at(request)
    verified = bool(verified_at and verified_at > datetime.now(timezone.utc) - timedelta(minutes=10))
    return MFAStatus(
        required=settings.platform_admin_mfa_required,
        enabled=user.mfa_enabled,
        verified=verified,
        verified_at=verified_at,
    )


@router.post("/mfa/setup", response_model=MFASetupResponse)
async def setup_mfa(user: User = Depends(get_current_user)) -> MFASetupResponse:
    if not user.is_platform_admin:
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    if user.mfa_enabled:
        raise HTTPException(status_code=409, detail={"code": "mfa_already_enabled"})
    secret = generate_totp_secret()
    return MFASetupResponse(
        setup_token=create_mfa_setup_token(user.id, secret),
        secret=secret,
        provisioning_uri=provisioning_uri(user.email, secret),
    )


@router.post("/mfa/confirm", response_model=MFAConfirmation)
async def confirm_mfa(
    request: Request,
    payload: MFAConfirmRequest,
    response: Response,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> MFAConfirmation:
    if not user.is_platform_admin:
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    if user.mfa_enabled:
        raise HTTPException(status_code=409, detail={"code": "mfa_already_enabled"})
    await enforce_auth_rate_limit(request, "mfa", account_identifier=user.email)
    try:
        setup = decode_token(payload.setup_token, "mfa_setup")
        if UUID(str(setup["sub"])) != user.id:
            raise ValueError
        secret = str(setup["secret"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail={"code": "mfa_setup_expired"}) from None
    if not verify_totp(secret, payload.code):
        raise HTTPException(status_code=400, detail={"code": "mfa_code_invalid"})
    now = datetime.now(timezone.utc)
    recovery_codes, recovery_digests = generate_recovery_codes()
    user.mfa_secret_encrypted = encrypt_totp_secret(secret)
    user.mfa_enabled_at = now
    user.mfa_recovery_codes = recovery_digests
    await session.execute(update(RefreshSession).where(
        RefreshSession.user_id == user.id,
        RefreshSession.revoked_at.is_(None),
    ).values(revoked_at=now))
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type="auth.mfa_enabled",
        entity_type="user",
        entity_id=user.id,
        data={},
    ))
    auth = await issue_tokens(session, response, user, mfa_verified_at=now)
    return MFAConfirmation(**auth.model_dump(), recovery_codes=recovery_codes)


@router.post("/mfa/verify", response_model=AuthResponse)
async def verify_mfa(
    request: Request,
    payload: MFAVerifyRequest,
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AuthResponse:
    if not user.is_platform_admin:
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    if not user.mfa_enabled or not user.mfa_secret_encrypted:
        raise HTTPException(status_code=409, detail={"code": "mfa_setup_required"})
    await enforce_auth_rate_limit(request, "mfa", account_identifier=user.email)
    secret = decrypt_totp_secret(user.mfa_secret_encrypted)
    valid = verify_totp(secret, payload.code)
    recovery_used = False
    if not valid:
        recovery_used, remaining = consume_recovery_code(payload.code, list(user.mfa_recovery_codes or []))
        if recovery_used:
            user.mfa_recovery_codes = remaining
            valid = True
    if not valid:
        raise HTTPException(status_code=400, detail={"code": "mfa_code_invalid"})

    now = datetime.now(timezone.utc)
    family_id: UUID | None = None
    if refresh_token:
        current = await session.scalar(select(RefreshSession).where(
            RefreshSession.token_hash == token_digest(refresh_token),
            RefreshSession.user_id == user.id,
            RefreshSession.revoked_at.is_(None),
        ).with_for_update())
        if current:
            current.revoked_at = now
            family_id = current.family_id
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type="auth.mfa_verified",
        entity_type="user",
        entity_id=user.id,
        data={"recovery_code_used": recovery_used},
    ))
    return await issue_tokens(
        session,
        response,
        user,
        family_id=family_id,
        mfa_verified_at=now,
    )


@router.post("/logout", status_code=204)
async def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    session: AsyncSession = Depends(get_session),
) -> None:
    if refresh_token:
        await session.execute(
            update(RefreshSession)
            .where(RefreshSession.token_hash == token_digest(refresh_token), RefreshSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(timezone.utc))
        )
        await session.commit()
    response.delete_cookie(COOKIE_NAME, path="/api/v1/auth")


@router.get("/me", response_model=UserView)
async def me(user: User = Depends(get_current_user)) -> UserView:
    return UserView.model_validate(user)


@router.patch("/onboarding", response_model=UserView)
async def update_onboarding(
    payload: UserOnboardingPatch,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> UserView:
    if payload.first_run_welcome_status is not None:
        user.first_run_welcome_status = payload.first_run_welcome_status
    if payload.canvas_tour_status is not None:
        user.canvas_tour_status = payload.canvas_tour_status
    await session.commit()
    await session.refresh(user)
    return UserView.model_validate(user)


@router.patch("/preferences", response_model=UserView)
async def update_preferences(
    payload: UserPreferencesPatch,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> UserView:
    if payload.canvas_view_mode is not None:
        user.canvas_view_mode = payload.canvas_view_mode
    if payload.dbml_relationships_visible is not None:
        user.dbml_relationships_visible = payload.dbml_relationships_visible
    await session.commit()
    await session.refresh(user)
    return UserView.model_validate(user)


@router.get("/definition-platform")
async def get_definition_platform(user: User = Depends(get_current_user)) -> dict:
    """Key that prefixes role and participant values shared with a definition library.

    Signed-in users only: the process editor needs it, public pages do not.
    """
    return {"key": PLATFORM_KEY}
