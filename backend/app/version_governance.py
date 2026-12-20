from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from .content_access import effective_permission
from .dependencies import ROLE_LEVEL, project_role
from .models import (
    Project,
    ProjectVersion,
    ProjectVersionArtifact,
    ProjectVersionReview,
    ProjectVersionSubject,
    User,
    VersionSignoffPolicy,
    VersionSubjectSignoff,
)

SUBJECT_TYPES = {"project", "board", "bpmn", "database", "timeline", "document", "activity", "other"}


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _rows(state: dict[str, Any], section: str) -> dict[str, dict[str, Any]]:
    value = state.get("sections", {}).get(section, {})
    return value if isinstance(value, dict) else {}


def _changed_ids(before: dict[str, Any], after: dict[str, Any], section: str) -> set[str]:
    left, right = _rows(before, section), _rows(after, section)
    return {
        *left.keys() ^ right.keys(),
        *(key for key in left.keys() & right.keys() if left[key] != right[key]),
    }


def derive_version_subjects(project_id: UUID, before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Coalesce low-level snapshot changes into stable, searchable project subjects."""
    subjects: dict[tuple[str, UUID], dict[str, Any]] = {}
    before_models, after_models = _rows(before, "model_objects"), _rows(after, "model_objects")

    def row(section: str, key: str) -> dict[str, Any]:
        return _rows(after, section).get(key) or _rows(before, section).get(key) or {}

    def change_kind(section: str, key: str) -> str:
        left, right = _rows(before, section), _rows(after, section)
        if key not in left:
            return "added"
        if key not in right:
            return "removed"
        return "changed"

    def add(subject_type: str, subject_id: Any, name: Any, kind: str = "changed", access_type: str | None = None, access_id: Any = None) -> None:
        parsed = _uuid(subject_id)
        if subject_type not in SUBJECT_TYPES or parsed is None:
            return
        key = (subject_type, parsed)
        existing = subjects.get(key)
        priority = {"changed": 0, "added": 1, "removed": 1}
        if existing and priority.get(existing["change_kind"], 0) > priority.get(kind, 0):
            return
        subjects[key] = {
            "subject_type": subject_type,
            "subject_id": parsed,
            "subject_name": str(name or subject_type.title())[:300],
            "change_kind": kind,
            "access_resource_type": access_type,
            "access_resource_id": _uuid(access_id),
        }

    project_row = next(iter(_rows(after, "project").values()), None) or next(iter(_rows(before, "project").values()), {})
    if _changed_ids(before, after, "project"):
        add("project", project_id, project_row.get("name") or "Whole project")

    changed_boards = set(_changed_ids(before, after, "boards"))
    for section in ("canvas_nodes", "canvas_edges", "timeline_placements"):
        for item_id in _changed_ids(before, after, section):
            board_id = row(section, item_id).get("board_id")
            if board_id:
                changed_boards.add(str(board_id))
    for board_id in changed_boards:
        board = row("boards", board_id)
        add("board", board_id, board.get("name") or "Board", change_kind("boards", board_id) if board_id in _changed_ids(before, after, "boards") else "changed", "board", board_id)

    for definition_id in _changed_ids(before, after, "bpmn_definitions"):
        definition = row("bpmn_definitions", definition_id)
        model_id = definition.get("process_model_object_id")
        model = after_models.get(str(model_id)) or before_models.get(str(model_id)) or {}
        add("bpmn", definition_id, model.get("name") or "BPMN process", change_kind("bpmn_definitions", definition_id), "model_object", model_id)

    object_type_map = {
        "bpmnContainer": "bpmn",
        "dbmlDatabase": "database",
        "timeline": "timeline",
        "activity": "activity",
    }
    for model_id in _changed_ids(before, after, "model_objects"):
        model = after_models.get(model_id) or before_models.get(model_id) or {}
        subject_type = object_type_map.get(str(model.get("object_type")), "other")
        if subject_type == "bpmn" and any(item[0] == "bpmn" and item[1] == _uuid(model_id) for item in subjects):
            continue
        add(subject_type, model_id, model.get("name") or "Item", change_kind("model_objects", model_id), "model_object", model_id)

    for timeline_id in _changed_ids(before, after, "timelines"):
        timeline = row("timelines", timeline_id)
        model_id = timeline.get("model_object_id") or timeline_id
        add("timeline", model_id, timeline.get("name") or "Timeline", change_kind("timelines", timeline_id), "model_object", model_id)

    for document_id in _changed_ids(before, after, "project_documents"):
        document = row("project_documents", document_id)
        add("document", document_id, document.get("title") or "Document", change_kind("project_documents", document_id), "model_object" if document.get("model_object_id") else None, document.get("model_object_id"))

    for task_id in _changed_ids(before, after, "tasks"):
        task = row("tasks", task_id)
        model_id = task.get("model_object_id") or task_id
        add("activity", model_id, task.get("title") or "Activity", change_kind("tasks", task_id), "model_object", model_id)

    if not subjects:
        add("project", project_id, project_row.get("name") or "Whole project")
    return list(subjects.values())


async def index_project_version(
    session: AsyncSession,
    version: ProjectVersion,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    create_signoffs: bool = True,
) -> list[ProjectVersionSubject]:
    existing = list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.version_id == version.id)))
    existing_keys = {(item.subject_type, item.subject_id) for item in existing}
    specs = [spec for spec in derive_version_subjects(version.project_id, before, after)
             if (spec["subject_type"], spec["subject_id"]) not in existing_keys]
    previous_sequences = {}
    signers = defaultdict(list)
    keys = [(spec["subject_type"], spec["subject_id"]) for spec in specs]
    # Bound tuple parameters for SQLite as well as PostgreSQL. Read all clocks
    # and policies before adding rows, so each lookup cannot flush the previous
    # subject and turn one version into thousands of database round trips.
    for start in range(0, len(keys), 400):
        batch = keys[start:start + 400]
        rows = await session.execute(select(
            ProjectVersionSubject.subject_type, ProjectVersionSubject.subject_id,
            func.max(ProjectVersionSubject.subject_sequence),
        ).where(ProjectVersionSubject.project_id == version.project_id,
            tuple_(ProjectVersionSubject.subject_type, ProjectVersionSubject.subject_id).in_(batch)
        ).group_by(ProjectVersionSubject.subject_type, ProjectVersionSubject.subject_id))
        previous_sequences.update(((kind, subject_id), int(sequence)) for kind, subject_id, sequence in rows)
        if create_signoffs:
            policies = await session.execute(select(
                VersionSignoffPolicy.subject_type, VersionSignoffPolicy.subject_id, VersionSignoffPolicy.signer_id,
            ).where(VersionSignoffPolicy.project_id == version.project_id,
                tuple_(VersionSignoffPolicy.subject_type, VersionSignoffPolicy.subject_id).in_(batch),
                VersionSignoffPolicy.active.is_(True)))
            for kind, subject_id, signer_id in policies:
                signers[(kind, subject_id)].append(signer_id)
    created = [ProjectVersionSubject(
        project_id=version.project_id, version_id=version.id,
        subject_sequence=previous_sequences.get((spec["subject_type"], spec["subject_id"]), 0) + 1,
        **spec,
    ) for spec in specs]
    session.add_all(created)
    # Materialize generated IDs together before adding the dependent signoffs.
    await session.flush()
    for subject in created:
        for signer_id in signers[(subject.subject_type, subject.subject_id)]:
            session.add(VersionSubjectSignoff(version_subject_id=subject.id, signer_id=signer_id, status="pending"))
    await session.flush()
    return [*existing, *created]


async def ensure_project_version_index(session: AsyncSession, project_id: UUID) -> int:
    """Idempotent backfill used by deployment scripts and safe reads during rollout."""
    from .project_versions import empty_project_state, reconstruct_version_state

    versions = list(await session.scalars(select(ProjectVersion).where(
        ProjectVersion.project_id == project_id,
    ).order_by(ProjectVersion.sequence)))
    before = empty_project_state()
    created = 0
    for version in versions:
        after = await reconstruct_version_state(session, version)
        before_count = int(await session.scalar(select(func.count(ProjectVersionSubject.id)).where(ProjectVersionSubject.version_id == version.id)) or 0)
        indexed = await index_project_version(session, version, before, after, create_signoffs=False)
        created += max(0, len(indexed) - before_count)
        before = after
    return created


async def _visible_subject(session: AsyncSession, project_id: UUID, user: User, subject: ProjectVersionSubject, role: str | None) -> bool:
    if ROLE_LEVEL.get(role or "", -1) >= ROLE_LEVEL["administrator"] or not subject.access_resource_type or not subject.access_resource_id:
        return True
    try:
        return await effective_permission(session, project_id, user.id, subject.access_resource_type, subject.access_resource_id) != "none"
    except HTTPException:
        return False


def subject_view(subject: ProjectVersionSubject) -> dict[str, Any]:
    return {
        "id": str(subject.id),
        "type": subject.subject_type,
        "subject_id": str(subject.subject_id),
        "name": subject.subject_name,
        "sequence": subject.subject_sequence,
        "change_kind": subject.change_kind,
    }


async def attach_visible_subjects(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    versions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach prebuilt index metadata without reconstructing any checkpoint."""
    if not versions:
        return versions
    version_ids = [UUID(str(item["id"])) for item in versions]
    subjects = list(await session.scalars(select(ProjectVersionSubject).where(
        ProjectVersionSubject.project_id == project_id,
        ProjectVersionSubject.version_id.in_(version_ids),
    )))
    role = await project_role(session, project_id, user.id)
    by_version: dict[UUID, list[ProjectVersionSubject]] = defaultdict(list)
    for subject in subjects:
        if await _visible_subject(session, project_id, user, subject, role):
            by_version[subject.version_id].append(subject)
    for version in versions:
        version["changed_subjects"] = [
            subject_view(item)
            for item in sorted(by_version.get(UUID(str(version["id"])), []), key=lambda value: (value.subject_type, value.subject_name.casefold()))
        ]
    return versions


async def search_versions(
    session: AsyncSession,
    project_id: UUID,
    user: User,
    *,
    subject_type: str | None,
    query: str,
    subject_id: UUID | None,
    cursor: int,
    limit: int,
) -> dict[str, Any]:
    role = await project_role(session, project_id, user.id)
    rows = (await session.execute(
        select(ProjectVersion, ProjectVersionArtifact.compressed_byte_count, User)
        .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
        .join(User, User.id == ProjectVersion.created_by_id)
        .where(ProjectVersion.project_id == project_id)
        .order_by(ProjectVersion.sequence.desc())
    )).all()
    subjects = list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.project_id == project_id)))
    visible: list[ProjectVersionSubject] = []
    for subject in subjects:
        if await _visible_subject(session, project_id, user, subject, role):
            visible.append(subject)
    by_version: dict[UUID, list[ProjectVersionSubject]] = defaultdict(list)
    for subject in visible:
        by_version[subject.version_id].append(subject)
    needle = query.strip().casefold()
    matched: list[dict[str, Any]] = []
    for version, storage_bytes, creator in rows:
        candidates = by_version.get(version.id, [])
        scoped = [item for item in candidates if (not subject_type or item.subject_type == subject_type) and (not subject_id or item.subject_id == subject_id)]
        if (subject_type or subject_id) and not scoped:
            continue
        searchable = " ".join([f"v{version.sequence}", version.label, creator.display_name, creator.email, *(value for item in (scoped or candidates) for value in (item.subject_type, item.subject_name))]).casefold()
        if needle and needle not in searchable:
            continue
        matched.append({
            "id": str(version.id), "project_id": str(version.project_id), "sequence": version.sequence,
            "label": version.label, "artifact_kind": version.artifact_kind,
            "created_at": version.created_at.isoformat(),
            "created_by": {"id": str(creator.id), "display_name": creator.display_name, "email": creator.email},
            "is_latest": bool(rows and version.id == rows[0][0].id), "storage_bytes": storage_bytes,
            "release_status": version.release_status, "release_notes": version.release_notes,
            "released_at": version.released_at.isoformat() if version.released_at else None,
            "released_by_id": str(version.released_by_id) if version.released_by_id else None,
            "goal_id": str(version.goal_id) if version.goal_id else None,
            "provenance": dict(version.ai_provenance or {}),
            "changed_subjects": [subject_view(item) for item in sorted(candidates, key=lambda value: (value.subject_type, value.subject_name.casefold()))],
        })
    unique_subjects = {(item.subject_type, item.subject_id, item.subject_name) for item in visible}
    page = matched[cursor:cursor + limit]
    return {
        "items": page,
        "total": len(matched),
        "next_cursor": str(cursor + limit) if cursor + limit < len(matched) else None,
        "facets": {
            "types": sorted({item.subject_type for item in visible}),
            "subjects_total": len(unique_subjects),
            "local_filtering": len(unique_subjects) <= 200 and len(matched) <= 200,
        },
    }


