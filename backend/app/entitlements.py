from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_UP
from math import ceil
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_model_catalog import normalize_pricing_rates, valid_pricing_rates
from .config import settings
from .models import AIModelPricing, AIUsageEvent, AgentRun, CreditBalance, CreditReservation, CreditTransaction, Organization, OrganizationMembership, OrganizationSubscription, Project, ProjectInvitation, ProjectMembership, SubscriptionTier, User
from .product_catalog import plan_for


AI_CREDIT_TOKEN_UNIT = 1_000
USD_QUANTUM = Decimal("0.000001")
EDITOR_ROLES = frozenset({"editor", "administrator"})
# Allowances count every unique editor in the organisation, project owners
# included (Individual 1; Team as many as are paid for; Enterprise by contract).
EDITOR_SEAT_ENFORCEMENT_POLICY = "organization-unique-editor-allowance-v2"
EDITOR_ENTITLED_SUBSCRIPTION_STATUSES = frozenset({"active", "trialing", "past_due"})
PAID_EDITOR_PLAN_KEYS = frozenset({"pro", "team"})
# Every workspace keeps at least its owner as an editor.
BASE_EDITOR_ALLOWANCE = 1
# Team has no plan cap; this only guards online seat purchases against typos.
MAX_SELF_SERVICE_EDITORS = 1000


def entitlement_override_unexpired(organization: Organization, *, now: datetime | None = None) -> bool:
    if not organization.entitlement_override_plan_key:
        return False
    expires_at = organization.entitlement_override_expires_at
    if expires_at is None:
        return True
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at > (now or datetime.now(timezone.utc))


def active_entitlement_override(organization: Organization, *, now: datetime | None = None) -> bool:
    """Whether a hosted entitlement override currently applies.

    A self-hosted override is a manual production licence; it never changes
    the capacity of the organisation's Costruct-hosted workspace.
    """
    if (organization.entitlement_override_deployment_type or "hosted") != "hosted":
        return False
    return entitlement_override_unexpired(organization, now=now)


def effective_plan_key(organization: Organization, *, now: datetime | None = None) -> str:
    return (
        str(organization.entitlement_override_plan_key)
        if active_entitlement_override(organization, now=now)
        else organization.plan_key
    )


def effective_plan_source(organization: Organization, *, now: datetime | None = None) -> str:
    return "manual" if active_entitlement_override(organization, now=now) else organization.plan_source


def quota_error(resource: str, organization: Organization, limit: int, plan_name: str) -> HTTPException:
    label = resource.replace("_", " ")
    if limit == 1 and label.endswith("s"):
        label = label[:-1]
    return HTTPException(
        status_code=403,
        detail={
            "code": f"{resource}_limit_reached",
            "message": f"The {plan_name} plan allows {limit} {label}.",
            "plan_key": effective_plan_key(organization),
            "limit": limit,
        },
    )


async def ensure_personal_organization(session: AsyncSession, user: User) -> tuple[Organization, OrganizationMembership]:
    """Return a user's first administrable organisation, creating one for legacy accounts."""
    row = (await session.execute(
        select(Organization, OrganizationMembership)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.role.in_(("owner", "administrator")),
        )
        .order_by(OrganizationMembership.created_at, Organization.id)
        .limit(1)
        .with_for_update()
    )).first()
    if row:
        return row
    organization = Organization(name=f"{user.display_name.strip() or user.email}'s workspace", plan_key="free")
    session.add(organization)
    await session.flush()
    membership = OrganizationMembership(organization_id=organization.id, user_id=user.id, role="owner")
    session.add_all([membership, CreditBalance(organization_id=organization.id)])
    await session.flush()
    return organization, membership


async def require_organization_creator(
    session: AsyncSession,
    user: User,
    organization_id: UUID | None,
) -> tuple[Organization, OrganizationMembership]:
    if organization_id is None:
        return await ensure_personal_organization(session, user)
    row = (await session.execute(
        select(Organization, OrganizationMembership)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(
            Organization.id == organization_id,
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.role.in_(("owner", "administrator")),
        )
        .with_for_update()
    )).first()
    if not row:
        raise HTTPException(status_code=403, detail="You cannot create projects in this organisation")
    return row


async def enforce_project_capacity(session: AsyncSession, organization: Organization) -> None:
    plan = await plan_for(session, effective_plan_key(organization))
    limit = plan["limits"]["projects"]
    if limit is None:
        return
    count = await session.scalar(select(func.count(Project.id)).where(
        Project.organization_id == organization.id,
        Project.deleted_at.is_(None),
    )) or 0
    if count >= limit:
        raise quota_error("projects", organization, limit, plan["name"])


