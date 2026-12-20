from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import socket
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator
from uuid import uuid4

from sqlalchemy import and_, delete, exists, or_, select, text, update

from . import billing
from .ai_cost_monitoring import sync_due_ai_provider_costs
from .config import settings
from .database import SessionLocal, engine
from .models import (
    AccountActionToken,
    AuthRateLimitBucket,
    BillingWebhookEvent,
    CanvasEdge,
    CanvasNode,
    DataRightsRequest,
    DefinitionPlacementBinding,
    IdempotencyRecord,
    MCPRateLimitBucket,
    MCPRequestLease,
    OperationalWorker,
    Organization,
    OrganizationSubscription,
    PlatformAuditEvent,
    ProductAnalyticsEvent,
    SitePageView,
    ProjectInvitation,
    ProjectPresenceLease,
    RefreshSession,
    TimelinePlacement,
)

logger = logging.getLogger("costruct.scheduler")

SCHEDULER_VERSION = "0.1.0"
SCHEDULER_LOCK_KEY = 1_173_904_221


@dataclass(frozen=True)
class BillingReconciliationResult:
    considered: int = 0
    succeeded: int = 0
    changed: int = 0
    failed: int = 0


@dataclass(frozen=True)
class SchedulerCycleResult:
    billing: BillingReconciliationResult
    ai_costs: dict[str, Any]
    cleanup: dict[str, int]
    lock_acquired: bool = True


@asynccontextmanager
async def scheduler_lock() -> AsyncIterator[bool]:
    """Allow one scheduler cycle across replicas without another coordination table."""
    if engine.dialect.name != "postgresql":
        yield True
        return
    async with engine.connect() as connection:
        acquired = bool(await connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
        ))
        try:
            yield acquired
        finally:
            if acquired:
                await connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )


async def reconcile_due_subscriptions(*, now: datetime | None = None) -> BillingReconciliationResult:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=settings.scheduler_billing_stale_minutes)
    async with SessionLocal() as session:
        due = list((await session.execute(
            select(
                OrganizationSubscription.organization_id,
                OrganizationSubscription.stripe_subscription_id,
                OrganizationSubscription.stripe_checkout_session_id,
            )
            .where(
                OrganizationSubscription.mode == settings.stripe_mode,
                or_(
                    OrganizationSubscription.stripe_subscription_id.is_not(None),
                    and_(
                        OrganizationSubscription.stripe_checkout_session_id.is_not(None),
                        OrganizationSubscription.status.in_(("checkout_pending", "checkout_completed")),
                    ),
                ),
                or_(
                    OrganizationSubscription.last_synced_at.is_(None),
                    OrganizationSubscription.last_synced_at < cutoff,
                ),
            )
            .order_by(
                OrganizationSubscription.last_synced_at.asc().nullsfirst(),
                OrganizationSubscription.organization_id,
            )
            .limit(settings.scheduler_billing_batch_size)
        )).all())

    succeeded = 0
    changed = 0
    failed = 0
    for organization_id, subscription_id, checkout_session_id in due:
        try:
            current = await (
                billing.retrieve_subscription(str(subscription_id))
                if subscription_id
                else billing.retrieve_checkout_session(str(checkout_session_id))
            )
            async with SessionLocal() as session:
                organization = await session.get(Organization, organization_id)
                local = await session.scalar(select(OrganizationSubscription).where(
                    OrganizationSubscription.organization_id == organization_id,
                    OrganizationSubscription.mode == settings.stripe_mode,
                ))
                if not organization or not local:
                    continue
                before = (organization.plan_key, organization.plan_source, local.status)
                event = {
                    "id": f"scheduled-{uuid4().hex}",
                    "type": "customer.subscription.updated" if subscription_id else "checkout.session.completed",
                    "created": int(now.timestamp()),
                    "livemode": settings.stripe_mode == "live",
                }
                if subscription_id:
                    await billing.apply_subscription_state(session, event, current)
                else:
                    metadata = billing.as_dict(current.get("metadata") or {})
                    if (
                        billing.stripe_id(current) != str(checkout_session_id)
                        or bool(current.get("livemode")) != (settings.stripe_mode == "live")
                        or str(metadata.get("organization_id") or "") != str(organization_id)
                    ):
                        raise billing.BillingReconciliationError("Checkout Session does not match local billing state")
                    checkout_status = str(current.get("status") or "")
                    if checkout_status == "complete":
                        await billing.apply_checkout_event(session, event, current)
                    elif checkout_status == "expired":
                        local.status = "checkout_expired"
                        local.checkout_expires_at = billing.from_unix(current.get("expires_at"))
                        local.last_synced_at = now
                    else:
                        local.last_synced_at = now
                after = (organization.plan_key, organization.plan_source, local.status)
                if after != before:
                    changed += 1
                    session.add(PlatformAuditEvent(
                        actor_id=None,
                        event_type="platform.billing_reconciled",
                        entity_type="organization",
                        entity_id=organization.id,
                        data={
                            "source": "scheduler",
                            "mode": settings.stripe_mode,
                            "from": {"plan": before[0], "plan_source": before[1], "status": before[2]},
                            "to": {"plan": after[0], "plan_source": after[1], "status": after[2]},
                        },
                    ))
                await session.commit()
                succeeded += 1
        except Exception as exc:
            failed += 1
            logger.error(
                "Scheduled billing reconciliation failed: organization_id=%s error_type=%s",
                organization_id,
                type(exc).__name__,
            )
    return BillingReconciliationResult(
        considered=len(due), succeeded=succeeded, changed=changed, failed=failed
    )


