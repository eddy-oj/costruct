from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..dependencies import get_current_user
from ..entitlements import ensure_personal_organization, organization_usage_totals, organization_view
from ..ai_modes import CANONICAL_AI_MODES, canonical_ai_modes
from ..models import AIPlatformConfiguration, Organization, OrganizationAIModel, OrganizationAIProviderConnection, OrganizationMembership, PlatformAuditEvent, User
from ..organization_ai import OrganizationAIError, provider_is_allowed, split_organization_selection_id
from ..schemas import MemberAIAccessPatch, OrganizationAIPolicyPatch, OrganizationMembershipCreate, OrganizationMembershipPatch, OrganizationPatch

router = APIRouter(prefix="/organizations", tags=["organizations"])


def organization_ai_policy_view(organization: Organization) -> dict:
    value = organization.ai_policy if isinstance(organization.ai_policy, dict) else {}
    return {
        "is_enabled": bool(value.get("is_enabled", True)),
        "allowed_modes": canonical_ai_modes(value.get("allowed_modes") or CANONICAL_AI_MODES),
        "max_credit_budget": int(value.get("max_credit_budget") or 250),
        "allow_file_uploads": bool(value.get("allow_file_uploads", True)),
        "model_source_policy": str(value.get("model_source_policy") or "platform_only"),
        "default_model_selection_id": str(value.get("default_model_selection_id") or ""),
    }