async def lock_project_collaboration_boundary(
    session: AsyncSession,
    project_id: UUID,
) -> tuple[Project, Organization]:
    """Lock the organisation before its project for collaboration mutations.

    The organisation row is the serialization boundary for editor seats because
    those seats are shared by every project in the organisation.  Looking up the
    project first without a lock gives us that boundary; both rows are then
    revalidated while locked in a consistent order.
    """
    organization_id = await session.scalar(select(Project.organization_id).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    ))
    if organization_id is None:
        raise HTTPException(status_code=404, detail="Project not found")
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    project = await session.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.organization_id == organization_id,
            Project.deleted_at.is_(None),
        ).with_for_update()
    )
    if organization is None or project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project, organization


async def editor_seat_limit(
    session: AsyncSession,
    organization: Organization,
) -> tuple[int | None, str]:
    """Return the currently entitled total editor allowance.

    The allowance counts unique editors across the organisation, including
    project owners.  ``None`` means an explicitly granted custom Enterprise
    entitlement.  A Stripe-backed paid plan must still have a current
    entitled hosted subscription; this fail-closed check protects the short
    reconciliation window after a cancellation or revocation.  Paid extra
    editors are deliberately unsupported: a larger team moves plan.
    """
    plan_key = effective_plan_key(organization)
    plan_source = effective_plan_source(organization)
    tier = await session.scalar(select(SubscriptionTier).where(
        SubscriptionTier.ref_name == plan_key,
        SubscriptionTier.mode == settings.stripe_mode,
    ))
    plan_name = tier.name if tier else plan_key.replace("_", " ").title()

    if plan_key == "enterprise":
        if plan_source == "manual":
            return None, plan_name
        return BASE_EDITOR_ALLOWANCE, plan_name
    if plan_key not in PAID_EDITOR_PLAN_KEYS or tier is None:
        return BASE_EDITOR_ALLOWANCE, plan_name

    allowance = max(BASE_EDITOR_ALLOWANCE, int(tier.included_editor_seats))
    if plan_source == "manual":
        return allowance, plan_name
    if plan_source != "stripe":
        return BASE_EDITOR_ALLOWANCE, plan_name

    subscription = await session.scalar(select(OrganizationSubscription).where(
        OrganizationSubscription.organization_id == organization.id,
        OrganizationSubscription.mode == settings.stripe_mode,
        OrganizationSubscription.plan_key == plan_key,
        OrganizationSubscription.deployment_type == "hosted",
        OrganizationSubscription.status.in_(EDITOR_ENTITLED_SUBSCRIPTION_STATUSES),
        OrganizationSubscription.stripe_subscription_id.is_not(None),
    ))
    if not subscription or not subscription.stripe_subscription_id:
        return BASE_EDITOR_ALLOWANCE, plan_name
    if subscription.seat_quantity is not None:
        # Per-editor hosted pricing: only paid seats may be filled.
        return max(BASE_EDITOR_ALLOWANCE, min(allowance, int(subscription.seat_quantity))), plan_name
    return allowance, plan_name


async def paid_editor_seats(session: AsyncSession, organization: Organization) -> int | None:
    """Paid seats on an entitled per-editor hosted subscription, if any."""
    if effective_plan_source(organization) != "stripe":
        return None
    return await session.scalar(select(OrganizationSubscription.seat_quantity).where(
        OrganizationSubscription.organization_id == organization.id,
        OrganizationSubscription.mode == settings.stripe_mode,
        OrganizationSubscription.deployment_type == "hosted",
        OrganizationSubscription.status.in_(EDITOR_ENTITLED_SUBSCRIPTION_STATUSES),
        OrganizationSubscription.seat_quantity.is_not(None),
    ))


async def organization_editors_in_use(session: AsyncSession, organization_id: UUID) -> int:
    """Unique editors (owners included) that occupy editor seats."""
    identities, owner_ids = await organization_editor_seat_identities(session, organization_id)
    return max(BASE_EDITOR_ALLOWANCE, len(identities) + len(owner_ids))


async def organization_allows_nonowner_editors(
    session: AsyncSession,
    organization_id: UUID,
) -> bool:
    """Whether assigned non-owner editor/admin roles are currently effective.

    An entitled plan that already contains legacy over-capacity assignments
    keeps those existing roles effective; mutation gates prevent adding a new
    unique identity while allowing an existing editor to join another project.
    This avoids an arbitrary "first N" access revocation.
    """
    organization = await session.get(Organization, organization_id)
    if organization is None:
        return False
    limit, _plan_name = await editor_seat_limit(session, organization)
    return limit is None or limit > BASE_EDITOR_ALLOWANCE


def _editor_identity(user_id: UUID | None, email: str) -> str:
    return f"user:{user_id}" if user_id is not None else f"email:{email.strip().casefold()}"


