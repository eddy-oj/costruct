from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select

from .config import settings
from .database import SessionLocal
from .models import MCPRateLimitBucket, MCPRequestLease, ProjectMCPToken

DEFAULT_LIMITS: Mapping[str, int] = {
    "auth": 60,
    "read": 120,
    "export": 10,
    "proposal": 30,
    "write": 15,
}
DEFAULT_MAX_CONCURRENT = 4
DEFAULT_WINDOW = timedelta(minutes=1)
DEFAULT_LEASE_TTL = timedelta(minutes=10)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class MCPRateLimitExceeded(Exception):
    def __init__(self, operation_class: str, retry_after: int, *, concurrency: bool = False) -> None:
        self.operation_class = operation_class
        self.retry_after = max(1, retry_after)
        self.concurrency = concurrency
        super().__init__(f"MCP {operation_class} limit exceeded")


class MCPRequestLeaseHandle(Protocol):
    async def release(self) -> None: ...


class MCPRateLimiter(Protocol):
    async def admit(self, token_id: UUID, operation_class: str) -> MCPRequestLeaseHandle: ...


@dataclass
class _LocalLease:
    limiter: LocalMCPRateLimiter
    lease_id: UUID
    released: bool = False

    async def release(self) -> None:
        if not self.released:
            self.released = True
            await self.limiter._release(self.lease_id)


class LocalMCPRateLimiter:
    """Bounded single-process limiter for development and tests."""

    def __init__(
        self,
        *,
        limits: Mapping[str, int] = DEFAULT_LIMITS,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        window: timedelta = DEFAULT_WINDOW,
        lease_ttl: timedelta = DEFAULT_LEASE_TTL,
    ) -> None:
        self.limits = dict(limits)
        self.max_concurrent = max_concurrent
        self.window = window
        self.lease_ttl = lease_ttl
        self._lock = asyncio.Lock()
        self._buckets: dict[tuple[UUID, str], tuple[datetime, int]] = {}
        self._leases: dict[UUID, tuple[UUID, datetime]] = {}

    async def admit(self, token_id: UUID, operation_class: str) -> MCPRequestLeaseHandle:
        limit = self._limit(operation_class)
        now = _utc_now()
        key = (token_id, operation_class)
        async with self._lock:
            self._leases = {
                lease_id: value for lease_id, value in self._leases.items() if value[1] > now
            }
            token_leases = [value for value in self._leases.values() if value[0] == token_id]
            if len(token_leases) >= self.max_concurrent:
                retry_after = math.ceil(min(value[1] for value in token_leases).timestamp() - now.timestamp())
                raise MCPRateLimitExceeded("concurrency", retry_after, concurrency=True)
            started_at, count = self._buckets.get(key, (now, 0))
            if now - started_at >= self.window:
                started_at, count = now, 0
            if count >= limit:
                retry_after = math.ceil((started_at + self.window - now).total_seconds())
                raise MCPRateLimitExceeded(operation_class, retry_after)
            self._buckets[key] = (started_at, count + 1)
            if len(self._buckets) > 1024:
                cutoff = now - self.window
                self._buckets = {
                    bucket_key: value for bucket_key, value in self._buckets.items() if value[0] > cutoff
                }
            lease_id = uuid4()
            self._leases[lease_id] = (token_id, now + self.lease_ttl)
            return _LocalLease(self, lease_id)

    async def _release(self, lease_id: UUID) -> None:
        async with self._lock:
            self._leases.pop(lease_id, None)

    def _limit(self, operation_class: str) -> int:
        try:
            return self.limits[operation_class]
        except KeyError as exc:
            raise ValueError(f"Unknown MCP operation class: {operation_class}") from exc


@dataclass
class _DatabaseLease:
    lease_id: UUID
    released: bool = False

    async def release(self) -> None:
        if self.released:
            return
        self.released = True
        async with SessionLocal() as session:
            await session.execute(delete(MCPRequestLease).where(MCPRequestLease.id == self.lease_id))
            await session.commit()


class PostgresMCPRateLimiter:
    """Shared limiter serialized by a per-token PostgreSQL row lock."""

    def __init__(
        self,
        *,
        limits: Mapping[str, int] = DEFAULT_LIMITS,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        window: timedelta = DEFAULT_WINDOW,
        lease_ttl: timedelta = DEFAULT_LEASE_TTL,
    ) -> None:
        self.limits = dict(limits)
        self.max_concurrent = max_concurrent
        self.window = window
        self.lease_ttl = lease_ttl

    async def admit(self, token_id: UUID, operation_class: str) -> MCPRequestLeaseHandle:
        limit = self._limit(operation_class)
        now = _utc_now()
        lease_id = uuid4()
        async with SessionLocal() as session:
            async with session.begin():
                await self._lock_token(session, token_id)
                bucket = await session.scalar(
                    select(MCPRateLimitBucket).where(
                        MCPRateLimitBucket.token_id == token_id,
                        MCPRateLimitBucket.operation_class == operation_class,
                    ).with_for_update()
                )
                if bucket is None:
                    session.add(MCPRateLimitBucket(
                        token_id=token_id,
                        operation_class=operation_class,
                        window_started_at=now,
                        request_count=1,
                    ))
                else:
                    started_at = _aware(bucket.window_started_at)
                    if now - started_at >= self.window:
                        bucket.window_started_at = now
                        bucket.request_count = 1
                    elif bucket.request_count >= limit:
                        retry_after = math.ceil((started_at + self.window - now).total_seconds())
                        raise MCPRateLimitExceeded(operation_class, retry_after)
                    else:
                        bucket.request_count += 1
                await session.execute(delete(MCPRequestLease).where(
                    MCPRequestLease.token_id == token_id,
                    MCPRequestLease.expires_at <= now,
                ))
                active = int(await session.scalar(select(func.count(MCPRequestLease.id)).where(
                    MCPRequestLease.token_id == token_id,
                )) or 0)
                if active >= self.max_concurrent:
                    earliest = await session.scalar(select(func.min(MCPRequestLease.expires_at)).where(
                        MCPRequestLease.token_id == token_id,
                    ))
                    retry_after = math.ceil((_aware(earliest) - now).total_seconds()) if earliest else 1
                    raise MCPRateLimitExceeded("concurrency", retry_after, concurrency=True)
                session.add(MCPRequestLease(
                    id=lease_id,
                    token_id=token_id,
                    expires_at=now + self.lease_ttl,
                ))
        return _DatabaseLease(lease_id)

    async def _lock_token(self, session, token_id: UUID) -> None:
        token = await session.scalar(
            select(ProjectMCPToken).where(ProjectMCPToken.id == token_id).with_for_update()
        )
        if token is None:
            raise RuntimeError("MCP token was revoked during request admission")

    def _limit(self, operation_class: str) -> int:
        try:
            return self.limits[operation_class]
        except KeyError as exc:
            raise ValueError(f"Unknown MCP operation class: {operation_class}") from exc


def build_mcp_rate_limiter() -> MCPRateLimiter:
    if settings.mcp_rate_limit_backend == "postgres":
        return PostgresMCPRateLimiter()
    return LocalMCPRateLimiter()


mcp_rate_limiter = build_mcp_rate_limiter()
