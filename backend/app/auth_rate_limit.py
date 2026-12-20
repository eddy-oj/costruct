from __future__ import annotations

import hmac
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from ipaddress import ip_address
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import case, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .config import settings
from .database import SessionLocal
from .metrics import AUTH_RATE_LIMIT_REJECTIONS
from .models import AuthRateLimitBucket


@dataclass(frozen=True)
class AuthRatePolicy:
    operation: str
    window: timedelta
    client_limit: int
    account_limit: int | None = None


AUTH_RATE_POLICIES = {
    "login": AuthRatePolicy("login", timedelta(minutes=5), client_limit=60, account_limit=10),
    "register": AuthRatePolicy("register", timedelta(hours=1), client_limit=20, account_limit=5),
    "recovery": AuthRatePolicy("recovery", timedelta(hours=1), client_limit=30, account_limit=5),
    "token_action": AuthRatePolicy("token_action", timedelta(hours=1), client_limit=30, account_limit=5),
    "refresh": AuthRatePolicy("refresh", timedelta(minutes=5), client_limit=120),
    "mfa": AuthRatePolicy("mfa", timedelta(minutes=5), client_limit=30, account_limit=10),
    "support": AuthRatePolicy("support", timedelta(hours=1), client_limit=30),
}


class AuthRateLimitExceeded(Exception):
    def __init__(self, operation: str, scope: str, retry_after: int) -> None:
        self.operation = operation
        self.scope = scope
        self.retry_after = max(1, retry_after)
        super().__init__(f"Authentication {operation} limit exceeded")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _scope_hash(scope: str, value: str) -> str:
    normalized = value.strip().casefold()
    return hmac.new(
        settings.jwt_secret.encode("utf-8"),
        f"costruct-auth-rate:{scope}:{normalized}".encode("utf-8"),
        sha256,
    ).hexdigest()


def _trusted(address: str) -> bool:
    try:
        parsed = ip_address(address)
    except ValueError:
        return False
    return any(parsed in network for network in settings.trusted_proxy_networks)


def client_address(request: Request) -> str:
    direct = request.client.host if request.client else "unknown"
    if not _trusted(direct):
        return direct
    forwarded = [value.strip() for value in request.headers.get("x-forwarded-for", "").split(",") if value.strip()]
    for candidate in reversed(forwarded):
        try:
            normalized = str(ip_address(candidate))
        except ValueError:
            continue
        if not _trusted(normalized):
            return normalized
    return direct


async def admit_scope(
    scope_hash: str,
    operation_class: str,
    *,
    limit: int,
    window: timedelta,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(timezone.utc)
    cutoff = now - window
    async with SessionLocal() as session:
        dialect = session.get_bind().dialect.name
        if dialect in {"postgresql", "sqlite"}:
            insert = postgresql_insert if dialect == "postgresql" else sqlite_insert
            statement = (
                insert(AuthRateLimitBucket)
                .values(
                    id=uuid4(),
                    scope_hash=scope_hash,
                    operation_class=operation_class,
                    window_started_at=now,
                    request_count=1,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_update(
                    index_elements=[
                        AuthRateLimitBucket.scope_hash,
                        AuthRateLimitBucket.operation_class,
                    ],
                    set_={
                        "window_started_at": case(
                            (AuthRateLimitBucket.window_started_at <= cutoff, now),
                            else_=AuthRateLimitBucket.window_started_at,
                        ),
                        "request_count": case(
                            (AuthRateLimitBucket.window_started_at <= cutoff, 1),
                            else_=AuthRateLimitBucket.request_count + 1,
                        ),
                        "updated_at": now,
                    },
                    where=or_(
                        AuthRateLimitBucket.window_started_at <= cutoff,
                        AuthRateLimitBucket.request_count < limit,
                    ),
                )
                .returning(AuthRateLimitBucket.request_count)
            )
            admitted = await session.scalar(statement)
            await session.commit()
            if admitted is not None:
                return
        else:
            async with session.begin():
                bucket = await session.scalar(select(AuthRateLimitBucket).where(
                    AuthRateLimitBucket.scope_hash == scope_hash,
                    AuthRateLimitBucket.operation_class == operation_class,
                ).with_for_update())
                if bucket is None:
                    session.add(AuthRateLimitBucket(
                        scope_hash=scope_hash,
                        operation_class=operation_class,
                        window_started_at=now,
                        request_count=1,
                    ))
                    return
                if _aware(bucket.window_started_at) <= cutoff:
                    bucket.window_started_at = now
                    bucket.request_count = 1
                    return
                if bucket.request_count < limit:
                    bucket.request_count += 1
                    return

        started_at = await session.scalar(select(AuthRateLimitBucket.window_started_at).where(
            AuthRateLimitBucket.scope_hash == scope_hash,
            AuthRateLimitBucket.operation_class == operation_class,
        ))
        retry_after = math.ceil((_aware(started_at) + window - now).total_seconds()) if started_at else 1
        operation, _, scope = operation_class.partition(".")
        raise AuthRateLimitExceeded(operation, scope or "unknown", retry_after)


async def enforce_auth_rate_limit(
    request: Request,
    policy_name: str,
    *,
    account_identifier: str | None = None,
) -> None:
    policy = AUTH_RATE_POLICIES[policy_name]
    scopes = [("client", client_address(request), policy.client_limit)]
    if account_identifier is not None and policy.account_limit is not None:
        scopes.append(("account", account_identifier, policy.account_limit))
    try:
        for scope, value, limit in scopes:
            await admit_scope(
                _scope_hash(scope, value),
                f"{policy.operation}.{scope}",
                limit=limit,
                window=policy.window,
            )
    except AuthRateLimitExceeded as exc:
        AUTH_RATE_LIMIT_REJECTIONS.labels(operation=exc.operation, scope=exc.scope).inc()
        message = (
            "Too many support questions. Try again later."
            if policy_name == "support"
            else "Too many authentication attempts. Try again later."
        )
        code = (
            "support_rate_limited"
            if policy_name == "support"
            else "authentication_rate_limited"
        )
        raise HTTPException(
            status_code=429,
            detail={
                "code": code,
                "message": message,
            },
            headers={"Retry-After": str(exc.retry_after)},
        ) from None


async def clear_successful_account_limit(policy_name: str, account_identifier: str) -> None:
    """Keep the account bucket focused on failed authentication attempts."""
    policy = AUTH_RATE_POLICIES[policy_name]
    if policy.account_limit is None:
        return
    async with SessionLocal() as session:
        await session.execute(delete(AuthRateLimitBucket).where(
            AuthRateLimitBucket.scope_hash == _scope_hash("account", account_identifier),
            AuthRateLimitBucket.operation_class == f"{policy.operation}.account",
        ))
        await session.commit()