async def organization_editor_seat_identities(
    session: AsyncSession,
    organization_id: UUID,
) -> tuple[set[str], set[UUID]]:
    """Return unique active/pending editor identities and project-owner IDs."""
    project_rows = (await session.execute(select(Project.id, Project.owner_id).where(
        Project.organization_id == organization_id,
        Project.deleted_at.is_(None),
    ))).all()
    if not project_rows:
        return set(), set()
    project_ids = {project_id for project_id, _owner_id in project_rows}
    owner_ids = {owner_id for _project_id, owner_id in project_rows}

    member_rows = (await session.execute(
        select(ProjectMembership.user_id, User.email)
        .join(User, User.id == ProjectMembership.user_id)
        .where(
            ProjectMembership.project_id.in_(project_ids),
            ProjectMembership.role.in_(EDITOR_ROLES),
        )
    )).all()
    identities = {
        _editor_identity(member_id, member_email)
        for member_id, member_email in member_rows
        if member_id not in owner_ids
    }

    now = datetime.now(timezone.utc)
    invitation_rows = (await session.execute(select(ProjectInvitation.email, ProjectInvitation.expires_at).where(
        ProjectInvitation.project_id.in_(project_ids),
        ProjectInvitation.role.in_(EDITOR_ROLES),
        ProjectInvitation.accepted_at.is_(None),
        ProjectInvitation.revoked_at.is_(None),
    ))).all()
    pending_emails = {
        email.strip().casefold()
        for email, expires_at in invitation_rows
        if email and (expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)) > now
    }
    if not pending_emails:
        return identities, owner_ids

    registered_by_email = {
        email.strip().casefold(): user_id
        for user_id, email in (await session.execute(select(User.id, User.email).where(
            func.lower(User.email).in_(pending_emails)
        ))).all()
    }
    for email in pending_emails:
        user_id = registered_by_email.get(email)
        if user_id in owner_ids:
            continue
        identities.add(_editor_identity(user_id, email))
    return identities, owner_ids


async def enforce_editor_seat_capacity(
    session: AsyncSession,
    project: Project,
    prospective_email: str,
    prospective_role: str,
    *,
    prospective_user_id: UUID | None = None,
) -> None:
    """Reserve or reuse one org-wide editor identity, failing closed at limit."""
    if prospective_role not in EDITOR_ROLES:
        return
    organization = await session.scalar(
        select(Organization).where(Organization.id == project.organization_id).with_for_update()
    )
    if organization is None:
        raise HTTPException(status_code=409, detail="Project organisation is unavailable")
    limit, plan_name = await editor_seat_limit(session, organization)
    identities, owner_ids = await organization_editor_seat_identities(session, organization.id)

    normalized_email = prospective_email.strip().casefold()
    if prospective_user_id is None:
        prospective_user_id = await session.scalar(select(User.id).where(
            func.lower(User.email) == normalized_email
        ))
    consumes_seat = prospective_user_id not in owner_ids
    identity = _editor_identity(prospective_user_id, normalized_email)
    used = len(identities) + len(owner_ids)
    if limit is None or not consumes_seat:
        return
    # A one-editor plan has no room for anyone but owners, even for an
    # identity that already holds a pending invitation.
    if limit > BASE_EDITOR_ALLOWANCE and (identity in identities or used < limit):
        return

    paid_seats = await paid_editor_seats(session, organization)
    if paid_seats is not None and limit < MAX_SELF_SERVICE_EDITORS:
        message = (
            f"All {limit} editor seats this workspace pays for are in use. A billing administrator "
            "can add a seat in Billing ($6 per editor per month), or invite this person as a viewer."
        )
    elif limit <= BASE_EDITOR_ALLOWANCE:
        message = (
            f"The {plan_name} plan includes one editor. Invite this person as a viewer "
            "(viewers are unlimited on paid plans), or move to Team for more editors."
        )
    else:
        message = (
            f"All {limit} editors available on the {plan_name} plan are in use. Remove an editor, "
            "or invite this person as a viewer."
        )
    raise HTTPException(status_code=403, detail={
        "code": "editor_seat_limit_reached",
        "message": message,
        "plan_key": effective_plan_key(organization),
        "used_seats": used,
        "limit": limit,
        "policy": EDITOR_SEAT_ENFORCEMENT_POLICY,
    })


async def project_viewer_emails(session: AsyncSession, project: Project) -> set[str]:
    member_emails = list(await session.scalars(
        select(User.email)
        .join(ProjectMembership, ProjectMembership.user_id == User.id)
        .where(ProjectMembership.project_id == project.id, ProjectMembership.role == "viewer")
    ))
    pending_emails = list(await session.scalars(
        select(ProjectInvitation.email).where(
            ProjectInvitation.project_id == project.id,
            ProjectInvitation.role == "viewer",
            ProjectInvitation.accepted_at.is_(None),
            ProjectInvitation.revoked_at.is_(None),
            ProjectInvitation.expires_at > datetime.now(timezone.utc),
        )
    ))
    return {email.lower() for email in [*member_emails, *pending_emails] if email}


