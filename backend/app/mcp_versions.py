from __future__ import annotations

import re
from copy import deepcopy
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import record_project_event
from .database import SessionLocal
from .mcp_content import write_mcp_mutation
from .models import Project, ProjectVersion, ProjectVersionArtifact, ProjectVersionReview, User
from .project_versions import (
    SECTION_LABELS,
    create_project_version,
    encode_payload,
    reconstruct_version_state,
    serialize_project_state,
)


CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _label(value: Any) -> str:
    label = str(value or "").strip()
    if not label or len(label) > 200:
        raise ValueError("label is required and must be at most 200 characters")
    return label


def _state_evidence(state: dict[str, Any]) -> tuple[str, dict[str, int]]:
    encoded = encode_payload(state)
    sections = state.get("sections")
    if not isinstance(sections, dict):
        raise ValueError("Project version state has no canonical sections")
    counts = {
        name: len(value) if isinstance(value, dict) else 0
        for name in SECTION_LABELS
        for value in [sections.get(name)]
    }
    return str(encoded["checksum"]), counts


def _governed_state(state: dict[str, Any]) -> dict[str, Any]:
    """Remove board-local viewport state from current-candidate equivalence.

    Camera changes are personal presentation state. Their ordinary save path also
    increments the board revision, so neither field can decide whether governed
    project content still matches an immutable candidate. Actual board name/layer,
    node, edge, timeline and specialist-content changes remain fully compared.
    """
    governed = deepcopy(state)
    boards = governed.get("sections", {}).get("boards", {})
    if isinstance(boards, dict):
        for board in boards.values():
            if isinstance(board, dict):
                board.pop("camera", None)
                board.pop("revision", None)
    return governed


def _matches_current_project(candidate: dict[str, Any], current: dict[str, Any]) -> bool:
    return _governed_state(candidate) == _governed_state(current)


def _review_status(statuses: list[str]) -> str:
    if not statuses:
        return "not_requested"
    unique = set(statuses)
    return statuses[0] if len(unique) == 1 else "mixed"


async def _candidate_view(
    session: AsyncSession,
    version: ProjectVersion,
    *,
    current_counts: dict[str, int],
    current_state: dict[str, Any],
) -> dict[str, Any]:
    state = await reconstruct_version_state(session, version)
    checksum, counts = _state_evidence(state)
    reviews = list(await session.scalars(
        select(ProjectVersionReview.status)
        .where(
            ProjectVersionReview.project_id == version.project_id,
            ProjectVersionReview.version_id == version.id,
        )
        .order_by(ProjectVersionReview.id)
    ))
    artifact = await session.scalar(select(ProjectVersionArtifact).where(
        ProjectVersionArtifact.version_id == version.id,
    ))
    if artifact is None:
        raise ValueError("Project version artifact is missing")
    return {
        "versionId": str(version.id),
        "sequence": version.sequence,
        "label": version.label,
        "checksum": checksum,
        "matchesCurrentProject": (
            counts == current_counts and _matches_current_project(state, current_state)
        ),
        "releaseStatus": version.release_status,
        "reviewStatus": _review_status(reviews),
        "reviewCount": len(reviews),
        "artifactKind": version.artifact_kind,
        "artifactChecksum": artifact.checksum,
        "entityCounts": counts,
        "totalEntities": sum(counts.values()),
    }