async def search_subjects(session: AsyncSession, project_id: UUID, user: User, *, subject_type: str | None, query: str, cursor: int, limit: int) -> dict[str, Any]:
    role = await project_role(session, project_id, user.id)
    rows = list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.project_id == project_id).order_by(ProjectVersionSubject.created_at.desc())))
    seen: set[tuple[str, UUID]] = set()
    items: list[dict[str, Any]] = []
    needle = query.strip().casefold()
    for row in rows:
        key = (row.subject_type, row.subject_id)
        if key in seen or (subject_type and row.subject_type != subject_type) or (needle and needle not in row.subject_name.casefold()):
            continue
        if not await _visible_subject(session, project_id, user, row, role):
            continue
        seen.add(key)
        items.append({"type": row.subject_type, "id": str(row.subject_id), "name": row.subject_name})
    return {"items": items[cursor:cursor + limit], "total": len(items), "next_cursor": str(cursor + limit) if cursor + limit < len(items) else None}


def _item_status(active_signers: set[UUID], versions: list[ProjectVersionSubject], signoffs: list[VersionSubjectSignoff]) -> tuple[str, int, int, list[dict[str, Any]]]:
    if not active_signers:
        return "no_policy", 0, 0, []
    sequence_by_subject = {item.id: item.subject_sequence for item in versions}
    latest_sequence = max(sequence_by_subject.values(), default=0)
    evidence: list[dict[str, Any]] = []
    approved_count = 0
    aligned = True
    for signer_id in active_signers:
        decisions = sorted(
            (item for item in signoffs if item.signer_id == signer_id and item.status != "pending"),
            key=lambda item: (sequence_by_subject.get(item.version_subject_id, 0), item.updated_at),
            reverse=True,
        )
        latest = decisions[0] if decisions else None
        sequence = sequence_by_subject.get(latest.version_subject_id, 0) if latest else 0
        approved = bool(latest and latest.status == "approved")
        approved_count += int(approved)
        aligned = aligned and approved and sequence == latest_sequence
        evidence.append({"signer_id": str(signer_id), "status": latest.status if latest else "missing", "decision_sequence": sequence or None, "approved_sequence": sequence if approved else None})
    if approved_count < len(active_signers):
        return "gap", approved_count, len(active_signers), evidence
    return ("aligned" if aligned else "drift"), approved_count, len(active_signers), evidence


