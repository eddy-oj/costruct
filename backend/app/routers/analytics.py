from __future__ import annotations

import asyncio
import re
from time import monotonic

from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..auth_rate_limit import client_address
from ..database import get_session
from ..dependencies import bearer
from ..security import decode_token
from ..models import ProductAnalyticsEvent, SitePageView
from ..schemas import ProductAnalyticsEventCreate, SitePageViewCreate

router = APIRouter(prefix="/analytics", tags=["privacy-minimised analytics"])


class AggregateAdmissionLimit:
    """Protect the anonymous endpoint without retaining or deriving client identity."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._window_started = monotonic()
        self._count = 0

    async def admit(self) -> bool:
        async with self._lock:
            now = monotonic()
            if now - self._window_started >= 60:
                self._window_started = now
                self._count = 0
            if self._count >= settings.analytics_events_per_minute:
                return False
            self._count += 1
            return True


admission = AggregateAdmissionLimit()
page_view_admission = AggregateAdmissionLimit()


@router.post("/events", status_code=status.HTTP_202_ACCEPTED)
async def record_product_event(
    payload: ProductAnalyticsEventCreate,
    session: AsyncSession = Depends(get_session),
) -> dict[str, bool]:
    if not await admission.admit():
        raise HTTPException(status_code=429, detail={"code": "analytics_capacity_reached"})
    session.add(ProductAnalyticsEvent(
        event_name=payload.event_name,
        surface=payload.surface,
    ))
    await session.commit()
    return {"accepted": True}


# The user agent sorts a view into bot/human and mobile/desktop and is kept,
# truncated, alongside the IP address for traffic monitoring.
_BOT_AGENT = re.compile(
    r"bot|crawl|spider|slurp|headless|lighthouse|preview|monitor|uptime|pingdom|"
    r"python|curl|wget|httpclient|facebookexternalhit|embedly|playwright|puppeteer|phantom",
    re.IGNORECASE,
)
_MOBILE_AGENT = re.compile(r"Mobi|Android|iPhone|iPad|iPod", re.IGNORECASE)
_HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_CAMPAIGN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,59}$")


def page_view_source(raw: str | None) -> str | None:
    """Keep only a bare referring host or campaign tag; drop anything else."""
    if not raw:
        return None
    value = raw.strip().lower()
    value = value.removeprefix("www.")
    return value if len(value) <= 120 and (_HOSTNAME.match(value) or _CAMPAIGN.match(value)) else None


def signed_in_user_id(credentials: HTTPAuthorizationCredentials | None) -> UUID | None:
    """The visitor's account when a valid access token was sent, else None."""
    if not credentials:
        return None
    try:
        return UUID(decode_token(credentials.credentials, "access")["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        return None


@router.post("/page-views", status_code=status.HTTP_202_ACCEPTED)
async def record_page_view(
    payload: SitePageViewCreate,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, bool]:
    if not await page_view_admission.admit():
        raise HTTPException(status_code=429, detail={"code": "analytics_capacity_reached"})
    agent = request.headers.get("user-agent", "")
    ip_address = client_address(request)
    session.add(SitePageView(
        path=payload.path,
        source=page_view_source(payload.source) if payload.entrance else None,
        entrance=payload.entrance,
        device="mobile" if _MOBILE_AGENT.search(agent) else "desktop",
        is_bot=not agent or bool(_BOT_AGENT.search(agent)),
        ip_address=None if ip_address == "unknown" else ip_address[:45],
        user_agent=agent[:300] or None,
        consent=payload.consent,
        user_id=signed_in_user_id(credentials),
    ))
    await session.commit()
    return {"accepted": True}