async def cleanup_operational_state(
    *,
    now: datetime | None = None,
    current_worker_id: str = "",
) -> dict[str, int]:
    """Delete only expired operational state; governance and project records are retained."""
    now = now or datetime.now(timezone.utc)
    auth_cutoff = now - timedelta(days=settings.scheduler_auth_retention_days)
    webhook_cutoff = now - timedelta(days=settings.scheduler_webhook_retention_days)
    worker_cutoff = now - timedelta(days=settings.scheduler_worker_retention_days)
    analytics_cutoff = now - timedelta(days=settings.analytics_retention_days)
    page_view_cutoff = now - timedelta(days=settings.site_page_view_retention_days)
    data_rights_cutoff = now - timedelta(days=settings.data_rights_retention_days)
    soft_delete_cutoff = now - timedelta(days=settings.scheduler_soft_delete_retention_days)
    rate_cutoff = now - timedelta(days=1)
    counts: dict[str, int] = {}

    async with SessionLocal() as session:
        statements = {
            "project_presence_leases": delete(ProjectPresenceLease).where(
                ProjectPresenceLease.last_seen_at < now - timedelta(seconds=90)
            ),
            "mcp_request_leases": delete(MCPRequestLease).where(MCPRequestLease.expires_at < now),
            "mcp_rate_buckets": delete(MCPRateLimitBucket).where(
                MCPRateLimitBucket.window_started_at < rate_cutoff
            ),
            "auth_rate_buckets": delete(AuthRateLimitBucket).where(
                AuthRateLimitBucket.window_started_at < rate_cutoff
            ),
            "idempotency_records": delete(IdempotencyRecord).where(IdempotencyRecord.expires_at < now),
            "account_action_tokens": delete(AccountActionToken).where(or_(
                AccountActionToken.expires_at < auth_cutoff,
                AccountActionToken.used_at < auth_cutoff,
            )),
            "refresh_sessions": delete(RefreshSession).where(or_(
                RefreshSession.expires_at < auth_cutoff,
                RefreshSession.revoked_at < auth_cutoff,
            )),
            "project_invitations": delete(ProjectInvitation).where(or_(
                ProjectInvitation.expires_at < auth_cutoff,
                ProjectInvitation.accepted_at < auth_cutoff,
                ProjectInvitation.revoked_at < auth_cutoff,
            )),
            "billing_webhooks": delete(BillingWebhookEvent).where(
                BillingWebhookEvent.status.in_(("succeeded", "ignored", "rejected")),
                BillingWebhookEvent.processed_at < webhook_cutoff,
            ),
            "product_analytics": delete(ProductAnalyticsEvent).where(
                ProductAnalyticsEvent.created_at < analytics_cutoff
            ),
            "site_page_views": delete(SitePageView).where(SitePageView.created_at < page_view_cutoff),
            "data_rights_requests": delete(DataRightsRequest).where(
                DataRightsRequest.status.in_(("fulfilled", "rejected", "cancelled")),
                DataRightsRequest.resolved_at < data_rights_cutoff,
            ),
            "operational_workers": delete(OperationalWorker).where(
                OperationalWorker.last_seen_at < worker_cutoff,
                OperationalWorker.worker_id != current_worker_id,
            ),
        }
        for name, statement in statements.items():
            result = await session.execute(statement)
            counts[name] = max(0, int(result.rowcount or 0))

        expired_node_ids = select(CanvasNode.id).where(
            CanvasNode.deleted_at.is_not(None),
            CanvasNode.deleted_at < soft_delete_cutoff,
        )
        project_cleanup = {
            "soft_deleted_canvas_edges": delete(CanvasEdge).where(
                CanvasEdge.deleted_at.is_not(None),
                CanvasEdge.deleted_at < soft_delete_cutoff,
            ),
            "soft_deleted_definition_bindings": delete(DefinitionPlacementBinding).where(
                DefinitionPlacementBinding.canvas_node_id.in_(expired_node_ids)
            ),
            "soft_deleted_timeline_placements": delete(TimelinePlacement).where(
                TimelinePlacement.canvas_node_id.in_(expired_node_ids)
            ),
        }
        for name, statement in project_cleanup.items():
            result = await session.execute(statement)
            counts[name] = max(0, int(result.rowcount or 0))
        await session.execute(update(CanvasNode).where(
            CanvasNode.deleted_at.is_not(None),
            CanvasNode.deleted_at < soft_delete_cutoff,
            CanvasNode.parent_node_id.in_(expired_node_ids),
        ).values(parent_node_id=None))
        result = await session.execute(delete(CanvasNode).where(
            CanvasNode.deleted_at.is_not(None),
            CanvasNode.deleted_at < soft_delete_cutoff,
            ~exists(select(CanvasEdge.id).where(or_(
                CanvasEdge.source_node_id == CanvasNode.id,
                CanvasEdge.target_node_id == CanvasNode.id,
            ))),
            ~CanvasNode.id.in_(select(CanvasNode.parent_node_id).where(
                CanvasNode.parent_node_id.is_not(None)
            )),
        ))
        counts["soft_deleted_canvas_nodes"] = max(0, int(result.rowcount or 0))
        await session.commit()
    return counts