async def enforce_project_member_capacity(
    session: AsyncSession,
    project: Project,
    prospective_email: str,
    prospective_role: str,
    *,
    prospective_user_id: UUID | None = None,
) -> None:
    if prospective_role in EDITOR_ROLES:
        await enforce_editor_seat_capacity(
            session,
            project,
            prospective_email,
            prospective_role,
            prospective_user_id=prospective_user_id,
        )
        return
    organization = await session.get(Organization, project.organization_id)
    if not organization:
        raise HTTPException(status_code=409, detail="Project organisation is unavailable")
    plan = await plan_for(session, effective_plan_key(organization))
    limit = plan["limits"]["members_per_project"]
    if limit is None or prospective_role != "viewer":
        return
    seats = await project_viewer_emails(session, project)
    if prospective_email.lower() not in seats and len(seats) >= limit:
        raise quota_error("members_per_project", organization, limit, plan["name"])


def ai_period_start(now: datetime | None = None) -> date:
    value = now or datetime.now(timezone.utc)
    return date(value.year, value.month, 1)


async def ai_usage_totals(session: AsyncSession, organization_id: UUID) -> dict[str, int]:
    return (await organization_ai_usage_totals(session, [organization_id]))[organization_id]


async def organization_ai_usage_totals(
    session: AsyncSession,
    organization_ids: list[UUID],
) -> dict[UUID, dict[str, int]]:
    totals = {
        organization_id: {"ai_credits_consumed": 0, "ai_credits_reserved": 0}
        for organization_id in organization_ids
    }
    if not organization_ids:
        return totals
    rows = (await session.execute(
        select(
            AIUsageEvent.organization_id,
            func.coalesce(func.sum(case(
                (AIUsageEvent.period_start == ai_period_start(), AIUsageEvent.consumed_credits),
                else_=0,
            )), 0),
            func.coalesce(func.sum(AIUsageEvent.reservation_delta), 0),
        )
        .where(AIUsageEvent.organization_id.in_(organization_ids))
        .group_by(AIUsageEvent.organization_id)
    )).all()
    for organization_id, consumed, reserved in rows:
        totals[organization_id] = {
            "ai_credits_consumed": int(consumed),
            "ai_credits_reserved": max(0, int(reserved)),
        }
    return totals


async def organization_usage_totals(
    session: AsyncSession,
    organization_ids: list[UUID],
) -> dict[UUID, dict[str, int]]:
    ai_usage = await organization_ai_usage_totals(session, organization_ids)
    if not organization_ids:
        return ai_usage
    project_rows = (await session.execute(
        select(Project.organization_id, func.count(Project.id))
        .where(
            Project.organization_id.in_(organization_ids),
            Project.deleted_at.is_(None),
        )
        .group_by(Project.organization_id)
    )).all()
    project_counts = {organization_id: int(count) for organization_id, count in project_rows}
    return {
        organization_id: {
            "projects": project_counts.get(organization_id, 0),
            **ai_usage[organization_id],
        }
        for organization_id in organization_ids
    }


async def agent_run_usage_totals(
    session: AsyncSession,
    run_ids: list[UUID],
) -> dict[UUID, dict[str, Any]]:
    if not run_ids:
        return {}
    rows = (await session.execute(
        select(
            AIUsageEvent.agent_run_id,
            func.coalesce(func.sum(AIUsageEvent.consumed_credits), 0),
            func.coalesce(func.sum(AIUsageEvent.execution_units), 0),
            func.coalesce(func.sum(AIUsageEvent.reservation_delta), 0),
            func.coalesce(func.sum(AIUsageEvent.input_tokens), 0),
            func.coalesce(func.sum(AIUsageEvent.output_tokens), 0),
            func.coalesce(func.sum(AIUsageEvent.cached_input_tokens), 0),
            func.coalesce(func.sum(AIUsageEvent.cache_creation_input_tokens), 0),
            func.coalesce(func.sum(AIUsageEvent.cache_creation_5m_input_tokens), 0),
            func.coalesce(func.sum(AIUsageEvent.cache_creation_1h_input_tokens), 0),
            func.count(case((AIUsageEvent.event_type == "consumption", AIUsageEvent.id))),
            func.count(case((and_(
                AIUsageEvent.event_type == "consumption",
                AIUsageEvent.actual_cost_usd > 0,
            ), AIUsageEvent.id))),
            func.coalesce(func.sum(AIUsageEvent.actual_cost_usd), 0),
        )
        .where(AIUsageEvent.agent_run_id.in_(run_ids))
        .group_by(AIUsageEvent.agent_run_id)
    )).all()
    return {
        run_id: {
            "credits_consumed": int(consumed),
            "execution_units": int(execution_units),
            "credits_reserved": max(0, int(reserved)),
            "input_tokens": int(input_tokens),
            "output_tokens": int(output_tokens),
            "cached_input_tokens": int(cached_input_tokens),
            "cache_creation_input_tokens": int(cache_creation_input_tokens),
            "cache_creation_5m_input_tokens": int(cache_creation_5m_input_tokens),
            "cache_creation_1h_input_tokens": int(cache_creation_1h_input_tokens),
            "provider_request_count": int(provider_request_count),
            "positive_cost_record_count": int(positive_cost_record_count),
            "recorded_provider_cost_usd": Decimal(recorded_provider_cost_usd),
        }
        for (
            run_id, consumed, execution_units, reserved, input_tokens, output_tokens, cached_input_tokens,
            cache_creation_input_tokens, cache_creation_5m_input_tokens,
            cache_creation_1h_input_tokens, provider_request_count,
            positive_cost_record_count, recorded_provider_cost_usd,
        ) in rows
        if run_id is not None
    }