async def signoff_matrix_summary(session: AsyncSession, project_id: UUID, *, subject_type: str | None = None, user: User | None = None) -> dict[str, Any]:
    policies = list(await session.scalars(select(VersionSignoffPolicy).where(VersionSignoffPolicy.project_id == project_id)))
    signoffs = list(await session.scalars(select(VersionSubjectSignoff).join(ProjectVersionSubject).where(ProjectVersionSubject.project_id == project_id)))
    subjects = []
    if policies or signoffs:
        # Ungoverned history contributes no matrix rows. Do not load it or
        # repeat permission checks for every historical version of an item.
        signed_subject = ProjectVersionSubject.__table__.alias("signed_subject")
        has_policy = select(VersionSignoffPolicy.id).where(
            VersionSignoffPolicy.project_id == project_id,
            VersionSignoffPolicy.subject_type == ProjectVersionSubject.subject_type,
            VersionSignoffPolicy.subject_id == ProjectVersionSubject.subject_id,
        ).correlate(ProjectVersionSubject).exists()
        has_signoff = select(VersionSubjectSignoff.id).join(signed_subject,
            signed_subject.c.id == VersionSubjectSignoff.version_subject_id).where(
                signed_subject.c.project_id == project_id,
                signed_subject.c.subject_type == ProjectVersionSubject.subject_type,
                signed_subject.c.subject_id == ProjectVersionSubject.subject_id,
            ).correlate(ProjectVersionSubject).exists()
        query = select(ProjectVersionSubject).where(
            ProjectVersionSubject.project_id == project_id, or_(has_policy, has_signoff))
        if subject_type:
            query = query.where(ProjectVersionSubject.subject_type == subject_type)
        subjects = list(await session.scalars(query))
    if user and subjects:
        role = await project_role(session, project_id, user.id)
        visible, permissions = [], {}
        for item in subjects:
            access = (item.access_resource_type, item.access_resource_id)
            if access not in permissions:
                permissions[access] = await _visible_subject(session, project_id, user, item, role)
            if permissions[access]:
                visible.append(item)
        subjects = visible
    signer_ids = {item.signer_id for item in policies} | {item.signer_id for item in signoffs}
    users = {item.id: item for item in await session.scalars(select(User).where(User.id.in_(signer_ids)))} if signer_ids else {}
    grouped: dict[tuple[str, UUID], list[ProjectVersionSubject]] = defaultdict(list)
    for subject in subjects:
        if not subject_type or subject.subject_type == subject_type:
            grouped[(subject.subject_type, subject.subject_id)].append(subject)
    rows: list[dict[str, Any]] = []
    for (kind, subject_id), versions in grouped.items():
        relevant_policies = [item for item in policies if item.subject_type == kind and item.subject_id == subject_id]
        relevant_signer_ids = {item.signer_id for item in relevant_policies if item.active}
        relevant_subject_ids = {item.id for item in versions}
        relevant_signoffs = [item for item in signoffs if item.version_subject_id in relevant_subject_ids]
        if not relevant_policies and not relevant_signoffs:
            continue
        status, approved, required, evidence = _item_status(relevant_signer_ids, versions, relevant_signoffs)
        latest = max(versions, key=lambda item: item.subject_sequence)
        explanation = []
        for item in evidence:
            signer = users.get(UUID(item["signer_id"]))
            name = signer.display_name if signer else "Required signer"
            if item["status"] == "approved":
                explanation.append(f"{name} last approved V{item['approved_sequence']}")
            elif item["status"] == "changes_requested":
                explanation.append(f"{name} requested changes on V{item['decision_sequence']}")
            else:
                explanation.append(f"{name} has not approved any version")
        rows.append({
            "type": kind, "subject_id": str(subject_id), "name": latest.subject_name,
            "latest_sequence": latest.subject_sequence, "status": status,
            "approved": approved, "required": required, "drift": status == "drift", "evidence": evidence,
            "explanation": explanation,
        })

    # Existing whole-project reviews remain first-class matrix evidence.
    reviews = list(await session.scalars(select(ProjectVersionReview).where(ProjectVersionReview.project_id == project_id)))
    latest = None
    if reviews and (not subject_type or subject_type == "project"):
        latest = (await session.execute(select(ProjectVersion.id, ProjectVersion.sequence).where(
            ProjectVersion.project_id == project_id).order_by(ProjectVersion.sequence.desc()).limit(1))).first()
    if latest is not None:
        current = [item for item in reviews if item.version_id == latest.id]
        rows.append({
            "type": "project", "subject_id": str(project_id), "name": "Whole project",
            "latest_sequence": latest.sequence,
            "status": "aligned" if current and all(item.status == "approved" for item in current) else "gap",
            "approved": sum(item.status == "approved" for item in current), "required": len(current), "drift": False, "evidence": [],
            "explanation": [f"{sum(item.status == 'approved' for item in current)} of {len(current)} project reviewers approved V{latest.sequence}"],
        })
    rows.sort(key=lambda item: (item["status"] != "drift", item["type"], item["name"].casefold()))
    return {"items": rows, "counts": {"total": len(rows), "aligned": sum(item["status"] == "aligned" for item in rows), "drift": sum(item["status"] == "drift" for item in rows), "gap": sum(item["status"] == "gap" for item in rows)}}