class Scheduler:
    def __init__(self, *, worker_id: str, interval_seconds: int) -> None:
        self.worker_id = worker_id
        self.interval_seconds = interval_seconds
        self.started_at = datetime.now(timezone.utc)
        self.stop_event = asyncio.Event()

    async def run_cycle(self) -> SchedulerCycleResult:
        async with scheduler_lock() as acquired:
            if not acquired:
                await self._heartbeat("online", 0, {"last_cycle": "replica_lock_not_acquired"})
                return SchedulerCycleResult(
                    billing=BillingReconciliationResult(), ai_costs={}, cleanup={}, lock_acquired=False
                )
            await self._heartbeat("online", 1, {"last_cycle": "running"})
            billing_result = await reconcile_due_subscriptions()
            ai_cost_result = await sync_due_ai_provider_costs()
            cleanup_result = await cleanup_operational_state(current_worker_id=self.worker_id)
            details: dict[str, Any] = {
                "last_cycle": "completed",
                "billing": asdict(billing_result),
                "ai_costs": ai_cost_result,
                "cleanup": cleanup_result,
            }
            await self._heartbeat("online", 0, details)
            return SchedulerCycleResult(
                billing=billing_result, ai_costs=ai_cost_result, cleanup=cleanup_result
            )

    async def run(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    await self.run_cycle()
                except Exception as exc:
                    logger.error("Scheduler cycle failed: error_type=%s", type(exc).__name__)
                    await self._heartbeat(
                        "error",
                        0,
                        {"last_cycle": "failed", "error_type": type(exc).__name__},
                        suppress_errors=True,
                    )
                await self._wait()
        finally:
            await self._heartbeat("stopping", 0, {"last_cycle": "stopping"}, suppress_errors=True)

    async def _heartbeat(
        self,
        status: str,
        active_jobs: int,
        details: dict[str, Any],
        *,
        suppress_errors: bool = False,
    ) -> None:
        try:
            async with SessionLocal() as session:
                item = await session.get(OperationalWorker, self.worker_id)
                now = datetime.now(timezone.utc)
                if not item:
                    item = OperationalWorker(
                        worker_id=self.worker_id,
                        kind="scheduler",
                        started_at=self.started_at,
                        last_seen_at=now,
                    )
                    session.add(item)
                item.status = status
                item.capacity = 1
                item.active_jobs = active_jobs
                item.provider = "stripe"
                item.model_name = ""
                item.version = SCHEDULER_VERSION
                item.details = details
                item.last_seen_at = now
                await session.commit()
        except Exception:
            if not suppress_errors:
                raise

    async def _wait(self) -> None:
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=self.interval_seconds)
        except TimeoutError:
            pass


async def _run_main(*, once: bool) -> None:
    settings.require_scheduler_configuration()
    scheduler = Scheduler(
        worker_id=f"scheduler-{socket.gethostname()}"[:160],
        interval_seconds=settings.scheduler_interval_seconds,
    )
    if once:
        await scheduler.run_cycle()
        return
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(name, scheduler.stop_event.set)
    await scheduler.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Costruct billing reconciliation and cleanup")
    parser.add_argument("--check", action="store_true", help="validate scheduler configuration and exit")
    parser.add_argument("--once", action="store_true", help="run one scheduler cycle and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.check:
        settings.require_scheduler_configuration()
        return
    asyncio.run(_run_main(once=args.once))


if __name__ == "__main__":
    main()