async def _project_state(
    session: AsyncSession,
    project_id: UUID,
    *,
    lock: bool,
) -> tuple[Project, str, dict[str, int], dict[str, Any]]:
    query = select(Project).where(Project.id == project_id, Project.deleted_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    project = await session.scalar(query)
    if project is None:
        raise ValueError("Project not found")
    state = await serialize_project_state(session, project)
    checksum, counts = _state_evidence(state)
    return project, checksum, counts, state


async def _exact_label_versions(
    session: AsyncSession,
    project_id: UUID,
    label: str,
    *,
    lock: bool,
) -> list[ProjectVersion]:
    query = (
        select(ProjectVersion)
        .where(ProjectVersion.project_id == project_id, ProjectVersion.label == label)
        .order_by(ProjectVersion.sequence)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    versions = list(await session.scalars(query))
    if len(versions) > 1:
        raise ValueError("Multiple project versions use this exact label; candidate identity is ambiguous")
    return versions


async def read_project_version_candidate(project_id: UUID, label: str) -> dict[str, Any]:
    clean_label = _label(label)
    async with SessionLocal() as session:
        _project, checksum, counts, state = await _project_state(session, project_id, lock=True)
        versions = await _exact_label_versions(
            session, project_id, clean_label, lock=False,
        )
        if not versions:
            return {
                "label": clean_label,
                "found": False,
                "currentProjectChecksum": checksum,
                "currentEntityCounts": counts,
                "currentTotalEntities": sum(counts.values()),
            }
        view = await _candidate_view(
            session,
            versions[0],
            current_counts=counts,
            current_state=state,
        )
        return {"label": clean_label, "found": True, "versionCandidate": view}


async def prepare_project_version_candidate(project_id: UUID, label: str) -> dict[str, Any]:
    clean_label = _label(label)
    async with SessionLocal() as session:
        _project, checksum, _counts, _state = await _project_state(session, project_id, lock=True)
        versions = await _exact_label_versions(
            session, project_id, clean_label, lock=False,
        )
        if versions:
            existing_state = await reconstruct_version_state(session, versions[0])
            existing_checksum, _existing_counts = _state_evidence(existing_state)
            if existing_checksum != checksum:
                raise ValueError(
                    "A project version with this exact label captures different project content; label drift is fail-closed"
                )
    return {"label": clean_label, "expected_project_checksum": checksum}


def validate_project_version_candidate_payload(payload: dict[str, Any]) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise ValueError("Project version candidate payload must be an object")
    checksum = str(payload.get("expected_project_checksum") or "").strip().lower()
    if not CHECKSUM_PATTERN.fullmatch(checksum):
        raise ValueError("expected_project_checksum must be a lowercase SHA-256 digest")
    return {"label": _label(payload.get("label")), "expected_project_checksum": checksum}


async def apply_project_version_candidate_in_session(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:
    data = validate_project_version_candidate_payload(payload)
    _project, checksum, counts, state = await _project_state(session, project_id, lock=True)
    if checksum != data["expected_project_checksum"]:
        raise ValueError(
            "Project content changed after the version candidate request; checksum drift is fail-closed"
        )
    versions = await _exact_label_versions(session, project_id, data["label"], lock=True)
    created = not versions
    if versions:
        version = versions[0]
        existing_state = await reconstruct_version_state(session, version)
        existing_checksum, existing_counts = _state_evidence(existing_state)
        if existing_checksum != checksum or existing_counts != counts:
            raise ValueError(
                "A project version with this exact label captures different project content; label drift is fail-closed"
            )
    else:
        actor = await session.get(User, user_id)
        if actor is None or not actor.is_active:
            raise ValueError("Project version candidate actor is unavailable")
        version = await create_project_version(
            session,
            project_id,
            actor,
            data["label"],
            commit=False,
        )
    view = await _candidate_view(
        session,
        version,
        current_counts=counts,
        current_state=state,
    )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user_id,
        event_type=(
            "project_version.mcp_candidate_created"
            if created else "project_version.mcp_candidate_reused"
        ),
        entity_type="project_version",
        entity_id=version.id,
        source="mcp",
        request_id=request_id[:100],
        data={
            "sequence": version.sequence,
            "label": version.label,
            "checksum": checksum,
            "created": created,
            "release_status": version.release_status,
            "review_status": view["reviewStatus"],
            "entity_counts": counts,
        },
    )
    return {
        "created": created,
        "reused": not created,
        "versionId": view["versionId"],
        "versionSequence": view["sequence"],
        "label": view["label"],
        "checksum": view["checksum"],
        "releaseStatus": view["releaseStatus"],
        "reviewStatus": view["reviewStatus"],
        "entityCounts": view["entityCounts"],
        "totalEntities": view["totalEntities"],
        "versionCandidate": view,
    }


async def create_project_version_candidate(
    project_id: UUID,
    user_id: UUID,
    token_id: UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    # The direct-write idempotency identity is the caller-controlled label,
    # not a volatile checksum sampled before the project lock is acquired.
    # This lets an exact retry return its ledger result without re-reading
    # changed project content. The mutation samples and verifies state only
    # after the shared MCP write boundary has locked the project.
    data = {"label": _label(payload.get("label") if isinstance(payload, dict) else None)}

    async def mutate(session: AsyncSession) -> dict[str, Any]:
        _project, checksum, _counts, _state = await _project_state(session, project_id, lock=True)
        return await apply_project_version_candidate_in_session(
            session,
            project_id=project_id,
            user_id=user_id,
            payload={**data, "expected_project_checksum": checksum},
            request_id=idempotency_key,
        )

    return await write_mcp_mutation(
        project_id=project_id,
        user_id=user_id,
        token_id=token_id,
        operation="create_project_version_candidate",
        idempotency_key=idempotency_key,
        payload=data,
        mutation=mutate,
    )


__all__ = (
    "apply_project_version_candidate_in_session",
    "create_project_version_candidate",
    "prepare_project_version_candidate",
    "read_project_version_candidate",
    "validate_project_version_candidate_payload",
)