async def require_organization_admin(session: AsyncSession, organization_id: UUID, user: User, *, lock: bool = False) -> tuple[Organization, OrganizationMembership]:
    statement = select(Organization, OrganizationMembership).join(
        OrganizationMembership, OrganizationMembership.organization_id == Organization.id,
    ).where(
        Organization.id == organization_id,
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.role.in_(("owner", "administrator")),
    )
    row = (await session.execute(statement.with_for_update() if lock else statement)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organisation not found")
    return row


def member_view(membership: OrganizationMembership, member: User) -> dict:
    return {
        "id": membership.id, "organization_id": membership.organization_id, "user_id": member.id,
        "email": member.email, "display_name": member.display_name, "role": membership.role,
        "ai_access": "allowed" if membership.ai_enabled else "blocked",
        "goal_access": "allowed" if membership.goal_enabled else "blocked",
        "effective_ai_access": "allowed" if membership.ai_enabled else "blocked",
        "effective_goal_access": "allowed" if membership.ai_enabled and membership.goal_enabled else "blocked",
        "restriction_source": None if membership.ai_enabled and membership.goal_enabled else "organization",
        "joined_at": membership.created_at,
    }


@router.get("")
async def list_organizations(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    rows = (await session.execute(
        select(Organization, OrganizationMembership.role)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(OrganizationMembership.user_id == user.id)
        .order_by(Organization.name, Organization.id)
    )).all()
    if not rows:
        organization, membership = await ensure_personal_organization(session, user)
        await session.commit()
        rows = [(organization, membership.role)]
    usage = await organization_usage_totals(session, [organization.id for organization, _role in rows])
    return [
        await organization_view(session, organization, role, usage=usage[organization.id])
        for organization, role in rows
    ]


@router.patch("/{organization_id}")
async def patch_organization(
    organization_id: UUID,
    payload: OrganizationPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, membership = await require_organization_admin(session, organization_id, user, lock=True)
    organization.name = payload.name.strip()
    session.add(PlatformAuditEvent(actor_id=user.id, event_type="organization.updated", entity_type="organization", entity_id=organization.id, data={"name": organization.name}))
    await session.commit()
    await session.refresh(organization)
    return await organization_view(session, organization, membership.role)


@router.get("/{organization_id}/members")
async def list_organization_members(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_organization_admin(session, organization_id, user)
    rows = (await session.execute(select(OrganizationMembership, User).join(
        User, User.id == OrganizationMembership.user_id,
    ).where(OrganizationMembership.organization_id == organization_id).order_by(
        OrganizationMembership.created_at, User.email,
    ))).all()
    return [member_view(membership, member) for membership, member in rows]


@router.get("/{organization_id}/ai-policy")
async def get_organization_ai_policy(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _membership = await require_organization_admin(session, organization_id, user)
    return organization_ai_policy_view(organization)


@router.patch("/{organization_id}/ai-policy")
async def patch_organization_ai_policy(
    organization_id: UUID,
    payload: OrganizationAIPolicyPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    organization, _membership = await require_organization_admin(session, organization_id, user, lock=True)
    before = organization_ai_policy_view(organization)
    policy = {**before, **payload.model_dump(exclude_none=True)}
    policy["allowed_modes"] = list(dict.fromkeys(policy["allowed_modes"]))
    if policy["model_source_policy"] in {"organization_only", "mixed"}:
        selection_value = policy.get("default_model_selection_id") or ""
        try:
            connection_id, model_id = split_organization_selection_id(selection_value)
        except OrganizationAIError as error:
            raise HTTPException(status_code=422, detail="Choose an enabled organisation model before changing the model source") from error
        enabled_model = (await session.execute(select(
            OrganizationAIModel.id,
            OrganizationAIProviderConnection.provider,
        ).join(
            OrganizationAIProviderConnection,
            OrganizationAIProviderConnection.id == OrganizationAIModel.connection_id,
        ).where(
            OrganizationAIModel.id == model_id,
            OrganizationAIModel.connection_id == connection_id,
            OrganizationAIModel.organization_id == organization_id,
            OrganizationAIModel.is_enabled.is_(True),
            OrganizationAIModel.last_test_status == "healthy",
            OrganizationAIProviderConnection.is_active.is_(True),
            OrganizationAIProviderConnection.last_test_status == "healthy",
        ))).first()
        if enabled_model is None:
            raise HTTPException(status_code=422, detail="The default organisation model is not enabled and healthy")
        platform = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform"
        ))
        if platform is None or not provider_is_allowed(platform, enabled_model.provider):
            raise HTTPException(status_code=422, detail="The default organisation model is disabled by platform policy")
    organization.ai_policy = policy
    session.add(PlatformAuditEvent(
        actor_id=user.id, event_type="organization.ai_policy_updated", entity_type="organization",
        entity_id=organization.id, data={"before": before, "after": policy},
    ))
    await session.commit()
    return organization_ai_policy_view(organization)


@router.post("/{organization_id}/members", status_code=201)
async def add_organization_member(
    organization_id: UUID,
    payload: OrganizationMembershipCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user, lock=True)
    member = await session.scalar(select(User).where(User.email == str(payload.email).lower()))
    if not member:
        raise HTTPException(status_code=404, detail="Ask this person to register before adding them to the organisation.")
    membership = await session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == member.id,
    ).with_for_update())
    if membership:
        raise HTTPException(status_code=409, detail="This user is already an organisation member.")
    membership = OrganizationMembership(organization_id=organization_id, user_id=member.id, role=payload.role)
    session.add(membership)
    await session.flush()
    session.add(PlatformAuditEvent(actor_id=user.id, event_type="organization.member_added", entity_type="organization_membership", entity_id=membership.id, data={"organization_id": str(organization_id), "user_id": str(member.id), "role": payload.role}))
    await session.commit()
    await session.refresh(membership)
    return member_view(membership, member)


@router.patch("/{organization_id}/members/{membership_id}")
async def patch_organization_member(
    organization_id: UUID,
    membership_id: UUID,
    payload: OrganizationMembershipPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user, lock=True)
    row = (await session.execute(select(OrganizationMembership, User).join(
        User, User.id == OrganizationMembership.user_id,
    ).where(
        OrganizationMembership.id == membership_id,
        OrganizationMembership.organization_id == organization_id,
    ).with_for_update())).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organisation member not found")
    membership, member = row
    if membership.role == "owner":
        raise HTTPException(status_code=409, detail="The organisation owner role cannot be changed here.")
    membership.role = payload.role
    session.add(PlatformAuditEvent(actor_id=user.id, event_type="organization.member_role_changed", entity_type="organization_membership", entity_id=membership.id, data={"organization_id": str(organization_id), "user_id": str(member.id), "role": payload.role}))
    await session.commit()
    await session.refresh(membership)
    return member_view(membership, member)


@router.patch("/{organization_id}/members/{membership_id}/ai-access")
async def patch_organization_member_ai_access(
    organization_id: UUID,
    membership_id: UUID,
    payload: MemberAIAccessPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_organization_admin(session, organization_id, user, lock=True)
    row = (await session.execute(select(OrganizationMembership, User).join(
        User, User.id == OrganizationMembership.user_id,
    ).where(
        OrganizationMembership.id == membership_id,
        OrganizationMembership.organization_id == organization_id,
    ).with_for_update())).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organisation member not found")
    membership, member = row
    if membership.role == "owner":
        raise HTTPException(status_code=409, detail="The organisation owner's AI access cannot be blocked.")
    before = {
        "ai_access": "allowed" if membership.ai_enabled else "blocked",
        "goal_access": "allowed" if membership.goal_enabled else "blocked",
    }
    membership.ai_enabled = payload.ai_access == "allowed"
    membership.goal_enabled = payload.goal_access == "allowed"
    after = {"ai_access": payload.ai_access, "goal_access": payload.goal_access}
    session.add(PlatformAuditEvent(
        actor_id=user.id,
        event_type="organization.member_ai_access_changed",
        entity_type="organization_membership",
        entity_id=membership.id,
        data={
            "organization_id": str(organization_id),
            "user_id": str(member.id),
            "before": before,
            "after": after,
        },
    ))
    await session.commit()
    await session.refresh(membership)
    return member_view(membership, member)


@router.delete("/{organization_id}/members/{membership_id}", status_code=204)
async def remove_organization_member(
    organization_id: UUID,
    membership_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    await require_organization_admin(session, organization_id, user, lock=True)
    membership = await session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.id == membership_id,
        OrganizationMembership.organization_id == organization_id,
    ).with_for_update())
    if not membership:
        raise HTTPException(status_code=404, detail="Organisation member not found")
    if membership.role == "owner":
        raise HTTPException(status_code=409, detail="The organisation owner cannot be removed.")
    session.add(PlatformAuditEvent(actor_id=user.id, event_type="organization.member_removed", entity_type="organization_membership", entity_id=membership.id, data={"organization_id": str(organization_id), "user_id": str(membership.user_id), "role": membership.role}))
    await session.delete(membership)
    await session.commit()