async def _project_organization_for_update(
    session: AsyncSession,
    project_id: UUID,
) -> tuple[Project, Organization]:
    row = (await session.execute(
        select(Project, Organization)
        .join(Organization, Organization.id == Project.organization_id)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )).first()
    if not row:
        raise HTTPException(status_code=409, detail="Project organisation is unavailable")
    return row


async def reserve_agent_run_credits(
    session: AsyncSession,
    run: AgentRun,
    *,
    actor_id: UUID,
    reason: str,
) -> None:
    project, organization = await _project_organization_for_update(session, run.project_id)
    if effective_plan_key(organization) == "free":
        raise HTTPException(status_code=403, detail={
            "code": "subscription_required",
            "message": "A paid plan is required to use paid AI workflows.",
            "plan_key": effective_plan_key(organization),
        })
    if run.credential_source == "organization":
        await session.flush()
        return
    existing = await session.scalar(select(CreditReservation).where(
        CreditReservation.reference_id == str(run.id),
    ).with_for_update())
    if existing:
        if existing.status == "reserved":
            # Retries and resumed orchestration reuse the same monetary hold.
            # Extending it here must not restore dollars already consumed by a
            # prior child call.
            existing.expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
            await session.flush()
            return
    balance = await session.scalar(select(CreditBalance).where(
        CreditBalance.organization_id == organization.id,
    ).with_for_update())
    if not balance:
        balance = CreditBalance(organization_id=organization.id)
        session.add(balance)
        await session.flush()
    expired = list(await session.scalars(select(CreditReservation).where(
        CreditReservation.organization_id == organization.id,
        CreditReservation.status == "reserved",
        CreditReservation.expires_at <= datetime.now(timezone.utc),
    ).with_for_update()))
    if expired:
        released = sum((item.reserved_amount for item in expired), Decimal("0"))
        balance.reserved = max(Decimal("0"), balance.reserved - released)
        for item in expired:
            item.status = "expired"
    available = balance.balance - balance.reserved
    if available <= 0:
        raise HTTPException(status_code=403, detail={
            "code": "insufficient_credits",
            "message": "This organisation has no available AI credit balance.",
            "plan_key": effective_plan_key(organization),
            "balance_usd": float(balance.balance),
            "reserved_usd": float(balance.reserved),
        })
    reservation = existing or CreditReservation(
        organization_id=organization.id,
        reference_id=str(run.id),
    )
    reservation.user_id = actor_id
    reservation.reserved_amount = available
    reservation.settled_amount = Decimal("0")
    reservation.settled_transaction_id = None
    reservation.status = "reserved"
    reservation.expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    reservation.metadata_values = {"project_id": str(project.id), "reason": reason[:300]}
    balance.reserved += available
    session.add(reservation)
    session.add(AIUsageEvent(
        organization_id=organization.id,
        project_id=project.id,
        agent_run_id=run.id,
        actor_id=actor_id,
        event_type="reservation",
        period_start=ai_period_start(),
        reservation_delta=run.credit_budget,
        reason=reason[:300],
    ))
    await session.flush()


async def require_agent_run_credit_reservation(
    session: AsyncSession,
    run: AgentRun,
) -> CreditReservation:
    """Fail closed unless a billable child call still has a live USD hold."""
    reservation = await session.scalar(select(CreditReservation).where(
        CreditReservation.reference_id == str(run.id),
    ).with_for_update())
    if (
        reservation is None
        or reservation.status != "reserved"
        or reservation.reserved_amount <= 0
    ):
        raise HTTPException(status_code=403, detail={
            "code": "agent_run_credit_reservation_unavailable",
            "message": "The agent run has no remaining reserved AI credit balance.",
        })
    # Provider requests have a ten-minute client timeout. Keep the monetary
    # hold beyond that bounded call so another run cannot spend the same funds
    # while this call is in flight.
    reservation.expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    await session.flush()
    return reservation


