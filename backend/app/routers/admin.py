from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, literal, or_, select, text, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_model_catalog import ModelCatalogError, normalize_pricing_rates
from ..billing import sync_manual_licence
from ..config import settings
from ..database import get_session
from ..dependencies import require_platform_admin
from ..entitlements import active_entitlement_override, effective_plan_key, organization_ai_usage_totals, organization_view
from ..models import AIConversation, AIMessage, AIModelPricing, AIPlatformConfiguration, AISkill, AgentRun, BillingWebhookEvent, Board, CreditBalance, CreditPack, CreditReservation, CreditTransaction, DataRightsRequest, MCPRequestLease, ModelObject, OperationalWorker, Organization, OrganizationMembership, OrganizationSubscription, PlatformAuditEvent, ProductAnalyticsEvent, Project, ProjectAIConfiguration, ProjectChangeProposal, ProjectDocument, ProjectMCPToken, ProjectMembership, ProjectVersion, RefreshSession, SelfHostedLicence, SitePageView, SocialIdentity, SubscriptionPrice, SubscriptionTier, SupportTicket, User
from ..schemas import AdminCreditAdjustment, AdminDataObjectMutation, EntitlementOverrideClear, EntitlementOverridePut, PlatformOrganizationPatch, PlatformUserPatch, SuperAdminTransfer
from ..serialization import model_dict
from ..websocket_manager import connections

router = APIRouter(prefix="/admin", tags=["platform administration"])

ADMIN_DATA_OBJECTS = {
    "users": ("Users", User, ("id", "email", "display_name", "is_active", "is_platform_admin", "refresh_session_hours_override", "email_verified_at", "created_at", "updated_at"), ("email", "display_name")),
    "social-identities": ("Social identities", SocialIdentity, ("id", "user_id", "provider", "subject", "email", "email_verified", "created_at", "updated_at"), ("email", "provider")),
    "organizations": ("Organisations", Organization, ("id", "name", "plan_key", "plan_source", "created_at", "updated_at"), ("name",)),
    "projects": ("Projects", Project, ("id", "name", "description", "owner_id", "organization_id", "deleted_at", "created_at", "updated_at"), ("name", "description")),
    "boards": ("Boards", Board, ("id", "project_id", "name", "revision", "deleted_at", "created_at", "updated_at"), ("name",)),
    "model-objects": ("Model objects", ModelObject, ("id", "project_id", "folder_id", "object_type", "name", "deleted_at", "created_at", "updated_at"), ("name", "object_type")),
    "documents": ("Documents and dossiers", ProjectDocument, ("id", "project_id", "model_object_id", "title", "created_by_id", "updated_by_id", "deleted_at", "created_at", "updated_at"), ("title",)),
    "versions": ("Project versions", ProjectVersion, ("id", "project_id", "sequence", "label", "artifact_kind", "trigger_reason", "release_status", "created_by_id", "created_at", "updated_at"), ("label", "release_status")),
    "mcp-tokens": ("MCP access", ProjectMCPToken, ("id", "project_id", "created_by_id", "name", "access_level", "capabilities", "is_active", "expires_at", "last_used_at", "created_at", "updated_at"), ("name", "access_level")),
    "change-proposals": ("Governed proposals", ProjectChangeProposal, ("id", "project_id", "created_by_id", "agent_run_id", "operation", "summary", "status", "decision_by_id", "decided_at", "created_at", "updated_at"), ("operation", "summary", "status")),
    "agent-runs": ("AI agent runs", AgentRun, ("id", "project_id", "created_by_id", "title", "status", "provider", "model_name", "attempt", "max_attempts", "credit_budget", "progress", "started_at", "finished_at", "created_at", "updated_at"), ("title", "status", "provider", "model_name")),
    "ai-conversations": ("AI conversations", AIConversation, ("id", "project_id", "created_by_id", "active_board_id", "title", "mode", "archived_at", "created_at", "updated_at"), ("title", "mode")),
    "ai-messages": ("AI messages", AIMessage, ("id", "conversation_id", "project_id", "created_by_id", "agent_run_id", "role", "status", "created_at", "updated_at"), ("role", "status")),
    "ai-skills": ("AI skills", AISkill, ("id", "project_id", "owner_id", "scope", "name", "description", "is_active", "created_at", "updated_at"), ("name", "description", "scope")),
    "ai-platform-configuration": ("AI platform configuration", AIPlatformConfiguration, ("id", "is_enabled", "provider", "model_name", "support_model_name", "reasoning_effort", "max_credit_budget", "allow_file_uploads", "updated_by_id", "created_at", "updated_at"), ("provider", "model_name", "support_model_name")),
    "project-ai-configuration": ("Project AI configuration", ProjectAIConfiguration, ("id", "project_id", "is_enabled", "default_mode", "allowed_modes", "max_credit_budget", "updated_by_id", "created_at", "updated_at"), ("default_mode",)),
    "subscription-tiers": ("Subscription tiers", SubscriptionTier, ("id", "ref_name", "mode", "name", "price_monthly_usd", "price_yearly_usd", "max_projects", "max_viewers_per_project", "included_editor_seats", "per_seat_price_monthly_usd", "stripe_product_id", "stripe_monthly_price_id", "stripe_yearly_price_id", "stripe_per_seat_price_id", "is_public", "sort_order", "updated_at"), ("ref_name", "name", "mode")),
    "subscription-prices": ("Subscription prices", SubscriptionPrice, ("id", "mode", "catalog_version", "plan_key", "deployment_type", "billing_cycle", "amount_usd", "currency", "stripe_product_id", "stripe_price_id", "is_public", "updated_at"), ("plan_key", "deployment_type", "catalog_version", "stripe_price_id")),
    "self-hosted-licences": ("Self-hosted licences", SelfHostedLicence, ("id", "organization_id", "mode", "source", "plan_key", "billing_cycle", "editor_allowance", "update_channel", "status", "stripe_subscription_id", "updates_covered_until", "last_covered_release", "lapsed_at", "created_at", "updated_at"), ("plan_key", "status", "stripe_subscription_id")),
    "credit-packs": ("AI credit packs", CreditPack, ("id", "name", "mode", "credit_amount_usd", "price_usd", "stripe_product_id", "stripe_price_id", "is_active", "sort_order", "updated_at"), ("name", "mode")),
    "credit-balances": ("AI credit balances", CreditBalance, ("id", "organization_id", "balance", "reserved", "lifetime_purchased", "lifetime_consumed", "updated_at"), ("organization_id",)),
    "credit-transactions": ("AI credit ledger", CreditTransaction, ("id", "organization_id", "user_id", "transaction_type", "amount", "balance_after", "description", "reference_id", "metadata_values", "created_at"), ("transaction_type", "description", "reference_id")),
    "credit-reservations": ("AI credit reservations", CreditReservation, ("id", "organization_id", "user_id", "reference_id", "reserved_amount", "settled_amount", "status", "expires_at", "metadata_values", "created_at", "updated_at"), ("reference_id", "status")),
    "ai-model-pricing": ("AI model pricing", AIModelPricing, ("id", "provider", "model_id", "service_tier", "rates", "currency", "source", "effective_from", "effective_to", "is_active", "notes", "created_at", "updated_at"), ("provider", "model_id", "service_tier")),
    "support-tickets": ("Support tickets", SupportTicket, ("id", "organization_id", "created_by_id", "assigned_to_id", "requester_email", "subject", "status", "priority", "resolved_at", "created_at", "updated_at"), ("requester_email", "subject", "status")),
}

