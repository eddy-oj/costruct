from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..database import get_session
from ..dependencies import get_current_user, require_project_role
from ..models import ProjectVersion, ProjectVersionSubject, User, VersionSignoffPolicy, VersionSubjectSignoff
from ..version_governance import (
    SUBJECT_TYPES,
    decide_subject_signoff,
    search_subjects,
    search_versions,
    signoff_matrix_detail,
    signoff_matrix_summary,
)

router = APIRouter(prefix="/projects", tags=["version governance"])


class SignoffPolicyUpdate(BaseModel):
    signer_ids: list[UUID] = Field(default_factory=list, max_length=100)
    scope: str = Field(pattern="^(current_pending_and_future|all_pending_and_future)$")


class SignoffDecision(BaseModel):
    status: str = Field(pattern="^(approved|changes_requested)$")
    comment: str = Field(default="", max_length=4000)


def _type(value: str | None) -> str | None:
    if value in {None, "", "all"}:
        return None
    if value not in SUBJECT_TYPES:
        raise HTTPException(status_code=422, detail="Unknown version type")
    return value


def _cursor(value: str | None) -> int:
    try:
        return max(0, int(value or 0))
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Invalid cursor") from error


@router.get("/{project_id}/versions/search")
async def find_versions(
    project_id: UUID,
    type: str | None = Query(default=None),
    query: str = Query(default="", max_length=300),
    subject_id: UUID | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    result = await search_versions(session, project_id, user, subject_type=_type(type), query=query, subject_id=subject_id, cursor=_cursor(cursor), limit=limit)
    await session.commit()
    return result


@router.get("/{project_id}/version-subjects")
async def find_version_subjects(
    project_id: UUID,
    type: str | None = Query(default=None),
    query: str = Query(default="", max_length=300),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    result = await search_subjects(session, project_id, user, subject_type=_type(type), query=query, cursor=_cursor(cursor), limit=limit)
    await session.commit()
    return result


@router.get("/{project_id}/governance/signoff-matrix")
async def get_signoff_matrix(
    project_id: UUID,
    type: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    result = await signoff_matrix_summary(session, project_id, subject_type=_type(type), user=user)
    await session.commit()
    return result


@router.get("/{project_id}/governance/signoff-matrix/{subject_type}/{subject_id}")
async def get_signoff_matrix_detail(
    project_id: UUID,
    subject_type: str,
    subject_id: UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    _type(subject_type)
    return await signoff_matrix_detail(session, project_id, subject_type, subject_id, cursor=_cursor(cursor), limit=limit, user=user)


@router.put("/{project_id}/governance/signoff-policies/{subject_type}/{subject_id}")
async def update_signoff_policy(
    project_id: UUID,
    subject_type: str,
    subject_id: UUID,
    payload: SignoffPolicyUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "administrator")
    _type(subject_type)
    signer_ids = list(dict.fromkeys(payload.signer_ids))
    for signer_id in signer_ids:
        signer = await session.get(User, signer_id)
        if not signer or not signer.is_active:
            raise HTTPException(status_code=422, detail={"code": "invalid_signer"})
        try:
            await require_project_role(session, project_id, signer)
        except HTTPException as error:
            raise HTTPException(status_code=422, detail={"code": "signer_not_in_project"}) from error

    policies = list(await session.scalars(select(VersionSignoffPolicy).where(
        VersionSignoffPolicy.project_id == project_id,
        VersionSignoffPolicy.subject_type == subject_type,
        VersionSignoffPolicy.subject_id == subject_id,
    ).with_for_update()))
    by_signer = {item.signer_id: item for item in policies}
    for policy in policies:
        policy.active = policy.signer_id in signer_ids
    for signer_id in set(signer_ids) - set(by_signer):
        session.add(VersionSignoffPolicy(project_id=project_id, subject_type=subject_type, subject_id=subject_id, signer_id=signer_id, assigned_by_id=user.id, active=True))

    versions = list(await session.scalars(select(ProjectVersionSubject).where(
        ProjectVersionSubject.project_id == project_id,
        ProjectVersionSubject.subject_type == subject_type,
        ProjectVersionSubject.subject_id == subject_id,
    ).order_by(ProjectVersionSubject.subject_sequence.desc()).with_for_update()))
    if not versions:
        raise HTTPException(status_code=404, detail="Versioned item not found")
    from ..dependencies import project_role
    from ..version_governance import _visible_subject
    for signer_id in signer_ids:
        signer = await session.get(User, signer_id)
        if signer and not await _visible_subject(session, project_id, signer, versions[0], await project_role(session, project_id, signer_id)):
            raise HTTPException(status_code=422, detail={"code": "signer_cannot_access_item"})
    latest_checkpoint = await session.get(ProjectVersion, versions[0].version_id)
    targets = versions[:1] if latest_checkpoint and latest_checkpoint.release_status != "released" else []
    if payload.scope == "all_pending_and_future":
        targets = []
        for version in versions:
            checkpoint = await session.get(ProjectVersion, version.version_id)
            if checkpoint and checkpoint.release_status == "released":
                continue
            statuses = list(await session.scalars(select(VersionSubjectSignoff.status).where(VersionSubjectSignoff.version_subject_id == version.id)))
            if version.id == versions[0].id or not statuses or any(value != "approved" for value in statuses):
                targets.append(version)
    for version in targets:
        existing = list(await session.scalars(select(VersionSubjectSignoff).where(VersionSubjectSignoff.version_subject_id == version.id)))
        existing_ids = {item.signer_id for item in existing}
        for signer_id in set(signer_ids) - existing_ids:
            session.add(VersionSubjectSignoff(version_subject_id=version.id, signer_id=signer_id, status="pending"))
    record_project_event(session, project_id=project_id, actor_id=user.id, event_type="version_signoff.policy_updated", entity_type=subject_type, entity_id=subject_id, data={"signer_ids": [str(value) for value in signer_ids], "scope": payload.scope})
    await session.commit()
    return {"signer_ids": [str(value) for value in signer_ids], "scope": payload.scope, "affected_version_count": len(targets)}


@router.patch("/{project_id}/governance/version-subjects/{version_subject_id}/signoffs/{signoff_id}")
async def decide_signoff(
    project_id: UUID,
    version_subject_id: UUID,
    signoff_id: UUID,
    payload: SignoffDecision,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    if payload.status == "changes_requested" and not payload.comment.strip():
        raise HTTPException(status_code=422, detail="A reason is required when requesting changes")
    signoff = await decide_subject_signoff(session, project_id, version_subject_id, signoff_id, user, payload.status, payload.comment)
    record_project_event(session, project_id=project_id, actor_id=user.id, event_type=f"version_signoff.{payload.status}", entity_type="version_subject", entity_id=version_subject_id, data={"signoff_id": str(signoff.id)})
    await session.commit()
    return {"id": str(signoff.id), "version_id": str(signoff.version_subject_id), "signer_id": str(signoff.signer_id), "status": signoff.status, "comment": signoff.comment, "decided_at": signoff.decided_at.isoformat() if signoff.decided_at else None}