async def _provider_pricing_rates(
    session: AsyncSession,
    *,
    provider: str,
    model_name: str,
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    pricing_rows = list(await session.scalars(
        select(AIModelPricing)
        .where(
            AIModelPricing.provider == provider,
            AIModelPricing.model_id.in_((model_name, "*")),
            AIModelPricing.service_tier == "standard",
            AIModelPricing.currency == "USD",
            AIModelPricing.is_active.is_(True),
            AIModelPricing.effective_from <= now,
            or_(AIModelPricing.effective_to.is_(None), AIModelPricing.effective_to > now),
        )
        .order_by(
            case((AIModelPricing.model_id == model_name, 0), else_=1),
            AIModelPricing.effective_from.desc(),
        )
    ))
    if not pricing_rows:
        raise HTTPException(status_code=503, detail={
            "code": "ai_pricing_unavailable",
            "message": f"No active USD price is configured for {provider}/{model_name}.",
        })
    pricing = next((row for row in pricing_rows if valid_pricing_rates(row.rates)), None)
    if pricing is None:
        raise HTTPException(status_code=503, detail={"code": "ai_pricing_invalid"})
    return normalize_pricing_rates(pricing.rates)


async def provider_call_cost_envelope(
    session: AsyncSession,
    *,
    provider: str,
    model_name: str,
    credit_envelope: int | None = None,
    token_envelope: int | None = None,
) -> Decimal:
    """Reserve the worst configured component rate for the bounded request tokens."""
    cost, _rates = await provider_call_cost_reservation(
        session,
        provider=provider,
        model_name=model_name,
        credit_envelope=credit_envelope,
        token_envelope=token_envelope,
    )
    return cost


async def provider_call_cost_reservation(
    session: AsyncSession,
    *,
    provider: str,
    model_name: str,
    credit_envelope: int | None = None,
    token_envelope: int | None = None,
) -> tuple[Decimal, dict[str, str]]:
    """Return a worst-case cost plus the immutable rates used to derive it."""
    rates = await _provider_pricing_rates(
        session,
        provider=provider.strip(),
        model_name=model_name.strip(),
    )
    highest_rate = max(Decimal(value) for value in rates.values())
    if token_envelope is None:
        if credit_envelope is None or credit_envelope < 1:
            raise ValueError("A positive token or credit envelope is required")
        token_envelope = credit_envelope * AI_CREDIT_TOKEN_UNIT
    if token_envelope < 1:
        raise ValueError("A positive token envelope is required")
    cost = (
        Decimal(token_envelope)
        * highest_rate
        / Decimal("1000000")
    )
    return (
        max(USD_QUANTUM, cost.quantize(USD_QUANTUM, rounding=ROUND_UP)),
        dict(rates),
    )


def provider_usage_cost_from_rates(report: Any, rates: dict[str, Any]) -> Decimal:
    """Cost one usage report from a validated, immutable component-rate map."""
    if not valid_pricing_rates(rates):
        raise HTTPException(status_code=409, detail={"code": "ai_pricing_invalid"})
    rates = normalize_pricing_rates(rates)
    input_rate = Decimal(rates["input_uncached"])
    output_rate = Decimal(rates["output"])
    cached_rate = Decimal(rates.get("cache_read_input", rates["input_uncached"]))
    cache_creation_rate = Decimal(rates.get(
        "cache_creation_input",
        rates.get("cache_creation_input_5m", rates["input_uncached"]),
    ))
    cache_creation_5m_rate = Decimal(rates.get("cache_creation_input_5m", cache_creation_rate))
    cache_creation_1h_rate = Decimal(rates.get("cache_creation_input_1h", cache_creation_rate))
    cache_creation_tokens = max(0, int(getattr(report, "cache_creation_input_tokens", 0)))
    cache_creation_5m_tokens = max(0, int(getattr(report, "cache_creation_5m_input_tokens", 0)))
    cache_creation_1h_tokens = max(0, int(getattr(report, "cache_creation_1h_input_tokens", 0)))
    detailed_cache_creation = cache_creation_5m_tokens + cache_creation_1h_tokens
    generic_cache_creation = max(0, cache_creation_tokens - detailed_cache_creation)
    uncached_tokens = max(
        0,
        report.input_tokens - report.cached_input_tokens - cache_creation_tokens,
    )
    cost = (
        Decimal(uncached_tokens) * input_rate
        + Decimal(report.cached_input_tokens) * cached_rate
        + Decimal(generic_cache_creation) * cache_creation_rate
        + Decimal(cache_creation_5m_tokens) * cache_creation_5m_rate
        + Decimal(cache_creation_1h_tokens) * cache_creation_1h_rate
        + Decimal(report.output_tokens) * output_rate
    ) / Decimal("1000000")
    # Never round a provider liability below its computed token cost. The
    # ledger stores six decimal places, so round upward at that boundary and
    # cap the business's precision exposure at zero rather than half a micro-dollar.
    return cost.quantize(USD_QUANTUM, rounding=ROUND_UP)


async def provider_usage_cost(session: AsyncSession, report: Any) -> Decimal:
    rates = await _provider_pricing_rates(
        session,
        provider=report.provider.strip(),
        model_name=report.model_name.strip(),
    )
    return provider_usage_cost_from_rates(report, rates)


async def record_agent_usage(
    session: AsyncSession,
    run: AgentRun,
    report: Any,
    *,
    agent_run_step_id: UUID | None = None,
    pricing_rates: dict[str, Any] | None = None,
    credential_binding: str = "",
) -> int:
    _project, organization = await _project_organization_for_update(session, run.project_id)
    provider = report.provider.strip()
    model_name = report.model_name.strip()
    request_id = report.provider_request_id.strip()
    if not provider or not model_name or not request_id:
        raise HTTPException(status_code=409, detail={
            "code": "provider_usage_identity_invalid",
            "message": "Billable usage requires positive provider, model, and request identity fields.",
        })
    existing = await session.scalar(select(AIUsageEvent.id).where(
        AIUsageEvent.organization_id == organization.id,
        AIUsageEvent.provider == provider,
        AIUsageEvent.provider_request_id == request_id,
    ))
    if existing:
        return 0
    billable_tokens = max(0, report.input_tokens - report.cached_input_tokens) + report.output_tokens
    execution_units = max(1, ceil(billable_tokens / AI_CREDIT_TOKEN_UNIT))
    if run.credential_source == "organization":
        session.add(AIUsageEvent(
            organization_id=organization.id,
            project_id=run.project_id,
            agent_run_id=run.id,
            agent_run_step_id=agent_run_step_id,
            organization_ai_provider_connection_id=run.organization_ai_provider_connection_id,
            actor_id=run.created_by_id,
            event_type="consumption",
            period_start=ai_period_start(),
            reservation_delta=0,
            consumed_credits=0,
            execution_units=execution_units,
            input_tokens=report.input_tokens,
            output_tokens=report.output_tokens,
            cached_input_tokens=report.cached_input_tokens,
            cache_creation_input_tokens=report.cache_creation_input_tokens,
            cache_creation_5m_input_tokens=report.cache_creation_5m_input_tokens,
            cache_creation_1h_input_tokens=report.cache_creation_1h_input_tokens,
            provider=provider,
            model_name=model_name,
            provider_request_id=request_id,
            credential_source="organization",
            reason="Organisation provider usage report",
        ))
        await session.flush()
        return execution_units
    cost_usd = (
        provider_usage_cost_from_rates(report, pricing_rates)
        if pricing_rates is not None
        else await provider_usage_cost(session, report)
    )
    if cost_usd <= 0:
        raise HTTPException(status_code=409, detail={
            "code": "provider_usage_cost_not_positive",
            "message": "A billable provider usage identity must record a positive USD cost.",
        })
    credits = max(1, ceil(billable_tokens / AI_CREDIT_TOKEN_UNIT))
    balances = await agent_run_usage_totals(session, [run.id])
    reserved = balances.get(run.id, {}).get("credits_reserved", 0)
    credit_balance = await session.scalar(select(CreditBalance).where(
        CreditBalance.organization_id == organization.id,
    ).with_for_update())
    if not credit_balance:
        raise HTTPException(status_code=409, detail={"code": "credit_balance_missing"})
    reservation = await session.scalar(select(CreditReservation).where(
        CreditReservation.reference_id == str(run.id),
    ).with_for_update())
    if reservation and reservation.status == "reserved":
        # One run can issue several specialist/provider calls. Consume only the
        # portion of its monetary hold used by this response and keep the
        # remainder reserved until the run reaches a terminal boundary.
        covered_amount = min(reservation.reserved_amount, cost_usd)
        credit_balance.reserved = max(
            Decimal("0"), credit_balance.reserved - covered_amount,
        )
        reservation.reserved_amount = max(
            Decimal("0"), reservation.reserved_amount - covered_amount,
        )
        reservation.settled_amount += cost_usd
    credit_balance.balance -= cost_usd
    credit_balance.lifetime_consumed += cost_usd
    transaction = None
    if cost_usd > 0:
        transaction = CreditTransaction(
            organization_id=organization.id,
            user_id=run.created_by_id,
            transaction_type="ai_usage",
            amount=-cost_usd,
            balance_after=credit_balance.balance,
            description=f"{provider}/{model_name} usage",
            reference_id=report.provider_request_id.strip(),
            metadata_values={
                "project_id": str(run.project_id),
                "agent_run_id": str(run.id),
                "agent_run_step_id": str(agent_run_step_id) if agent_run_step_id else None,
                "input_tokens": report.input_tokens,
                "output_tokens": report.output_tokens,
                "cached_input_tokens": report.cached_input_tokens,
                "cache_creation_input_tokens": report.cache_creation_input_tokens,
                "cache_creation_5m_input_tokens": report.cache_creation_5m_input_tokens,
                "cache_creation_1h_input_tokens": report.cache_creation_1h_input_tokens,
                "credential_source": run.credential_source,
                "credential_binding": credential_binding,
                "pricing_rates": normalize_pricing_rates(pricing_rates) if pricing_rates else None,
                "actual_cost_usd": str(cost_usd),
            },
        )
        session.add(transaction)
        await session.flush()
        if reservation and reservation.settled_transaction_id is None:
            reservation.settled_transaction_id = transaction.id
    session.add(AIUsageEvent(
        organization_id=organization.id,
        project_id=run.project_id,
        agent_run_id=run.id,
        agent_run_step_id=agent_run_step_id,
        actor_id=run.created_by_id,
        event_type="consumption",
        period_start=ai_period_start(),
        reservation_delta=-min(reserved, credits),
        consumed_credits=credits,
        execution_units=credits,
        input_tokens=report.input_tokens,
        output_tokens=report.output_tokens,
        cached_input_tokens=report.cached_input_tokens,
        cache_creation_input_tokens=report.cache_creation_input_tokens,
        cache_creation_5m_input_tokens=report.cache_creation_5m_input_tokens,
        cache_creation_1h_input_tokens=report.cache_creation_1h_input_tokens,
        actual_cost_usd=cost_usd,
        provider=provider,
        model_name=model_name,
        provider_request_id=request_id,
        reason="Provider usage report",
    ))
    await session.flush()
    return credits


async def release_agent_run_credits(session: AsyncSession, run: AgentRun, reason: str) -> int:
    if run.credential_source == "organization":
        await session.flush()
        return 0
    balances = await agent_run_usage_totals(session, [run.id])
    reserved = balances.get(run.id, {}).get("credits_reserved", 0)
    project, organization = await _project_organization_for_update(session, run.project_id)
    reservation = await session.scalar(select(CreditReservation).where(
        CreditReservation.reference_id == str(run.id),
    ).with_for_update())
    if reservation and reservation.status == "reserved":
        balance = await session.scalar(select(CreditBalance).where(
            CreditBalance.organization_id == organization.id,
        ).with_for_update())
        if balance:
            balance.reserved = max(Decimal("0"), balance.reserved - reservation.reserved_amount)
        reservation.status = "settled" if reservation.settled_amount > 0 else "released"
        reservation.reserved_amount = Decimal("0")
        reservation.metadata_values = {**reservation.metadata_values, "release_reason": reason[:300]}
    if reserved <= 0:
        await session.flush()
        return 0
    session.add(AIUsageEvent(
        organization_id=organization.id,
        project_id=project.id,
        agent_run_id=run.id,
        actor_id=None,
        event_type="release",
        period_start=ai_period_start(),
        reservation_delta=-reserved,
        reason=reason[:300],
    ))
    await session.flush()
    return reserved


async def organization_view(
    session: AsyncSession,
    organization: Organization,
    role: str,
    *,
    project_count: int | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    effective_key = effective_plan_key(organization)
    plan = await plan_for(session, effective_key)
    if usage is None:
        usage = (await organization_usage_totals(session, [organization.id]))[organization.id]
    if project_count is not None:
        usage = {**usage, "projects": project_count}
    credit_balance = await session.scalar(select(CreditBalance).where(
        CreditBalance.organization_id == organization.id,
    ))
    usage = {
        **usage,
        "credit_balance_usd": float(credit_balance.balance) if credit_balance else 0,
        "credit_reserved_usd": float(credit_balance.reserved) if credit_balance else 0,
    }
    return {
        "id": str(organization.id),
        "name": organization.name,
        "role": role,
        "plan_key": effective_key,
        "plan_source": effective_plan_source(organization),
        "underlying_plan_key": organization.plan_key,
        "underlying_plan_source": organization.plan_source,
        "entitlement_override": {
            "plan_key": organization.entitlement_override_plan_key,
            "reason": organization.entitlement_override_reason,
            "expires_at": organization.entitlement_override_expires_at.isoformat() if organization.entitlement_override_expires_at else None,
            "actor_id": str(organization.entitlement_override_actor_id) if organization.entitlement_override_actor_id else None,
            "created_at": organization.entitlement_override_created_at.isoformat() if organization.entitlement_override_created_at else None,
            "deployment_type": organization.entitlement_override_deployment_type or "hosted",
            "is_active": entitlement_override_unexpired(organization),
        } if organization.entitlement_override_plan_key else None,
        "plan_name": plan["name"],
        "limits": plan["limits"],
        "usage": usage,
        "ai_policy": organization.ai_policy,
        "created_at": organization.created_at.isoformat(),
        "updated_at": organization.updated_at.isoformat(),
    }