async def signoff_matrix_detail(session: AsyncSession, project_id: UUID, subject_type: str, subject_id: UUID, *, cursor: int, limit: int, user: User | None = None) -> dict[str, Any]:
    users = {item.id: item for item in await session.scalars(select(User))}
    if subject_type == "project" and subject_id == project_id:
        versions = list(await session.scalars(select(ProjectVersion).where(ProjectVersion.project_id == project_id).order_by(ProjectVersion.sequence.desc())))
        page = versions[cursor:cursor + limit]
        reviews = list(await session.scalars(select(ProjectVersionReview).where(ProjectVersionReview.project_id == project_id)))
        signer_ids = {item.reviewer_id for item in reviews}
        return {
            "type": "project", "subject_id": str(project_id), "name": "Whole project",
            "versions": [{"id": str(item.id), "sequence": item.sequence, "label": item.label, "created_at": item.created_at.isoformat()} for item in page],
            "signers": [{"id": str(value), "display_name": users[value].display_name, "active": any(item.reviewer_id == value and item.version_id == versions[0].id for item in reviews)} for value in signer_ids if value in users],
            "cells": [{"version_id": str(item.version_id), "signer_id": str(item.reviewer_id), "status": item.status, "comment": item.comment, "decided_at": item.updated_at.isoformat()} for item in reviews if item.version_id in {value.id for value in page}],
            "next_cursor": str(cursor + limit) if cursor + limit < len(versions) else None,
        }
    versions = list(await session.scalars(select(ProjectVersionSubject).where(
        ProjectVersionSubject.project_id == project_id,
        ProjectVersionSubject.subject_type == subject_type,
        ProjectVersionSubject.subject_id == subject_id,
    ).order_by(ProjectVersionSubject.subject_sequence.desc())))
    if not versions:
        raise HTTPException(status_code=404, detail="Versioned item not found")
    if user:
        role = await project_role(session, project_id, user.id)
        if not await _visible_subject(session, project_id, user, versions[0], role):
            raise HTTPException(status_code=404, detail="Versioned item not found")
    page = versions[cursor:cursor + limit]
    policies = list(await session.scalars(select(VersionSignoffPolicy).where(
        VersionSignoffPolicy.project_id == project_id,
        VersionSignoffPolicy.subject_type == subject_type,
        VersionSignoffPolicy.subject_id == subject_id,
    )))
    signoffs = list(await session.scalars(select(VersionSubjectSignoff).where(VersionSubjectSignoff.version_subject_id.in_([item.id for item in versions]))))
    signer_ids = {item.signer_id for item in policies} | {item.signer_id for item in signoffs}
    return {
        "type": subject_type, "subject_id": str(subject_id), "name": versions[0].subject_name,
        "versions": [{"id": str(item.id), "project_version_id": str(item.version_id), "sequence": item.subject_sequence, "label": f"{versions[0].subject_name} V{item.subject_sequence}", "created_at": item.created_at.isoformat()} for item in page],
        "signers": [{"id": str(value), "display_name": users[value].display_name, "active": any(item.signer_id == value and item.active for item in policies)} for value in signer_ids if value in users],
        "cells": [{"id": str(item.id), "version_id": str(item.version_subject_id), "signer_id": str(item.signer_id), "status": item.status, "comment": item.comment, "decided_at": item.decided_at.isoformat() if item.decided_at else None} for item in signoffs if item.version_subject_id in {value.id for value in page}],
        "next_cursor": str(cursor + limit) if cursor + limit < len(versions) else None,
    }