ADMIN_DATA_OBJECT_MUTATIONS = {
    "ai-skills": {
        "operations": ["create", "update", "delete"],
        "create_fields": ["project_id", "owner_id", "scope", "name", "description", "instructions", "is_active"],
        "update_fields": ["name", "description", "instructions", "is_active"],
    },
    "ai-model-pricing": {
        "operations": ["create", "update", "delete"],
        "create_fields": ["provider", "model_id", "service_tier", "rates", "source", "effective_from", "effective_to", "is_active", "notes"],
        "update_fields": ["rates", "source", "effective_to", "is_active", "notes"],
    },
}


def comparable_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def admin_user_view(user: User) -> dict:
    return model_dict(user, "id", "email", "display_name", "is_active", "is_platform_admin", "refresh_session_hours_override", "created_at", "updated_at")


@router.get("/data-objects")
async def platform_data_object_catalogue(
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict]:
    result = []
    for key, (label, model, fields, _search_fields) in ADMIN_DATA_OBJECTS.items():
        result.append({
            "key": key,
            "label": label,
            "count": int(await session.scalar(select(func.count()).select_from(model)) or 0),
            "columns": list(fields),
            "mutations": ADMIN_DATA_OBJECT_MUTATIONS.get(key),
        })
    return result


@router.get("/data-objects/{object_key}")
async def platform_data_object_rows(
    object_key: str,
    query: str = "",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    definition = ADMIN_DATA_OBJECTS.get(object_key)
    if definition is None:
        raise HTTPException(status_code=404, detail="Administrative data object not found")
    label, model, fields, search_fields = definition
    conditions = []
    if query.strip():
        pattern = f"%{query.strip().lower()}%"
        conditions.append(
            func.lower(getattr(model, search_fields[0])).like(pattern)
            if len(search_fields) == 1 else
            func.lower(getattr(model, search_fields[0])).like(pattern) |
            func.lower(getattr(model, search_fields[1])).like(pattern)
        )
        for field in search_fields[2:]:
            conditions[0] = conditions[0] | func.lower(getattr(model, field)).like(pattern)
    total = int(await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)
    order_column = getattr(model, "created_at", getattr(model, "id"))
    rows = list(await session.scalars(
        select(model).where(*conditions).order_by(order_column.desc()).offset(offset).limit(limit)
    ))
    return {
        "key": object_key,
        "label": label,
        "columns": list(fields),
        "total": total,
        "offset": offset,
        "limit": limit,
        "rows": [model_dict(row, *fields) for row in rows],
        "mutations": ADMIN_DATA_OBJECT_MUTATIONS.get(object_key),
    }


def ai_skill_mutation_values(values: dict, *, creating: bool) -> dict:
    allowed = set(ADMIN_DATA_OBJECT_MUTATIONS["ai-skills"]["create_fields" if creating else "update_fields"])
    if any(key not in allowed for key in values):
        raise HTTPException(status_code=422, detail="This field is not allowlisted for AI skill administration")
    result = dict(values)
    if creating:
        for required in ("project_id", "owner_id", "scope", "name", "instructions"):
            if required not in result:
                raise HTTPException(status_code=422, detail=f"{required} is required")
        try:
            result["project_id"] = UUID(str(result["project_id"]))
            result["owner_id"] = UUID(str(result["owner_id"]))
        except ValueError as error:
            raise HTTPException(status_code=422, detail="Project and owner IDs must be UUIDs") from error
        if result["scope"] not in {"project", "user"}:
            raise HTTPException(status_code=422, detail="AI skill scope must be project or user")
    for field, maximum in (("name", 120), ("description", 500), ("instructions", 20_000)):
        if field in result:
            result[field] = str(result[field]).strip()
            if (field in {"name", "instructions"} and not result[field]) or len(result[field]) > maximum:
                raise HTTPException(status_code=422, detail=f"Invalid AI skill {field}")
    if "is_active" in result:
        result["is_active"] = bool(result["is_active"])
    return result


def ai_pricing_mutation_values(values: dict, *, creating: bool) -> dict:
    allowed = set(ADMIN_DATA_OBJECT_MUTATIONS["ai-model-pricing"]["create_fields" if creating else "update_fields"])
    if any(key not in allowed for key in values):
        raise HTTPException(status_code=422, detail="This field is not allowlisted for AI pricing administration")
    result = dict(values)
    if creating:
        for required in ("provider", "model_id", "rates", "effective_from"):
            if required not in result:
                raise HTTPException(status_code=422, detail=f"{required} is required")
        result["provider"] = str(result["provider"]).strip().lower()
        result["model_id"] = str(result["model_id"]).strip()
        result["service_tier"] = str(result.get("service_tier") or "standard").strip()
        if not result["provider"] or not result["model_id"] or not result["service_tier"]:
            raise HTTPException(status_code=422, detail="Provider, model and service tier are required")
    if "rates" in result:
        try:
            result["rates"] = normalize_pricing_rates(result["rates"])
        except ModelCatalogError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    for field in ("effective_from", "effective_to"):
        if field in result and result[field] is not None:
            try:
                result[field] = datetime.fromisoformat(str(result[field]).replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"{field} must be an ISO datetime") from exc
    if "is_active" in result:
        result["is_active"] = bool(result["is_active"])
    for field, maximum in (("source", 80), ("notes", 10_000)):
        if field in result:
            result[field] = str(result[field]).strip()[:maximum]
    return result


@router.post("/data-objects/{object_key}", status_code=201)
async def create_platform_data_object(
    object_key: str,
    payload: AdminDataObjectMutation,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    if object_key not in {"ai-skills", "ai-model-pricing"}:
        raise HTTPException(status_code=405, detail="This data object is read-only in the administrative browser")
    if object_key == "ai-skills":
        values = ai_skill_mutation_values(payload.values, creating=True)
        if not await session.scalar(select(Project.id).where(Project.id == values["project_id"], Project.deleted_at.is_(None))):
            raise HTTPException(status_code=422, detail="Project not found")
        if not await session.scalar(select(User.id).where(User.id == values["owner_id"])):
            raise HTTPException(status_code=422, detail="Owner not found")
        row = AISkill(**values)
    else:
        values = ai_pricing_mutation_values(payload.values, creating=True)
        row = AIModelPricing(**values, currency="USD")
    session.add(row)
    await session.flush()
    session.add(PlatformAuditEvent(actor_id=admin.id, event_type="platform.data_object_created", entity_type=object_key.replace("-", "_"), entity_id=row.id, data={"object_key": object_key}))
    await session.commit()
    await session.refresh(row)
    return model_dict(row, *ADMIN_DATA_OBJECTS[object_key][2])


@router.patch("/data-objects/{object_key}/{row_id}")
async def patch_platform_data_object(
    object_key: str,
    row_id: UUID,
    payload: AdminDataObjectMutation,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    if object_key not in {"ai-skills", "ai-model-pricing"}:
        raise HTTPException(status_code=405, detail="This data object is read-only in the administrative browser")
    model = AISkill if object_key == "ai-skills" else AIModelPricing
    row = await session.scalar(select(model).where(model.id == row_id).with_for_update())
    if not row:
        label = "AI skill" if object_key == "ai-skills" else "AI model pricing row"
        raise HTTPException(status_code=404, detail=f"{label} not found")
    values = ai_skill_mutation_values(payload.values, creating=False) if object_key == "ai-skills" else ai_pricing_mutation_values(payload.values, creating=False)
    for key, value in values.items():
        setattr(row, key, value)
    session.add(PlatformAuditEvent(actor_id=admin.id, event_type="platform.data_object_updated", entity_type=object_key.replace("-", "_"), entity_id=row.id, data={"object_key": object_key, "fields": list(values)}))
    await session.commit()
    await session.refresh(row)
    return model_dict(row, *ADMIN_DATA_OBJECTS[object_key][2])


@router.delete("/data-objects/{object_key}/{row_id}", status_code=204)
async def delete_platform_data_object(
    object_key: str,
    row_id: UUID,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> None:
    if object_key not in {"ai-skills", "ai-model-pricing"}:
        raise HTTPException(status_code=405, detail="This data object is read-only in the administrative browser")
    model = AISkill if object_key == "ai-skills" else AIModelPricing
    row = await session.scalar(select(model).where(model.id == row_id).with_for_update())
    if not row:
        label = "AI skill" if object_key == "ai-skills" else "AI model pricing row"
        raise HTTPException(status_code=404, detail=f"{label} not found")
    row.is_active = False
    if object_key == "ai-model-pricing" and row.effective_to is None:
        row.effective_to = datetime.now(timezone.utc)
    session.add(PlatformAuditEvent(actor_id=admin.id, event_type="platform.data_object_archived", entity_type=object_key.replace("-", "_"), entity_id=row.id, data={"object_key": object_key}))
    await session.commit()


@router.get("/analytics/summary")
async def platform_analytics_summary(
    days: int = Query(default=30, ge=1, le=90),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await session.execute(
        select(
            ProductAnalyticsEvent.event_name,
            ProductAnalyticsEvent.surface,
            func.count(ProductAnalyticsEvent.id),
        )
        .where(ProductAnalyticsEvent.created_at >= since)
        .group_by(ProductAnalyticsEvent.event_name, ProductAnalyticsEvent.surface)
        .order_by(ProductAnalyticsEvent.event_name, ProductAnalyticsEvent.surface)
    )).all()
    return {
        "days": days,
        "total": sum(int(row[2]) for row in rows),
        "events": [
            {"event_name": row[0], "surface": row[1], "count": int(row[2])}
            for row in rows
        ],
    }


@router.get("/analytics/visits")
async def platform_visit_summary(
    days: int = Query(default=30, ge=1, le=90),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    """Site traffic for every visitor, whatever their optional-analytics choice."""
    today = datetime.now(timezone.utc).date()
    first_day = today - timedelta(days=days - 1)
    since = datetime.combine(first_day, datetime.min.time(), tzinfo=timezone.utc)
    in_window = SitePageView.created_at >= since
    human = and_(in_window, SitePageView.is_bot.is_(False))
    visits = func.sum(case((SitePageView.entrance.is_(True), 1), else_=0))
    view_day = func.date(SitePageView.created_at)
    signup_day = func.date(User.created_at)

    daily = {
        str(row[0]): (int(row[1]), int(row[2] or 0))
        for row in await session.execute(
            select(view_day, func.count(SitePageView.id), visits).where(human).group_by(view_day)
        )
    }
    signups = {
        str(row[0]): int(row[1])
        for row in await session.execute(
            select(signup_day, func.count(User.id)).where(User.created_at >= since).group_by(signup_day)
        )
    }
    series = []
    for offset in range(days):
        day = (first_day + timedelta(days=offset)).isoformat()
        page_views, day_visits = daily.get(day, (0, 0))
        series.append({"date": day, "page_views": page_views, "visits": day_visits, "signups": signups.get(day, 0)})

    pages = (await session.execute(
        select(SitePageView.path, func.count(SitePageView.id), visits)
        .where(human).group_by(SitePageView.path).order_by(func.count(SitePageView.id).desc())
    )).all()
    sources = (await session.execute(
        select(SitePageView.source, func.count(SitePageView.id))
        .where(human, SitePageView.entrance.is_(True))
        .group_by(SitePageView.source).order_by(func.count(SitePageView.id).desc()).limit(10)
    )).all()
    devices = (await session.execute(
        select(SitePageView.device, func.count(SitePageView.id))
        .where(human).group_by(SitePageView.device).order_by(func.count(SitePageView.id).desc())
    )).all()
    bot_page_views = await session.scalar(
        select(func.count(SitePageView.id)).where(in_window, SitePageView.is_bot.is_(True))
    )
    unique_ips = await session.scalar(
        select(func.count(func.distinct(SitePageView.ip_address))).where(human)
    )
    consent_counts = {
        (row[0] or "unrecorded"): int(row[1])
        for row in await session.execute(
            select(SitePageView.consent, func.count(SitePageView.id)).where(human).group_by(SitePageView.consent)
        )
    }
    return {
        "days": days,
        "totals": {
            "page_views": sum(day["page_views"] for day in series),
            "visits": sum(day["visits"] for day in series),
            "signups": sum(day["signups"] for day in series),
            "bot_page_views": int(bot_page_views or 0),
            "unique_ips": int(unique_ips or 0),
        },
        "consent": {
            key: consent_counts.get(key, 0) for key in ("granted", "declined", "unset", "unrecorded")
        },
        "daily": series,
        "pages": [{"path": row[0], "page_views": int(row[1]), "visits": int(row[2] or 0)} for row in pages],
        "sources": [{"source": row[0], "visits": int(row[1])} for row in sources],
        "devices": [{"device": row[0], "page_views": int(row[1])} for row in devices],
    }


@router.get("/analytics/visitors")
async def platform_recent_visitors(
    consent: str = "",
    include_bots: bool = False,
    ip: str = "",
    days: int = Query(default=30, ge=1, le=90),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    """Recent page views with IP address, browser, consent choice and account."""
    if consent not in {"", "granted", "declined", "unset", "unrecorded"}:
        raise HTTPException(status_code=422, detail="Unsupported consent filter")
    since = datetime.now(timezone.utc) - timedelta(days=days)
    conditions = [SitePageView.created_at >= since]
    if not include_bots:
        conditions.append(SitePageView.is_bot.is_(False))
    if consent == "unrecorded":
        conditions.append(SitePageView.consent.is_(None))
    elif consent:
        conditions.append(SitePageView.consent == consent)
    if ip.strip():
        conditions.append(SitePageView.ip_address.like(f"{ip.strip()[:45]}%"))
    total = int(await session.scalar(select(func.count(SitePageView.id)).where(*conditions)) or 0)
    unique_ips = int(await session.scalar(
        select(func.count(func.distinct(SitePageView.ip_address))).where(*conditions)
    ) or 0)
    rows = (await session.execute(
        select(SitePageView, User.email, User.display_name)
        .outerjoin(User, User.id == SitePageView.user_id)
        .where(*conditions)
        .order_by(SitePageView.created_at.desc(), SitePageView.id)
        .offset(offset).limit(limit)
    )).all()
    return {
        "total": total,
        "unique_ips": unique_ips,
        "offset": offset,
        "limit": limit,
        "items": [{
            "id": str(view.id),
            "created_at": view.created_at.isoformat(),
            "ip_address": view.ip_address,
            "consent": view.consent,
            "path": view.path,
            "entrance": view.entrance,
            "source": view.source,
            "device": view.device,
            "is_bot": view.is_bot,
            "user_agent": view.user_agent,
            "user": {"email": email, "display_name": display_name} if email else None,
        } for view, email, display_name in rows],
    }


@router.get("/operations/health")
async def platform_operations_health(
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    started = perf_counter()
    await session.execute(text("SELECT 1"))
    database_latency_ms = round((perf_counter() - started) * 1000, 2)
    schema_revision = "unmanaged"
    try:
        schema_revision = str(await session.scalar(text("SELECT version_num FROM alembic_version")) or "unknown")
    except Exception:
        await session.rollback()
    now = datetime.now(timezone.utc)
    worker_cutoff = now - timedelta(seconds=90)
    queued_agents, active_agents, active_mcp, failed_billing, open_support, open_privacy = (await session.execute(select(
        select(func.count(AgentRun.id)).where(AgentRun.status == "queued").scalar_subquery(),
        select(func.count(AgentRun.id)).where(AgentRun.status.in_(("leased", "running"))).scalar_subquery(),
        select(func.count(MCPRequestLease.id)).where(
            MCPRequestLease.expires_at > now
        ).scalar_subquery(),
        select(func.count(BillingWebhookEvent.id)).where(BillingWebhookEvent.status == "failed").scalar_subquery(),
        select(func.count(SupportTicket.id)).where(
            SupportTicket.status.not_in(("resolved", "closed"))
        ).scalar_subquery(),
        select(func.count(DataRightsRequest.id)).where(
            DataRightsRequest.status.in_(("submitted", "in_review", "waiting_on_requester"))
        ).scalar_subquery(),
    ))).one()
    worker_rows = list(await session.scalars(
        select(OperationalWorker).order_by(OperationalWorker.kind, OperationalWorker.worker_id)
    ))
    online_workers = [
        worker for worker in worker_rows
        if worker.status == "online" and comparable_utc(worker.last_seen_at) > worker_cutoff
    ]
    return {
        "status": "ready",
        "environment": settings.environment,
        "database": {"status": "available", "latency_ms": database_latency_ms, "schema_revision": schema_revision},
        "components": {
            "agent_worker": (
                "healthy" if any(worker.kind == "agent" for worker in online_workers)
                else "not_seen" if settings.agent_worker_secret else "not_configured"
            ),
            "scheduler": (
                "healthy" if any(worker.kind == "scheduler" for worker in online_workers)
                else "not_seen" if settings.stripe_enabled else "not_configured"
            ),
            "realtime": connections.fanout.status,
            "email": "configured" if settings.smtp_host and settings.smtp_from_address else "not_configured",
            "billing": "configured" if settings.stripe_enabled else "not_configured",
        },
        "queues": {
            "agent_queued": int(queued_agents),
            "agent_active": int(active_agents),
            "mcp_active": int(active_mcp),
            "billing_failed": int(failed_billing),
            "support_open": int(open_support),
            "privacy_open": int(open_privacy),
        },
        "workers": {
            "online": len(online_workers),
            "stale": len(worker_rows) - len(online_workers),
            "capacity": sum(worker.capacity for worker in online_workers),
            "active_jobs": sum(worker.active_jobs for worker in online_workers),
            "nodes": [{
                "worker_id": worker.worker_id,
                "kind": worker.kind,
                "status": worker.status if worker in online_workers else "stale",
                "capacity": worker.capacity,
                "active_jobs": worker.active_jobs,
                "provider": worker.provider,
                "model_name": worker.model_name,
                "version": worker.version,
                "last_seen_at": comparable_utc(worker.last_seen_at).isoformat(),
            } for worker in worker_rows],
        },
    }


@router.get("/overview")
async def platform_overview(
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    counts = {}
    for name, model, conditions in (
        ("users", User, ()),
        ("active_users", User, (User.is_active.is_(True),)),
        ("organizations", Organization, ()),
        ("active_subscriptions", OrganizationSubscription, (OrganizationSubscription.status.in_(("active", "trialing", "past_due")),)),
        ("failed_billing_events", BillingWebhookEvent, (BillingWebhookEvent.status == "failed",)),
        ("projects", Project, (Project.deleted_at.is_(None),)),
        ("boards", Board, (Board.deleted_at.is_(None),)),
        ("pending_proposals", ProjectChangeProposal, (ProjectChangeProposal.status == "pending",)),
        ("open_support_tickets", SupportTicket, (SupportTicket.status.not_in(("resolved", "closed")),)),
        ("open_data_rights_requests", DataRightsRequest, (DataRightsRequest.status.in_(("submitted", "in_review", "waiting_on_requester")),)),
    ):
        counts[name] = await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
    recent_events = list(await session.scalars(
        select(PlatformAuditEvent).order_by(PlatformAuditEvent.created_at.desc()).limit(12)
    ))
    return {
        "counts": counts,
        "recent_events": [model_dict(event, "id", "actor_id", "event_type", "entity_type", "entity_id", "data", "created_at") for event in recent_events],
    }


@router.get("/users")
async def platform_users(
    query: str = "",
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict]:
    statement = select(User).order_by(User.created_at.desc()).limit(limit)
    if query.strip():
        pattern = f"%{query.strip().lower()}%"
        statement = statement.where(func.lower(User.email).like(pattern) | func.lower(User.display_name).like(pattern))
    return [admin_user_view(user) for user in await session.scalars(statement)]


def account_associations():
    """Registered-user associations across organisation and live project access."""
    direct = select(
        OrganizationMembership.user_id.label("user_id"),
        OrganizationMembership.organization_id.label("organization_id"),
        literal("organization").label("source"),
        OrganizationMembership.role.label("role"),
        literal(None).label("project_id"),
    )
    owners = select(
        Project.owner_id.label("user_id"),
        Project.organization_id.label("organization_id"),
        literal("project").label("source"),
        literal("owner").label("role"),
        Project.id.label("project_id"),
    ).where(Project.deleted_at.is_(None))
    project_members = select(
        ProjectMembership.user_id.label("user_id"),
        Project.organization_id.label("organization_id"),
        literal("project").label("source"),
        ProjectMembership.role.label("role"),
        Project.id.label("project_id"),
    ).join(Project, Project.id == ProjectMembership.project_id).where(Project.deleted_at.is_(None))
    return union_all(direct, owners, project_members).subquery("account_associations")


@router.get("/accounts/users")
async def platform_account_users(
    query: str = "",
    organization_id: UUID | None = None,
    account_status: str = "",
    association_type: str = "",
    role: str = "",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    if account_status not in {"", "active", "suspended"}:
        raise HTTPException(status_code=422, detail="Unsupported account status")
    if association_type not in {"", "organization", "project"}:
        raise HTTPException(status_code=422, detail="Unsupported association type")
    if role not in {"", "owner", "administrator", "member", "viewer", "editor"}:
        raise HTTPException(status_code=422, detail="Unsupported association role")

    associations = account_associations()
    conditions = []
    if query.strip():
        pattern = f"%{query.strip().lower()}%"
        conditions.append(or_(func.lower(User.email).like(pattern), func.lower(User.display_name).like(pattern)))
    if account_status:
        conditions.append(User.is_active.is_(account_status == "active"))
    if organization_id or association_type or role:
        association_conditions = [associations.c.user_id == User.id]
        if organization_id:
            association_conditions.append(associations.c.organization_id == organization_id)
        if association_type:
            association_conditions.append(associations.c.source == association_type)
        if role:
            association_conditions.append(associations.c.role == role)
        conditions.append(select(literal(1)).where(*association_conditions).exists())

    filtered_ids = select(User.id).where(*conditions).subquery()
    total = int(await session.scalar(select(func.count()).select_from(filtered_ids)) or 0)
    users = list(await session.scalars(
        select(User).where(*conditions).order_by(
            func.lower(User.display_name), func.lower(User.email), User.id,
        ).offset(offset).limit(limit)
    ))
    user_ids = [user.id for user in users]
    grouped: dict[UUID, dict[UUID, dict]] = {user_id: {} for user_id in user_ids}
    if user_ids:
        association_rows = (await session.execute(
            select(
                associations.c.user_id, associations.c.organization_id,
                associations.c.source, associations.c.role, associations.c.project_id,
                Organization.name,
            ).join(Organization, Organization.id == associations.c.organization_id).where(
                associations.c.user_id.in_(user_ids),
                *( [associations.c.organization_id == organization_id] if organization_id else [] ),
            ).order_by(Organization.name, associations.c.organization_id)
        )).all()
        for user_id, org_id, source, association_role, project_id, org_name in association_rows:
            item = grouped[user_id].setdefault(org_id, {
                "organization_id": str(org_id), "organization_name": org_name,
                "organization_role": None, "project_roles": set(),
                "project_ids": set(), "sources": set(),
            })
            item["sources"].add(source)
            if source == "organization":
                item["organization_role"] = association_role
            else:
                item["project_roles"].add(association_role)
                if project_id:
                    item["project_ids"].add(str(project_id))

    items = []
    for user in users:
        item = admin_user_view(user)
        item["associations"] = [{
            **association,
            "project_roles": sorted(association.pop("project_roles")),
            "project_count": len(association.pop("project_ids")),
            "sources": sorted(association.pop("sources")),
        } for association in grouped[user.id].values()]
        items.append(item)
    active_admin_count = int(await session.scalar(select(func.count()).select_from(User).where(
        User.is_active.is_(True), User.is_platform_admin.is_(True),
    )) or 0)
    return {"items": items, "total": total, "offset": offset, "limit": limit, "active_platform_admins": active_admin_count}


@router.patch("/users/{user_id}")
async def patch_platform_user(
    user_id: UUID,
    payload: PlatformUserPatch,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    target = await session.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    changes = payload.model_dump(exclude_unset=True)
    if target.id == admin.id and (changes.get("is_active") is False or changes.get("is_platform_admin") is False):
        raise HTTPException(status_code=422, detail={"code": "cannot_remove_own_admin_access"})
    if changes.get("is_platform_admin") is True and changes.get("is_active", target.is_active) is False:
        raise HTTPException(status_code=422, detail={"code": "active_platform_admin_required"})
    final_admin = changes.get("is_platform_admin", target.is_platform_admin)
    if changes.get("refresh_session_hours_override") is not None and not final_admin:
        raise HTTPException(status_code=422, detail={"code": "session_override_requires_platform_admin"})
    if target.is_platform_admin and (changes.get("is_platform_admin") is False or changes.get("is_active") is False):
        active_admins = list(await session.scalars(select(User).where(
            User.is_platform_admin.is_(True), User.is_active.is_(True),
        ).with_for_update()))
        if len(active_admins) <= 1:
            raise HTTPException(status_code=422, detail={"code": "last_active_platform_admin"})
    if changes.get("is_platform_admin") is False:
        changes["refresh_session_hours_override"] = None
    before = {key: getattr(target, key) for key in changes}
    for key, value in changes.items():
        setattr(target, key, value)
    if any(key in changes for key in ("is_active", "is_platform_admin", "refresh_session_hours_override")):
        await session.execute(update(RefreshSession).where(
            RefreshSession.user_id == target.id, RefreshSession.revoked_at.is_(None),
        ).values(revoked_at=datetime.now(timezone.utc)))
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.user_updated",
        entity_type="user",
        entity_id=target.id,
        data={"before": before, "after": changes},
    ))
    await session.commit()
    await session.refresh(target)
    if not target.is_active or (not target.is_platform_admin and "is_platform_admin" in changes):
        await connections.disconnect_user_everywhere(target.id)
    return admin_user_view(target)


@router.post("/super-admin/transfer")
async def legacy_grant_platform_admin(
    payload: SuperAdminTransfer,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    # Older browser tabs may still call this route during rollout. Never
    # demote the other admins when handling that legacy action.
    return await patch_platform_user(payload.user_id, PlatformUserPatch(is_platform_admin=True), session, admin)


@router.get("/organizations")
async def platform_organizations(
    query: str = "",
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict]:
    project_counts = (
        select(Project.organization_id, func.count(Project.id).label("project_count"))
        .where(Project.deleted_at.is_(None))
        .group_by(Project.organization_id)
        .subquery()
    )
    member_counts = (
        select(
            OrganizationMembership.organization_id,
            func.count(OrganizationMembership.id).label("member_count"),
        )
        .group_by(OrganizationMembership.organization_id)
        .subquery()
    )
    owner_details = (
        select(
            OrganizationMembership.organization_id,
            func.min(User.display_name).label("owner_name"),
            func.min(User.email).label("owner_email"),
        )
        .join(User, User.id == OrganizationMembership.user_id)
        .where(OrganizationMembership.role == "owner")
        .group_by(OrganizationMembership.organization_id)
        .subquery()
    )
    statement = (
        select(
            Organization,
            func.coalesce(member_counts.c.member_count, 0),
            func.coalesce(project_counts.c.project_count, 0),
            owner_details.c.owner_name,
            owner_details.c.owner_email,
            OrganizationSubscription.status,
            OrganizationSubscription.mode,
            OrganizationSubscription.cancel_at_period_end,
        )
        .outerjoin(member_counts, member_counts.c.organization_id == Organization.id)
        .outerjoin(project_counts, project_counts.c.organization_id == Organization.id)
        .outerjoin(owner_details, owner_details.c.organization_id == Organization.id)
        .outerjoin(OrganizationSubscription, OrganizationSubscription.organization_id == Organization.id)
        .order_by(Organization.created_at.desc())
        .limit(limit)
    )
    if query.strip():
        statement = statement.where(func.lower(Organization.name).like(f"%{query.strip().lower()}%"))
    result = []
    rows = (await session.execute(statement)).all()
    ai_usage = await organization_ai_usage_totals(
        session, [row[0].id for row in rows]
    )
    for organization, member_count, project_count, owner_name, owner_email, billing_status, billing_mode, cancel_at_period_end in rows:
        item = await organization_view(
            session,
            organization,
            "platform_admin",
            usage={"projects": int(project_count), **ai_usage[organization.id]},
        )
        item.update({
            "owner": {"display_name": owner_name, "email": owner_email} if owner_email else None,
            "organization_members": int(member_count),
            "billing": None if not billing_status else {
                "status": billing_status,
                "mode": billing_mode,
                "cancel_at_period_end": bool(cancel_at_period_end),
            },
        })
        result.append(item)
    return result


@router.get("/accounts/organizations")
async def platform_account_organizations(
    query: str = "",
    plan_key: str = "",
    billing_status: str = "",
    override_state: str = "",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    if plan_key not in {"", "free", "pro", "team", "enterprise"}:
        raise HTTPException(status_code=422, detail="Unsupported plan")
    if override_state not in {"", "active", "none", "expired"}:
        raise HTTPException(status_code=422, detail="Unsupported override state")

    now = datetime.now(timezone.utc)
    override_active = and_(
        Organization.entitlement_override_plan_key.is_not(None),
        or_(
            Organization.entitlement_override_expires_at.is_(None),
            Organization.entitlement_override_expires_at > now,
        ),
    )
    # Only a hosted override changes the hosted workspace's effective plan.
    effective_plan = case(
        (
            and_(override_active, Organization.entitlement_override_deployment_type == "hosted"),
            Organization.entitlement_override_plan_key,
        ),
        else_=Organization.plan_key,
    )
    associations = account_associations()
    associated_counts = select(
        associations.c.organization_id,
        func.count(func.distinct(associations.c.user_id)).label("associated_user_count"),
    ).group_by(associations.c.organization_id).subquery()
    member_counts = select(
        OrganizationMembership.organization_id,
        func.count(OrganizationMembership.id).label("member_count"),
    ).group_by(OrganizationMembership.organization_id).subquery()
    owner_details = select(
        OrganizationMembership.organization_id,
        func.min(User.display_name).label("owner_name"),
        func.min(User.email).label("owner_email"),
    ).join(User, User.id == OrganizationMembership.user_id).where(
        OrganizationMembership.role == "owner"
    ).group_by(OrganizationMembership.organization_id).subquery()

    conditions = []
    if query.strip():
        conditions.append(func.lower(Organization.name).like(f"%{query.strip().lower()}%"))
    if plan_key:
        conditions.append(effective_plan == plan_key)
    if billing_status == "none":
        conditions.append(OrganizationSubscription.id.is_(None))
    elif billing_status:
        conditions.append(OrganizationSubscription.status == billing_status[:40])
    if override_state == "active":
        conditions.append(override_active)
    elif override_state == "none":
        conditions.append(Organization.entitlement_override_plan_key.is_(None))
    elif override_state == "expired":
        conditions.append(and_(
            Organization.entitlement_override_plan_key.is_not(None),
            Organization.entitlement_override_expires_at.is_not(None),
            Organization.entitlement_override_expires_at <= now,
        ))

    base = select(Organization.id).outerjoin(
        OrganizationSubscription, OrganizationSubscription.organization_id == Organization.id,
    ).where(*conditions)
    total = int(await session.scalar(select(func.count()).select_from(base.subquery())) or 0)
    statement = select(
        Organization,
        func.coalesce(member_counts.c.member_count, 0),
        func.coalesce(associated_counts.c.associated_user_count, 0),
        owner_details.c.owner_name,
        owner_details.c.owner_email,
        OrganizationSubscription.status,
        OrganizationSubscription.mode,
        OrganizationSubscription.plan_key,
        OrganizationSubscription.deployment_type,
        OrganizationSubscription.billing_cycle,
        OrganizationSubscription.cancel_at_period_end,
    ).outerjoin(member_counts, member_counts.c.organization_id == Organization.id).outerjoin(
        associated_counts, associated_counts.c.organization_id == Organization.id,
    ).outerjoin(owner_details, owner_details.c.organization_id == Organization.id).outerjoin(
        OrganizationSubscription, OrganizationSubscription.organization_id == Organization.id,
    ).where(*conditions).order_by(func.lower(Organization.name), Organization.id).offset(offset).limit(limit)
    rows = (await session.execute(statement)).all()
    ai_usage = await organization_ai_usage_totals(session, [row[0].id for row in rows])
    actor_ids = {row[0].entitlement_override_actor_id for row in rows if row[0].entitlement_override_actor_id}
    actors = {
        actor.id: {"display_name": actor.display_name, "email": actor.email}
        for actor in (list(await session.scalars(select(User).where(User.id.in_(actor_ids)))) if actor_ids else [])
    }
    items = []
    for organization, member_count, associated_count, owner_name, owner_email, status_value, mode, billed_plan, deployment_type, billing_cycle, cancel_at_period_end in rows:
        item = await organization_view(
            session, organization, "platform_admin",
            usage={"projects": int(await session.scalar(select(func.count(Project.id)).where(
                Project.organization_id == organization.id, Project.deleted_at.is_(None),
            )) or 0), **ai_usage[organization.id]},
        )
        if item.get("entitlement_override"):
            item["entitlement_override"]["actor"] = actors.get(organization.entitlement_override_actor_id)
        item.update({
            "owner": {"display_name": owner_name, "email": owner_email} if owner_email else None,
            "organization_members": int(member_count),
            "associated_users": int(associated_count),
            "billing": None if not status_value else {
                "status": status_value, "mode": mode, "plan_key": billed_plan,
                "deployment_type": deployment_type,
                "billing_cycle": billing_cycle, "cancel_at_period_end": bool(cancel_at_period_end),
            },
        })
        items.append(item)
    return {"items": items, "total": total, "offset": offset, "limit": limit}


@router.patch("/organizations/{organization_id}")
async def patch_platform_organization(
    organization_id: UUID,
    payload: PlatformOrganizationPatch,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if not organization:
        raise HTTPException(status_code=404, detail="Organisation not found")
    before = effective_plan_key(organization)
    organization.entitlement_override_plan_key = payload.plan_key
    organization.entitlement_override_deployment_type = "hosted"
    organization.entitlement_override_reason = "Legacy administrative plan override"
    organization.entitlement_override_expires_at = None
    organization.entitlement_override_actor_id = admin.id
    organization.entitlement_override_created_at = datetime.now(timezone.utc)
    await sync_manual_licence(session, organization)
    session.add(PlatformAuditEvent(
        actor_id=admin.id,
        event_type="platform.organization_plan_updated",
        entity_type="organization",
        entity_id=organization.id,
        data={"before": before, "after": payload.plan_key, "source": "manual"},
    ))
    await session.commit()
    await session.refresh(organization)
    item = await organization_view(session, organization, "platform_admin")
    owner = (await session.execute(
        select(User.display_name, User.email)
        .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
        .where(
            OrganizationMembership.organization_id == organization.id,
            OrganizationMembership.role == "owner",
        )
        .limit(1)
    )).first()
    item.update({
        "owner": {"display_name": owner[0], "email": owner[1]} if owner else None,
        "organization_members": await session.scalar(select(func.count(OrganizationMembership.id)).where(
            OrganizationMembership.organization_id == organization.id,
        )) or 0,
    })
    subscription = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
    ))
    item["billing"] = None if not subscription else {
        "status": subscription.status,
        "mode": subscription.mode,
        "cancel_at_period_end": subscription.cancel_at_period_end,
    }
    return item


@router.put("/organizations/{organization_id}/entitlement-override")
async def put_entitlement_override(
    organization_id: UUID,
    payload: EntitlementOverridePut,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if not organization:
        raise HTTPException(status_code=404, detail="Organisation not found")
    expires_at = payload.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=422, detail={"code": "override_expiry_must_be_future"})
    before = {
        "effective_plan_key": effective_plan_key(organization),
        "override_plan_key": organization.entitlement_override_plan_key,
        "override_deployment_type": organization.entitlement_override_deployment_type,
        "expires_at": organization.entitlement_override_expires_at.isoformat() if organization.entitlement_override_expires_at else None,
    }
    organization.entitlement_override_plan_key = payload.plan_key
    organization.entitlement_override_deployment_type = payload.deployment_type
    organization.entitlement_override_reason = payload.reason.strip()
    organization.entitlement_override_expires_at = expires_at
    organization.entitlement_override_actor_id = admin.id
    organization.entitlement_override_created_at = datetime.now(timezone.utc)
    await sync_manual_licence(session, organization)
    session.add(PlatformAuditEvent(
        actor_id=admin.id, event_type="platform.entitlement_override_updated",
        entity_type="organization", entity_id=organization.id,
        data={"before": before, "after": {
            "plan_key": payload.plan_key, "deployment_type": payload.deployment_type,
            "reason": payload.reason.strip(),
            "expires_at": expires_at.isoformat() if expires_at else None,
        }},
    ))
    await session.commit()
    await session.refresh(organization)
    return await organization_view(session, organization, "platform_admin")


@router.post("/organizations/{organization_id}/entitlement-override/clear")
async def clear_entitlement_override(
    organization_id: UUID,
    payload: EntitlementOverrideClear,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if not organization:
        raise HTTPException(status_code=404, detail="Organisation not found")
    before = {
        "plan_key": organization.entitlement_override_plan_key,
        "deployment_type": organization.entitlement_override_deployment_type,
        "reason": organization.entitlement_override_reason,
        "expires_at": organization.entitlement_override_expires_at.isoformat() if organization.entitlement_override_expires_at else None,
    }
    organization.entitlement_override_plan_key = None
    organization.entitlement_override_deployment_type = "hosted"
    organization.entitlement_override_reason = ""
    organization.entitlement_override_expires_at = None
    organization.entitlement_override_actor_id = None
    organization.entitlement_override_created_at = None
    await sync_manual_licence(session, organization)
    session.add(PlatformAuditEvent(
        actor_id=admin.id, event_type="platform.entitlement_override_cleared",
        entity_type="organization", entity_id=organization.id,
        data={"before": before, "reason": payload.reason.strip()},
    ))
    await session.commit()
    await session.refresh(organization)
    return await organization_view(session, organization, "platform_admin")


@router.post("/organizations/{organization_id}/credit-adjustments")
async def adjust_organization_credit(
    organization_id: UUID,
    payload: AdminCreditAdjustment,
    session: AsyncSession = Depends(get_session),
    admin: User = Depends(require_platform_admin),
) -> dict:
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if not organization:
        raise HTTPException(status_code=404, detail="Organisation not found")
    balance = await session.scalar(
        select(CreditBalance).where(CreditBalance.organization_id == organization_id).with_for_update()
    )
    if not balance:
        balance = CreditBalance(organization_id=organization_id)
        session.add(balance)
        await session.flush()
    amount = Decimal(payload.amount_usd).quantize(Decimal("0.01"))
    signed_amount = amount if payload.direction == "add" else -amount
    before = balance.balance
    after = before + signed_amount
    if after < balance.reserved:
        raise HTTPException(status_code=422, detail={
            "code": "credit_adjustment_below_reserved",
            "balance_usd": float(before), "reserved_usd": float(balance.reserved),
        })
    balance.balance = after
    transaction = CreditTransaction(
        organization_id=organization_id, user_id=admin.id,
        transaction_type="admin_adjustment", amount=signed_amount,
        balance_after=after, description=payload.reason.strip(),
        reference_id=f"admin-adjustment-{uuid4()}",
        metadata_values={"direction": payload.direction, "actor_id": str(admin.id)},
    )
    session.add(transaction)
    await session.flush()
    session.add(PlatformAuditEvent(
        actor_id=admin.id, event_type="platform.credit_adjusted",
        entity_type="organization", entity_id=organization.id,
        data={
            "transaction_id": str(transaction.id), "direction": payload.direction,
            "amount_usd": str(amount), "before_usd": str(before),
            "after_usd": str(after), "reason": payload.reason.strip(),
        },
    ))
    await session.commit()
    return {
        "organization_id": str(organization_id),
        "balance_usd": float(after), "reserved_usd": float(balance.reserved),
        "available_usd": float(after - balance.reserved),
        "transaction": model_dict(
            transaction, "id", "transaction_type", "amount", "balance_after",
            "description", "reference_id", "created_at",
        ),
    }


@router.get("/billing/webhooks")
async def platform_billing_webhooks(
    status: str = "",
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    _admin: User = Depends(require_platform_admin),
) -> list[dict]:
    statement = select(BillingWebhookEvent).order_by(BillingWebhookEvent.created_at.desc()).limit(limit)
    if status:
        if status not in {"processing", "succeeded", "ignored", "failed", "rejected"}:
            raise HTTPException(status_code=422, detail="Unsupported billing webhook status")
        statement = statement.where(BillingWebhookEvent.status == status)
    events = list(await session.scalars(statement))
    return [model_dict(
        event,
        "id", "provider_event_id", "event_type", "object_id", "livemode",
        "event_created_at", "status", "attempt_count", "last_error", "processed_at", "created_at", "updated_at",
    ) for event in events]
