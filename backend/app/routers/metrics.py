from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_session
from ..metrics import (
    AI_COST_RECONCILIATION_DRIFT,
    AI_COST_SYNC_AGE_SECONDS,
    AI_MONTHLY_BUDGET_RATIO,
    QUEUE_DEPTH,
    REALTIME_STATE,
    WORKER_ACTIVE_JOBS,
    WORKER_CAPACITY,
    WORKERS,
    render_metrics,
)
from ..ai_cost_monitoring import cost_monitoring_metric_values
from ..models import AgentRun, BillingWebhookEvent, DataRightsRequest, MCPRequestLease, OperationalWorker, SupportTicket
from ..websocket_manager import connections

router = APIRouter(tags=["operations metrics"])
REALTIME_STATES = ("local", "starting", "healthy", "degraded", "stopped")


def require_metrics_token(authorization: str = Header(default="")) -> None:
    configured = settings.metrics_bearer_token
    if not configured:
        raise HTTPException(status_code=404, detail="Not found")
    expected = f"Bearer {configured.get_secret_value()}"
    if not secrets.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid metrics credential",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.get("/metrics", dependencies=[Depends(require_metrics_token)])
async def metrics(session: AsyncSession = Depends(get_session)) -> Response:
    now = datetime.now(timezone.utc)
    worker_cutoff = now - timedelta(seconds=90)
    queue_values = {
        "agent_queued": await session.scalar(select(func.count(AgentRun.id)).where(AgentRun.status == "queued")),
        "agent_active": await session.scalar(select(func.count(AgentRun.id)).where(AgentRun.status.in_(("leased", "running")))),
        "mcp_active": await session.scalar(select(func.count(MCPRequestLease.id)).where(MCPRequestLease.expires_at > now)),
        "billing_failed": await session.scalar(select(func.count(BillingWebhookEvent.id)).where(BillingWebhookEvent.status == "failed")),
        "ai_billing_reconciliation": await session.scalar(select(func.count(AgentRun.id)).where(
            AgentRun.error.like("billing_reconciliation_required:%"),
        )),
        "support_open": await session.scalar(select(func.count(SupportTicket.id)).where(SupportTicket.status.not_in(("resolved", "closed")))),
        "privacy_open": await session.scalar(select(func.count(DataRightsRequest.id)).where(DataRightsRequest.status.in_(("submitted", "in_review", "waiting_on_requester")))),
    }
    for name, value in queue_values.items():
        QUEUE_DEPTH.labels(queue=name).set(int(value or 0))

    workers = list(await session.scalars(select(OperationalWorker)))
    for kind in ("agent", "scheduler"):
        online = [
            worker for worker in workers
            if worker.kind == kind and worker.status == "online" and worker.last_seen_at.replace(
                tzinfo=worker.last_seen_at.tzinfo or timezone.utc
            ) > worker_cutoff
        ]
        WORKERS.labels(kind=kind, state="online").set(len(online))
        WORKERS.labels(kind=kind, state="stale").set(
            sum(1 for worker in workers if worker.kind == kind) - len(online)
        )
        WORKER_CAPACITY.labels(kind=kind).set(sum(worker.capacity for worker in online))
        WORKER_ACTIVE_JOBS.labels(kind=kind).set(sum(worker.active_jobs for worker in online))

    realtime_status = connections.fanout.status
    for state in REALTIME_STATES:
        REALTIME_STATE.labels(state=state).set(1 if state == realtime_status else 0)
    ai_costs = await cost_monitoring_metric_values(session, now=now)
    AI_MONTHLY_BUDGET_RATIO.set(ai_costs["budget_ratio"])
    reconciled = {item["provider"]: item for item in ai_costs["providers"]}
    for provider in ("openai", "anthropic"):
        item = reconciled.get(provider)
        if not item:
            AI_COST_SYNC_AGE_SECONDS.labels(provider=provider).set(0)
            AI_COST_RECONCILIATION_DRIFT.labels(provider=provider).set(0)
            continue
        completed = item.get("last_synced_at")
        if completed:
            value = datetime.fromisoformat(str(completed).replace("Z", "+00:00"))
            AI_COST_SYNC_AGE_SECONDS.labels(provider=provider).set(
                max(0, (now - value).total_seconds())
            )
        else:
            AI_COST_SYNC_AGE_SECONDS.labels(provider=provider).set(float("inf"))
        AI_COST_RECONCILIATION_DRIFT.labels(provider=provider).set(1 if item["drift"] else 0)
    return Response(
        content=render_metrics(),
        headers={"Content-Type": CONTENT_TYPE_LATEST, "Cache-Control": "no-store"},
    )