async def scoped_release_blockers(session: AsyncSession, version_id: UUID) -> list[VersionSubjectSignoff]:
    rows = list((await session.execute(select(VersionSubjectSignoff, ProjectVersionSubject).join(ProjectVersionSubject).where(
        ProjectVersionSubject.version_id == version_id,
        VersionSubjectSignoff.status != "approved",
    ).with_for_update())).all())
    if not rows:
        return []
    project_id = rows[0][1].project_id
    active = {(item.subject_type, item.subject_id, item.signer_id) for item in await session.scalars(select(VersionSignoffPolicy).where(
        VersionSignoffPolicy.project_id == project_id,
        VersionSignoffPolicy.active.is_(True),
    ))}
    return [signoff for signoff, subject in rows if (subject.subject_type, subject.subject_id, signoff.signer_id) in active]


async def decide_subject_signoff(session: AsyncSession, project_id: UUID, version_subject_id: UUID, signoff_id: UUID, user: User, status: str, comment: str) -> VersionSubjectSignoff:
    signoff = await session.scalar(select(VersionSubjectSignoff).join(ProjectVersionSubject).where(
        VersionSubjectSignoff.id == signoff_id,
        VersionSubjectSignoff.version_subject_id == version_subject_id,
        ProjectVersionSubject.project_id == project_id,
    ).with_for_update())
    if not signoff:
        raise HTTPException(status_code=404, detail="Item sign-off not found")
    if signoff.signer_id != user.id:
        raise HTTPException(status_code=403, detail="Only the assigned signer can decide this sign-off")
    signoff.status = status
    signoff.comment = comment.strip()
    signoff.decided_at = datetime.now(timezone.utc)
    await session.flush()
    return signoff
