from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_project_event
from ..change_sets import bind_restored_bpmn_definitions_to_version
from ..database import get_session
from ..definition_platform import PLATFORM_DEFINITION_KIND, PLATFORM_SOURCE_SYSTEM
from ..dependencies import get_current_user, require_project_role
from ..content_access import effective_permission, materialize_inherited_restrictions
from ..events import next_project_sequence
from ..entitlements import effective_plan_key
from ..model_objects import create_model_object
from ..models import AIGoal, AIGoalEvent, AgentRun, Board, CanvasNode, DefinitionIdentity, DefinitionRevision, DefinitionSource, IdempotencyRecord, Organization, ProcessReleaseFeedEvent, Project, ProjectAIConfiguration, ProjectAuditEvent, ProjectChangeProposal, ProjectDocument, ProjectMembership, ProjectVersion, ProjectVersionReview, Task, TaskAssignment, Timeline, TimelineLane, TimelinePlacement, TimelineTask, User
from ..product_catalog import plan_for
from ..process_release_feed import process_release_entries, release_event_payload
from ..project_versions import (
    compare_project_versions,
    create_project_version,
    filter_version_state_for_user,
    latest_project_version,
    list_project_versions,
    project_version_board_snapshot,
    project_version_detail,
    reconstruct_version_state,
    rename_project_version,
    restore_project_state,
)
from ..schemas import (
    ProjectVersionCreate,
    ProjectVersionPatch,
    ProjectVersionRelease,
    ProjectVersionReleaseWithdrawal,
    ProjectVersionRestore,
    ProjectVersionReviewDecision,
    ProjectVersionReviewRequest,
    ReadinessRemediationPlanRequest,
)
from ..websocket_manager import connections

router = APIRouter(prefix="/projects", tags=["project versions"])


def _stage_process_release_feed_events(
    session: AsyncSession,
    *,
    project_sequence: int,
    version: ProjectVersion,
    state: dict,
    review_ids: list[str],
    event_type: str,
    definition_pin_by_identity: dict[str, dict] | None = None,
) -> None:
    """Store immutable feed payloads in the same transaction as release state."""

    entries = process_release_entries(
        version,
        state,
        review_ids=review_ids,
        definition_pin_by_identity=definition_pin_by_identity,
        # Expand eligibility only for newly persisted events. The compatibility
        # reader keeps its legacy projection so old cursors never shift.
        include_canonical_reports=True,
    )
    for ordinal, entry in enumerate(entries, start=1):
        payload = release_event_payload(entry, event_type)
        session.add(ProcessReleaseFeedEvent(
            project_id=version.project_id,
            version_id=version.id,
            definition_id=UUID(entry["costruct2_definition_id"]),
            project_sequence=project_sequence,
            ordinal=ordinal,
            event_type=event_type,
            payload=payload,
        ))


async def _lock_project_version_boundary(
    session: AsyncSession,
    project_id: UUID,
) -> Project:
    """Serialize version metadata/events behind the project content mutex."""

    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


REMEDIATION_METADATA_KEY = "_costruct_readiness_remediation"
READINESS_CHECK_KEYS = {"context", "permissions", "controls", "tasks", "version", "approval", "signoff", "rollback", "automation"}


async def _visible_project_documents(
    session: AsyncSession,
    project_id: UUID,
    user: User,
) -> list[ProjectDocument]:
    documents = list(await session.scalars(select(ProjectDocument).where(
        ProjectDocument.project_id == project_id,
        ProjectDocument.deleted_at.is_(None),
    ).order_by(ProjectDocument.updated_at.desc())))
    visible: list[ProjectDocument] = []
    for document in documents:
        if document.document_kind == "board_guide":
            if document.board_id and await effective_permission(
                session, project_id, user.id, "board", document.board_id,
            ) != "none":
                visible.append(document)
        elif not document.model_object_id or await effective_permission(
            session, project_id, user.id, "model_object", document.model_object_id,
        ) != "none":
            visible.append(document)
    return visible


async def _project_readiness_findings(session: AsyncSession, project_id: UUID, user: User) -> list[dict]:
    """Return stable, actionable findings behind the readiness score."""
    project = await session.get(Project, project_id)
    documents = await _visible_project_documents(session, project_id, user)
    boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id, Board.deleted_at.is_(None),
    )))
    board_by_id = {board.id: board for board in boards}
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_([board.id for board in boards]) if boards else False,
        CanvasNode.deleted_at.is_(None),
    )))
    node_by_id = {node.id: node for node in nodes}
    bpmn_nodes = [node for node in nodes if node.node_type in {"bpmnTask", "bpmnGateway"}]
    tasks = list(await session.scalars(select(Task).where(
        Task.project_id == project_id, Task.deleted_at.is_(None),
    )))
    task_ids = [task.id for task in tasks]
    assignments = list(await session.scalars(select(TaskAssignment).where(
        TaskAssignment.task_id.in_(task_ids),
    ))) if task_ids else []
    assignments_by_task: dict[UUID, list[TaskAssignment]] = {}
    for assignment in assignments:
        assignments_by_task.setdefault(assignment.task_id, []).append(assignment)
    scheduled_task_ids = set(await session.scalars(select(TimelineTask.task_id).where(
        TimelineTask.task_id.in_(task_ids),
    ))) if task_ids else set()
    versions = list(await session.scalars(select(ProjectVersion).where(
        ProjectVersion.project_id == project_id,
    ).order_by(ProjectVersion.sequence.desc())))
    latest = versions[0] if versions else None
    reviews = list(await session.scalars(select(ProjectVersionReview).where(
        ProjectVersionReview.project_id == project_id,
        ProjectVersionReview.version_id == latest.id if latest else False,
    ))) if latest else []
    runs = list(await session.scalars(select(AgentRun).where(AgentRun.project_id == project_id)))
    proposals = list(await session.scalars(select(ProjectChangeProposal).where(ProjectChangeProposal.project_id == project_id)))

    linked: dict[str, list[Task]] = {}
    for task in tasks:
        metadata = task.metadata_values if isinstance(task.metadata_values, dict) else {}
        remediation = metadata.get(REMEDIATION_METADATA_KEY)
        if not isinstance(remediation, dict):
            continue
        for finding_id in remediation.get("finding_ids", []):
            linked.setdefault(str(finding_id), []).append(task)

    def process_for(node: CanvasNode) -> CanvasNode | None:
        payload = node.payload if isinstance(node.payload, dict) else {}
        explicit = payload.get("bpmn_process_container_id")
        if explicit:
            try:
                candidate = node_by_id.get(UUID(str(explicit)))
                if candidate and candidate.node_type == "bpmnContainer":
                    return candidate
            except ValueError:
                pass
        cursor = node
        seen: set[UUID] = set()
        while cursor.parent_node_id and cursor.parent_node_id not in seen:
            seen.add(cursor.parent_node_id)
            cursor = node_by_id.get(cursor.parent_node_id)  # type: ignore[assignment]
            if cursor is None:
                break
            if cursor.node_type == "bpmnContainer":
                return cursor
        return None

    findings: list[dict] = []

    def canvas_label(node: CanvasNode | None, fallback: str = "") -> str:
        if node is None:
            return fallback
        raw = node.label
        if isinstance(raw, dict):
            return str(raw.get("text") or fallback).strip()
        return str(raw or fallback).strip()

    def add(*, finding_id: str, check_key: str, title: str, detail: str, missing_fields: list[str],
            group_id: str, group_label: str, source: dict, suggested_title: str,
            suggested_description: str, responsible_id: UUID | str | None = None,
            accountable_id: UUID | str | None = None) -> None:
        linked_tasks = linked.get(finding_id, [])
        findings.append({
            "id": finding_id, "check_key": check_key,
            "status": "in_plan" if any(task.status not in {"completed", "cancelled"} for task in linked_tasks) else "open",
            "title": title, "detail": detail, "missing_fields": missing_fields,
            "group": {"id": group_id, "label": group_label}, "source": source,
            "suggested_title": suggested_title, "suggested_description": suggested_description,
            "suggested_responsible_user_id": str(responsible_id) if responsible_id else None,
            "suggested_accountable_user_id": str(accountable_id) if accountable_id else None,
            "in_plan": any(task.status not in {"completed", "cancelled"} for task in linked_tasks),
            "linked_task_ids": [str(task.id) for task in linked_tasks],
        })

    if not project or len(project.description.strip()) < 40:
        add(finding_id="context:project-brief", check_key="context", title="Project brief needs more context",
            detail="The project description should explain the intended outcome, scope, constraints, and operating context.",
            missing_fields=["project description"], group_id="context:project", group_label="Project brief",
            source={"kind": "project", "id": str(project_id)}, suggested_title="Complete the project brief",
            suggested_description="Add a substantive project description covering outcome, scope, constraints, and operating context.")
    if not documents:
        add(finding_id="context:supporting-document", check_key="context", title="No supporting dossier document",
            detail="Add at least one substantive brief, decision record, or supporting evidence document.",
            missing_fields=["supporting document"], group_id="context:documents", group_label="Supporting documents",
            source={"kind": "project", "id": str(project_id)}, suggested_title="Add supporting project evidence",
            suggested_description="Create a substantive dossier document that records the project context, decisions, or supporting evidence.")
    for document in documents:
        if len(document.content.strip()) >= 40:
            continue
        add(finding_id=f"context:document:{document.id}", check_key="context", title=document.title,
            detail="This dossier document does not yet contain enough substantive evidence.", missing_fields=["substantive content"],
            group_id="context:documents", group_label="Supporting documents",
            source={"kind": "document", "id": str(document.id)}, suggested_title=f"Complete evidence in {document.title}",
            suggested_description=f"Review {document.title} and add the missing substantive project evidence.")

    for node in bpmn_nodes:
        payload = node.payload if isinstance(node.payload, dict) else {}
        raw_controls = payload.get("bpmn_financial_controls", [])
        controls = [item for item in raw_controls if isinstance(item, dict)] if isinstance(raw_controls, list) else []
        process = process_for(node)
        board = board_by_id.get(node.board_id)
        group_id = f"process:{process.id}" if process else f"board:{node.board_id}"
        node_name = canvas_label(node, "Unnamed BPMN step")
        group_label = canvas_label(process, board.name if board else "BPMN process")
        base_source = {
            "kind": "bpmn_node", "id": str(node.id), "node_id": str(node.id), "node_label": node_name,
            "board_id": str(node.board_id), "board_name": board.name if board else "",
            "process_id": str(process.id) if process else None, "process_label": canvas_label(process) if process else None,
        }
        if not controls:
            add(finding_id=f"controls:node:{node.id}", check_key="controls", title=node_name,
                detail="No governed control is attached to this BPMN task or gateway.", missing_fields=["governed control"],
                group_id=group_id, group_label=group_label, source=base_source,
                suggested_title=f"Define control evidence for {node_name}",
                suggested_description="Attach a governed control with an owner, frequency, assertions, evidence URL, active status, and a passed test.")
        for index, control in enumerate(controls):
            owner_id = control.get("owner_user_id")
            required = {
                "name": bool(str(control.get("name") or "").strip()),
                "owner": bool(str(control.get("owner_label") or owner_id or "").strip()),
                "frequency": bool(str(control.get("frequency") or "").strip()),
                "evidence": bool(str(control.get("evidence_url") or "").strip()),
                "assertions": bool([item for item in control.get("assertions", []) if str(item).strip()]) if isinstance(control.get("assertions"), list) else False,
                "active": control.get("status") == "active",
                "tested": control.get("testing_status") == "passed" and bool(str(control.get("last_tested_date") or "").strip()),
            }
            missing = [key for key, present in required.items() if not present]
            if not missing:
                continue
            control_id = str(control.get("id") or control.get("control_id") or index)
            control_name = str(control.get("name") or "Unnamed control")
            add(finding_id=f"controls:control:{node.id}:{control_id}", check_key="controls", title=control_name,
                detail=f"{node_name} is missing: {', '.join(missing)}.", missing_fields=missing,
                group_id=group_id, group_label=group_label,
                source={**base_source, "kind": "bpmn_control", "control_id": control_id},
                suggested_title=f"Complete control evidence: {control_name}",
                suggested_description=f"Complete {', '.join(missing)} for the control on {node_name}.",
                responsible_id=owner_id)

    if not bpmn_nodes:
        add(finding_id="controls:bpmn-scope", check_key="controls", title="No BPMN control scope",
            detail="Add BPMN tasks or gateways, then attach governed control evidence to the relevant steps.",
            missing_fields=["BPMN tasks or gateways", "governed controls"], group_id="controls:scope", group_label="BPMN control scope",
            source={"kind": "project", "id": str(project_id)}, suggested_title="Establish BPMN control evidence",
            suggested_description="Identify the relevant BPMN tasks and gateways and attach governed controls with ownership, frequency, assertions, evidence, and testing.")

    for task in tasks:
        task_assignments = assignments_by_task.get(task.id, [])
        missing = []
        if len(task.description.strip()) < 20:
            missing.append("description")
        if not task_assignments:
            missing.append("owner")
        if task.id not in scheduled_task_ids:
            missing.append("schedule")
        if not missing:
            continue
        responsible = next((item.user_id for item in task_assignments if item.responsibility == "responsible" and item.user_id), None)
        accountable = next((item.user_id for item in task_assignments if item.responsibility == "accountable" and item.user_id), None)
        add(finding_id=f"tasks:task:{task.id}", check_key="tasks", title=task.title,
            detail=f"This delivery task is missing: {', '.join(missing)}.", missing_fields=missing,
            group_id="tasks:delivery", group_label="Delivery tasks", source={"kind": "task", "id": str(task.id), "task_id": str(task.id)},
            suggested_title=task.title, suggested_description=task.description or f"Complete ownership, schedule, and delivery evidence for {task.title}.",
            responsible_id=responsible, accountable_id=accountable)
    if not tasks:
        add(finding_id="tasks:delivery-scope", check_key="tasks", title="No delivery tasks",
            detail="Create delivery work that can evidence ownership, schedule, and completion.",
            missing_fields=["delivery task", "owner", "schedule"], group_id="tasks:delivery", group_label="Delivery tasks",
            source={"kind": "project", "id": str(project_id)}, suggested_title="Establish governed delivery work",
            suggested_description="Create the delivery activities required to execute the project, with substantive descriptions, ownership, and dates.")

    if not versions:
        add(finding_id="version:first-baseline", check_key="version", title="No immutable baseline",
            detail="The project has not yet saved its first immutable version.", missing_fields=["saved version"],
            group_id="version:baseline", group_label="Version baseline", source={"kind": "project", "id": str(project_id)},
            suggested_title="Save the first project baseline", suggested_description="Review the current project and save an immutable version as the governance baseline.")
    if latest and not reviews:
        add(finding_id=f"approval:version:{latest.id}", check_key="approval", title=f"V{latest.sequence} has no reviewer",
            detail="Assign a reviewer to the latest immutable project version.", missing_fields=["reviewer"],
            group_id="approval:latest", group_label="Latest-version approval", source={"kind": "version", "id": str(latest.id), "version_id": str(latest.id)},
            suggested_title=f"Review and approve V{latest.sequence}", suggested_description="Assign an appropriate reviewer and record the approval decision for the current baseline.")
    if not latest:
        add(finding_id="approval:first-baseline", check_key="approval", title="No baseline available for approval",
            detail="Save the first immutable version before assigning a governance reviewer.", missing_fields=["version", "reviewer"],
            group_id="approval:latest", group_label="Latest-version approval", source={"kind": "project", "id": str(project_id)},
            suggested_title="Create and review the first baseline", suggested_description="Save the first immutable project version, assign a reviewer, and record the approval decision.")
    for review in reviews:
        if review.status == "approved":
            continue
        add(finding_id=f"approval:review:{review.id}", check_key="approval", title="Version approval is outstanding",
            detail=f"The assigned review is {review.status.replace('_', ' ')}.", missing_fields=["approval"],
            group_id="approval:latest", group_label="Latest-version approval", source={"kind": "review", "id": str(review.id), "version_id": str(review.version_id)},
            suggested_title="Resolve the outstanding version review", suggested_description="Address reviewer feedback and record approval for the current baseline.", responsible_id=review.reviewer_id)
    from ..version_governance import signoff_matrix_summary
    signoff_rows = [
        item for item in (await signoff_matrix_summary(session, project_id, user=user))["items"]
        if item["type"] != "project" and item["required"]
    ]
    for item in signoff_rows:
        if item["status"] == "aligned":
            continue
        mismatch = "; ".join(item.get("explanation", [])) or "Required signers are not aligned on the newest item version."
        add(
            finding_id=f"signoff:{item['type']}:{item['subject_id']}",
            check_key="signoff",
            title=f"{item['subject_name']} sign-off {item['status']}",
            detail=mismatch,
            missing_fields=["current-version sign-off"],
            group_id="signoff:alignment",
            group_label="Sign-off alignment",
            source={"kind": item["type"], "id": item["subject_id"]},
            suggested_title=f"Align sign-offs for {item['subject_name']}",
            suggested_description="Review the signer/version mismatch and complete decisions on the newest item version.",
        )
    released = any(version.release_status == "released" for version in versions)
    if not released or len(versions) < 2:
        add(finding_id="rollback:release-path", check_key="rollback", title="Release and rollback evidence is incomplete",
            detail="Create an approved release and retain at least one prior restore point.", missing_fields=[*([] if released else ["approved release"]), *([] if len(versions) >= 2 else ["prior restore point"])],
            group_id="rollback:release", group_label="Release and rollback", source={"kind": "version", "id": str(latest.id) if latest else str(project_id), "version_id": str(latest.id) if latest else None},
            suggested_title="Establish release and rollback evidence", suggested_description="Complete version review, publish an approved release, and retain a prior immutable restore point.")
    for run in runs:
        if run.status != "failed":
            continue
        add(finding_id=f"automation:run:{run.id}", check_key="automation", title=run.title,
            detail="This governed automation run failed and needs review.", missing_fields=["successful run"],
            group_id="automation:runs", group_label="Automation runs", source={"kind": "run", "id": str(run.id)},
            suggested_title=f"Resolve failed automation: {run.title}", suggested_description="Investigate the failed governed run, resolve its cause, and retain the outcome as evidence.")
    for proposal in proposals:
        if proposal.status != "pending":
            continue
        add(finding_id=f"automation:proposal:{proposal.id}", check_key="automation", title=proposal.summary,
            detail="This governed change proposal is awaiting review.", missing_fields=["review decision"],
            group_id="automation:proposals", group_label="Governed proposals", source={"kind": "proposal", "id": str(proposal.id)},
            suggested_title=f"Review proposal: {proposal.summary}"[:300], suggested_description="Review the governed proposal and approve or reject it with an evidence-based decision.")
    return findings


@router.post("/{project_id}/versions", status_code=201)
async def save_project_version(
    project_id: UUID,
    payload: ProjectVersionCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    version = await create_project_version(
        session,
        project_id,
        user,
        payload.label,
        commit=False,
    )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project_version.saved",
        entity_type="project_version",
        entity_id=version.id,
        data={"sequence": version.sequence, "label": version.label, "artifact_kind": version.artifact_kind},
    )
    await session.commit()
    versions = await list_project_versions(session, project_id, limit=1)
    return versions[0] if versions else {
        "id": str(version.id),
        "project_id": str(project_id),
        "sequence": version.sequence,
        "label": version.label,
    }


@router.get("/{project_id}/versions")
async def get_project_versions(
    project_id: UUID,
    limit: int = Query(default=200, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    organization = await session.scalar(
        select(Organization)
        .join(Project, Project.organization_id == Organization.id)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
    )
    if organization is None:
        raise HTTPException(status_code=404, detail="Project not found")
    history_limit = (await plan_for(session, effective_plan_key(organization)))["max_historical_model_count"]
    effective_limit = min(limit, history_limit) if history_limit is not None else limit
    versions = await list_project_versions(session, project_id, effective_limit)
    from ..version_governance import attach_visible_subjects
    return await attach_visible_subjects(session, project_id, user, versions)


@router.get("/{project_id}/governance/readiness")
async def get_project_governance_readiness(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Compute a live dossier/readiness view from existing canonical evidence."""
    await require_project_role(session, project_id, user)
    versions = list(await session.scalars(select(ProjectVersion).where(
        ProjectVersion.project_id == project_id,
    ).order_by(ProjectVersion.sequence.desc())))
    documents = await _visible_project_documents(session, project_id, user)
    memberships = list(await session.scalars(select(ProjectMembership).where(
        ProjectMembership.project_id == project_id,
    )))
    project = await session.get(Project, project_id)
    ai_configuration = await session.scalar(select(ProjectAIConfiguration).where(
        ProjectAIConfiguration.project_id == project_id,
    ))
    bpmn_nodes = list(await session.scalars(
        select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type.in_(("bpmnTask", "bpmnGateway")),
        )
    ))
    tasks = list(await session.scalars(select(Task).where(
        Task.project_id == project_id,
        Task.deleted_at.is_(None),
    ).order_by(Task.updated_at.desc())))
    task_ids = [task.id for task in tasks]
    assignments = list(await session.scalars(select(TaskAssignment).where(
        TaskAssignment.task_id.in_(task_ids),
    ))) if task_ids else []
    scheduled_task_ids = set(await session.scalars(select(TimelineTask.task_id).where(
        TimelineTask.task_id.in_(task_ids),
    ))) if task_ids else set()
    proposals = list(await session.scalars(select(ProjectChangeProposal).where(
        ProjectChangeProposal.project_id == project_id,
    ).order_by(ProjectChangeProposal.created_at.desc())))
    runs = list(await session.scalars(select(AgentRun).where(
        AgentRun.project_id == project_id,
    ).order_by(AgentRun.created_at.desc())))
    audit_events = list(await session.scalars(select(ProjectAuditEvent).where(
        ProjectAuditEvent.project_id == project_id,
    ).order_by(ProjectAuditEvent.created_at.desc()).limit(30)))
    latest = versions[0] if versions else None
    reviews = list(await session.scalars(select(ProjectVersionReview).where(
        ProjectVersionReview.project_id == project_id,
        ProjectVersionReview.version_id == latest.id if latest else False,
    ))) if latest else []

    def check(key: str, label: str, status: str, detail: str, points: int, max_points: int) -> dict:
        return {"key": key, "label": label, "status": status, "detail": detail, "points": points, "max_points": max_points}

    control_evidence: list[dict] = []
    for node in bpmn_nodes:
        payload = node.payload if isinstance(node.payload, dict) else {}
        raw_controls = payload.get("bpmn_financial_controls", [])
        for raw_control in raw_controls if isinstance(raw_controls, list) else []:
            if not isinstance(raw_control, dict):
                continue
            owner = str(raw_control.get("owner_label") or raw_control.get("owner_user_id") or "").strip()
            assertions = raw_control.get("assertions") if isinstance(raw_control.get("assertions"), list) else []
            required = {
                "name": bool(str(raw_control.get("name") or "").strip()),
                "owner": bool(owner),
                "frequency": bool(str(raw_control.get("frequency") or "").strip()),
                "evidence": bool(str(raw_control.get("evidence_url") or "").strip()),
                "assertions": bool([item for item in assertions if str(item).strip()]),
                "active": raw_control.get("status") == "active",
                "tested": raw_control.get("testing_status") == "passed" and bool(str(raw_control.get("last_tested_date") or "").strip()),
            }
            missing = [key for key, present in required.items() if not present]
            control_evidence.append({
                "id": str(raw_control.get("id") or ""), "node_id": str(node.id),
                "control_id": str(raw_control.get("control_id") or ""),
                "name": str(raw_control.get("name") or "Unnamed control"), "owner": owner,
                "status": str(raw_control.get("status") or "draft"),
                "testing_status": str(raw_control.get("testing_status") or "not_tested"),
                "evidence_complete": not missing, "missing_fields": missing,
            })

    assignment_task_ids = {item.task_id for item in assignments}
    task_evidence: list[dict] = []
    for task in tasks:
        custom_metadata = task.metadata_values if isinstance(task.metadata_values, dict) else {}
        has_custom_evidence = any(
            not str(key).startswith("_") and value not in (None, "", [], {})
            for key, value in custom_metadata.items()
        )
        required = {
            "description": len(task.description.strip()) >= 20,
            "owner": task.id in assignment_task_ids,
            "schedule": task.id in scheduled_task_ids,
        }
        missing = [key for key, present in required.items() if not present]
        task_evidence.append({
            "id": str(task.id), "title": task.title, "status": task.status,
            "evidence_complete": not missing, "missing_fields": missing,
            "has_custom_evidence": has_custom_evidence,
        })

    meaningful_documents = [document for document in documents if len(document.content.strip()) >= 40]
    project_description_ready = bool(project and len(project.description.strip()) >= 40)
    contextual_signals = int(project_description_ready) + int(bool(documents)) + int(len(meaningful_documents) == len(documents) and bool(documents))
    ready_controls = [item for item in control_evidence if item["evidence_complete"]]
    deficient_controls = [item for item in control_evidence if item["status"] in {"deficient", "remediating"} or item["testing_status"] == "failed"]
    ready_tasks = [item for item in task_evidence if item["evidence_complete"]]

    approved_reviews = [review for review in reviews if review.status == "approved"]
    from ..version_governance import signoff_matrix_summary
    signoff_rows = [
        item for item in (await signoff_matrix_summary(session, project_id, user=user))["items"]
        if item["type"] != "project" and item["required"]
    ]
    signoff_drift = [item for item in signoff_rows if item["status"] == "drift"]
    signoff_gaps = [item for item in signoff_rows if item["status"] == "gap"]
    signoff_status = "blocked" if signoff_gaps else "partial" if signoff_drift else "ready" if signoff_rows else "missing"
    signoff_detail = (
        f"{len(signoff_gaps)} governed items have approval gaps; {len(signoff_drift)} have cross-version drift"
        if signoff_rows else "No item-level signer policy is configured"
    )
    checks = [
        check("context", "Contextual quality", "ready" if contextual_signals == 3 else "partial" if contextual_signals else "missing",
              f"{len(meaningful_documents)} of {len(documents)} documents have substantive content; project brief {'is' if project_description_ready else 'is not'} sufficiently described",
              15 if contextual_signals == 3 else 7 if contextual_signals else 0, 15),
        check("permissions", "Bounded AI permissions", "ready",
              f"Context is {str(ai_configuration.context_policy if ai_configuration else 'project_and_selection').replace('_', ' ')}; writes are {str(ai_configuration.write_policy if ai_configuration else 'governed_review').replace('_', ' ')}",
              15, 15),
        check("controls", "BPMN control evidence", "blocked" if deficient_controls else "ready" if control_evidence and len(ready_controls) == len(control_evidence) else "partial" if control_evidence else "missing",
              f"{len(ready_controls)} of {len(control_evidence)} controls have an owner, frequency, assertions, evidence and a passed test" if control_evidence else f"No governed controls are attached across {len(bpmn_nodes)} BPMN tasks and gateways",
              0 if deficient_controls else 15 if control_evidence and len(ready_controls) == len(control_evidence) else 7 if control_evidence else 0, 15),
        check("tasks", "Task ownership and evidence", "ready" if task_evidence and len(ready_tasks) == len(task_evidence) else "partial" if task_evidence else "missing",
              f"{len(ready_tasks)} of {len(task_evidence)} tasks are described, scheduled and assigned" if task_evidence else "No delivery tasks are available to evidence ownership and schedule",
              10 if task_evidence and len(ready_tasks) == len(task_evidence) else 5 if task_evidence else 0, 10),
        check("version", "Immutable baseline", "ready" if versions else "missing",
              f"Version {latest.sequence} is the current immutable baseline" if latest else "Save the first project version", 15 if versions else 0, 15),
        check("approval", "Approval path", "ready" if reviews and len(approved_reviews) == len(reviews) else "partial" if reviews else "missing",
              f"{len(approved_reviews)} of {len(reviews)} latest-version reviews approved" if reviews else "No reviewer is assigned to the latest version", 10 if reviews and len(approved_reviews) == len(reviews) else 5 if reviews else 0, 10),
        check("signoff", "Sign-off alignment", signoff_status, signoff_detail,
              0 if signoff_gaps else 2 if signoff_drift else 5 if signoff_rows else 0, 5),
        check("rollback", "Release and rollback", "ready" if any(item.release_status == "released" for item in versions) and len(versions) > 1 else "partial" if versions else "missing",
              "Released evidence and a prior rollback point exist" if any(item.release_status == "released" for item in versions) and len(versions) > 1 else "Create an approved release and retain a prior restore point", 10 if any(item.release_status == "released" for item in versions) and len(versions) > 1 else 5 if versions else 0, 10),
        check("automation", "Governed automation", "blocked" if any(run.status == "failed" for run in runs) else "partial" if any(item.status == "pending" for item in proposals) else "ready",
              f"{sum(item.status == 'pending' for item in proposals)} proposals await review; {sum(run.status == 'failed' for run in runs)} runs failed", 0 if any(run.status == "failed" for run in runs) else 2 if any(item.status == "pending" for item in proposals) else 5, 5),
    ]
    score = sum(item["points"] for item in checks)
    result = {
        "score": score,
        "status": "ready" if score >= 80 else "controlled" if score >= 55 else "not_ready",
        "checks": checks,
        "counts": {
            "versions": len(versions), "documents": len(documents), "members": len(memberships),
            "reviews": len(reviews), "released_versions": sum(item.release_status == "released" for item in versions),
            "pending_proposals": sum(item.status == "pending" for item in proposals),
            "failed_runs": sum(run.status == "failed" for run in runs),
            "bpmn_control_nodes": len(bpmn_nodes), "bpmn_controls": len(control_evidence),
            "ready_bpmn_controls": len(ready_controls), "tasks": len(task_evidence), "ready_tasks": len(ready_tasks),
            "signoff_drift": len(signoff_drift), "signoff_gaps": len(signoff_gaps),
        },
        "dossier": {
            "versions": [{"id": item.id, "sequence": item.sequence, "label": item.label, "release_status": item.release_status, "created_at": item.created_at} for item in versions[:8]],
            "documents": [{"id": item.id, "title": item.title, "updated_at": item.updated_at} for item in documents[:8]],
            "proposals": [{"id": item.id, "summary": item.summary, "operation": item.operation, "status": item.status, "created_at": item.created_at} for item in proposals[:8]],
            "runs": [{"id": item.id, "title": item.title, "status": item.status, "created_at": item.created_at} for item in runs[:8]],
            "controls": control_evidence[:20],
            "tasks": task_evidence[:20],
            "signoffs": signoff_rows[:20],
            "context": {"project_description_ready": project_description_ready, "meaningful_documents": len(meaningful_documents)},
            "audit": [{"id": item.id, "event_type": item.event_type, "entity_type": item.entity_type, "source": item.source, "created_at": item.created_at} for item in audit_events],
        },
    }
    findings = await _project_readiness_findings(session, project_id, user)
    for item in result["checks"]:
        check_findings = [finding for finding in findings if finding["check_key"] == item["key"]]
        item["finding_count"] = len(check_findings)
        item["in_plan_count"] = sum(bool(finding["in_plan"]) for finding in check_findings)
        item["drilldown_available"] = bool(check_findings)
    return result


@router.get("/{project_id}/governance/readiness/checks/{check_key}")
async def get_project_governance_readiness_check(
    project_id: UUID,
    check_key: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    if check_key not in READINESS_CHECK_KEYS:
        raise HTTPException(status_code=404, detail="Readiness check not found")
    findings = [item for item in await _project_readiness_findings(session, project_id, user) if item["check_key"] == check_key]
    return {"check_key": check_key, "total": len(findings), "offset": offset, "limit": limit, "findings": findings[offset:offset + limit]}


@router.get("/{project_id}/governance/remediation-targets")
async def get_project_governance_remediation_targets(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    timelines = list(await session.scalars(select(Timeline).where(
        Timeline.project_id == project_id, Timeline.deleted_at.is_(None),
    ).order_by(Timeline.updated_at.desc())))
    timeline_ids = [timeline.id for timeline in timelines]
    lanes = list(await session.scalars(select(TimelineLane).where(
        TimelineLane.timeline_id.in_(timeline_ids),
    ).order_by(TimelineLane.timeline_id, TimelineLane.sort_order))) if timeline_ids else []
    placements = list(await session.scalars(select(TimelinePlacement).where(
        TimelinePlacement.timeline_id.in_(timeline_ids),
    ))) if timeline_ids else []
    boards = list(await session.scalars(select(Board).where(
        Board.id.in_([placement.board_id for placement in placements]),
    ))) if placements else []
    board_names = {board.id: board.name for board in boards}
    return {"timelines": [{
        "id": str(timeline.id), "name": timeline.name, "revision": timeline.revision,
        "range_start": timeline.range_start, "range_end": timeline.range_end,
        "lanes": [{"id": str(lane.id), "parent_id": str(lane.parent_id) if lane.parent_id else None, "label": lane.label, "sort_order": lane.sort_order, "sibling_order": lane.sibling_order} for lane in lanes if lane.timeline_id == timeline.id],
        "placements": [{"board_id": str(placement.board_id), "board_name": board_names.get(placement.board_id, ""), "canvas_node_id": str(placement.canvas_node_id)} for placement in placements if placement.timeline_id == timeline.id],
    } for timeline in timelines]}


@router.post("/{project_id}/governance/remediation-plan")
async def apply_project_governance_remediation_plan(
    project_id: UUID,
    payload: ReadinessRemediationPlanRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    operation_type = f"readiness_remediation:{project_id}"
    if not payload.dry_run:
        stored = await session.scalar(select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == user.id,
            IdempotencyRecord.request_id == payload.client_request_id,
            IdempotencyRecord.operation_type == operation_type,
        ))
        if stored:
            return stored.result

    timeline = await session.scalar(select(Timeline).where(
        Timeline.id == payload.timeline_id, Timeline.project_id == project_id,
        Timeline.deleted_at.is_(None),
    ).with_for_update() if not payload.dry_run else select(Timeline).where(
        Timeline.id == payload.timeline_id, Timeline.project_id == project_id,
        Timeline.deleted_at.is_(None),
    ))
    if not timeline:
        raise HTTPException(status_code=404, detail="Programme plan not found")
    if timeline.revision != payload.base_revision:
        raise HTTPException(status_code=409, detail={"code": "stale_revision", "currentRevision": timeline.revision})

    findings = {item["id"]: item for item in await _project_readiness_findings(session, project_id, user)}
    requested_ids = [finding_id for item in payload.items for finding_id in item.finding_ids]
    missing_ids = [finding_id for finding_id in requested_ids if finding_id not in findings]
    if missing_ids:
        raise HTTPException(status_code=409, detail={"code": "readiness_changed", "findingIds": missing_ids})

    member_ids = set(await session.scalars(select(ProjectMembership.user_id).where(ProjectMembership.project_id == project_id)))
    member_ids.add((await session.get(Project, project_id)).owner_id)  # type: ignore[union-attr]
    selected_user_ids = {item.responsible_user_id for item in payload.items} | {item.accountable_user_id for item in payload.items}
    invalid_users = selected_user_ids - member_ids
    if invalid_users:
        raise HTTPException(status_code=422, detail={"code": "invalid_assignees", "userIds": [str(item) for item in invalid_users]})
    users = list(await session.scalars(select(User).where(User.id.in_(selected_user_ids))))
    users_by_id = {item.id: item for item in users}

    lanes = list(await session.scalars(select(TimelineLane).where(
        TimelineLane.timeline_id == timeline.id,
    ).order_by(TimelineLane.sort_order)))
    lane_by_id = {lane.id: lane for lane in lanes}
    default_lane = lane_by_id.get(payload.lane_id) if payload.lane_id else next((lane for lane in lanes if lane.label.casefold() == "readiness remediation"), None)
    if payload.lane_id and not default_lane:
        raise HTTPException(status_code=422, detail={"code": "invalid_lane", "laneId": str(payload.lane_id)})
    will_create_lane = default_lane is None
    warnings: list[str] = []
    for item in payload.items:
        if item.lane_id and item.lane_id not in lane_by_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_lane", "laneId": str(item.lane_id)})
        if item.finish_date > (timeline.range_end or item.finish_date):
            warnings.append(f"The plan range will expand through {item.finish_date.isoformat()}.")
        if any(findings[finding_id]["in_plan"] for finding_id in item.finding_ids):
            warnings.append(f"{item.title} already has active remediation work; applying will reuse its linked task where possible.")

    preview_items = [{
        **item.model_dump(by_alias=True, mode="json"),
        "sourceKinds": sorted({findings[finding_id]["source"]["kind"] for finding_id in item.finding_ids}),
        "action": "update" if len(item.finding_ids) == 1 and findings[item.finding_ids[0]]["source"].get("task_id") else "create",
    } for item in payload.items]
    base_result = {
        "dryRun": payload.dry_run, "canApply": True, "timelineId": str(timeline.id),
        "timelineRevision": timeline.revision, "lane": {"id": str(default_lane.id) if default_lane else None, "label": default_lane.label if default_lane else "Readiness remediation", "willCreate": will_create_lane},
        "warnings": list(dict.fromkeys(warnings)), "items": preview_items,
        "summary": {"activities": len(payload.items), "findings": len(requested_ids)},
    }
    if payload.dry_run:
        return base_result

    if default_lane is None:
        default_lane = TimelineLane(timeline_id=timeline.id, label="Readiness remediation", sort_order=len(lanes), collapsed=False, base_height=56)
        session.add(default_lane)
        await session.flush()
        lane_by_id[default_lane.id] = default_lane

    created_task_ids: list[str] = []
    updated_task_ids: list[str] = []
    timeline_task_ids: list[str] = []
    schedules = list(await session.scalars(select(TimelineTask).where(TimelineTask.timeline_id == timeline.id)))
    schedule_by_task = {schedule.task_id: schedule for schedule in schedules}
    existing_assignments = list(await session.scalars(select(TaskAssignment).where(
        TaskAssignment.task_id.in_([UUID(findings[finding_id]["source"]["task_id"]) for finding_id in requested_ids if findings[finding_id]["source"].get("task_id")]),
    ))) if any(findings[finding_id]["source"].get("task_id") for finding_id in requested_ids) else []
    assignment_keys = {(item.task_id, item.subject_key, item.responsibility) for item in existing_assignments}

    for item in payload.items:
        item_findings = [findings[finding_id] for finding_id in item.finding_ids]
        source_task_id = item_findings[0]["source"].get("task_id") if len(item_findings) == 1 else None
        task = await session.get(Task, UUID(source_task_id)) if source_task_id else None
        metadata = task.metadata_values.copy() if task and isinstance(task.metadata_values, dict) else {}
        remediation = {
            "schema_version": 1, "check_key": item_findings[0]["check_key"],
            "group_id": item_findings[0]["group"]["id"], "finding_ids": item.finding_ids,
            "source_refs": [finding["source"] for finding in item_findings],
        }
        metadata[REMEDIATION_METADATA_KEY] = remediation
        if task:
            task.title = item.title.strip()
            if item.description.strip():
                task.description = item.description.strip()
            task.metadata_values = metadata
            updated_task_ids.append(str(task.id))
        else:
            model_object = await create_model_object(session, project_id=project_id, object_type="activity", name=item.title.strip())
            task = Task(model_object_id=model_object.id, project_id=project_id, title=model_object.name,
                        description=item.description.strip(), status="not_started", progress=0,
                        is_milestone=item.start_date == item.finish_date, metadata_values=metadata)
            session.add(task)
            await session.flush()
            created_task_ids.append(str(task.id))

        lane = lane_by_id.get(item.lane_id) if item.lane_id else default_lane
        schedule = schedule_by_task.get(task.id)
        if schedule:
            schedule.start_date, schedule.finish_date, schedule.lane_id = item.start_date, item.finish_date, lane.id
            schedule.revision += 1
        else:
            schedule = TimelineTask(timeline_id=timeline.id, task_id=task.id, sibling_order=len(schedules),
                                    lane_id=lane.id, stack_index=0, start_date=item.start_date, finish_date=item.finish_date)
            session.add(schedule)
            await session.flush()
            schedules.append(schedule)
            schedule_by_task[task.id] = schedule
        timeline_task_ids.append(str(schedule.id))

        for responsibility, user_id in (("responsible", item.responsible_user_id), ("accountable", item.accountable_user_id)):
            subject_key = f"user:{user_id}"
            key = (task.id, subject_key, responsibility)
            if key in assignment_keys:
                continue
            assigned_user = users_by_id[user_id]
            session.add(TaskAssignment(task_id=task.id, user_id=user_id, subject_key=subject_key,
                                       subject_label=assigned_user.display_name or assigned_user.email,
                                       responsibility=responsibility))
            assignment_keys.add(key)

    starts = [item.start_date for item in payload.items]
    finishes = [item.finish_date for item in payload.items]
    timeline.range_start = min([date for date in [timeline.range_start, *starts] if date is not None])
    timeline.range_end = max([date for date in [timeline.range_end, *finishes] if date is not None])
    timeline.revision += 1
    result = {
        **base_result, "dryRun": False, "timelineRevision": timeline.revision,
        "lane": {"id": str(default_lane.id), "label": default_lane.label, "willCreate": will_create_lane},
        "createdTaskIds": created_task_ids, "updatedTaskIds": updated_task_ids,
        "timelineTaskIds": timeline_task_ids,
        "placements": [{"boardId": str(item.board_id), "canvasNodeId": str(item.canvas_node_id)} for item in await session.scalars(select(TimelinePlacement).where(TimelinePlacement.timeline_id == timeline.id))],
    }
    record_project_event(session, project_id=project_id, actor_id=user.id, event_type="governance.remediation_planned",
                         entity_type="timeline", entity_id=timeline.id,
                         data={"finding_count": len(requested_ids), "activity_count": len(payload.items), "timeline_revision": timeline.revision})
    session.add(IdempotencyRecord(user_id=user.id, request_id=payload.client_request_id,
                                  operation_type=operation_type, result=result,
                                  expires_at=datetime.now(timezone.utc) + timedelta(days=7)))
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {"type": "governance.remediation_planned", "projectId": str(project_id),
                                              "projectSequence": sequence, "timelineId": str(timeline.id), "actorId": str(user.id)})
    return result


@router.get("/{project_id}/versions/{version_id}")
async def get_project_version(
    project_id: UUID,
    version_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    detail = await project_version_detail(session, project_id, version_id, user.id)
    if not detail:
        raise HTTPException(status_code=404, detail="Project version not found")
    return detail


@router.get("/{project_id}/versions/{version_id}/compare")
async def compare_project_version(
    project_id: UUID,
    version_id: UUID,
    from_version_id: UUID = Query(),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    comparison = await compare_project_versions(
        session,
        project_id,
        from_version_id,
        version_id,
        user.id,
    )
    if not comparison:
        raise HTTPException(status_code=404, detail="Project version not found")
    return comparison


@router.patch("/{project_id}/versions/{version_id}")
async def patch_project_version(
    project_id: UUID,
    version_id: UUID,
    payload: ProjectVersionPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    try:
        renamed = await rename_project_version(session, project_id, version_id, payload.label)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if not renamed:
        raise HTTPException(status_code=404, detail="Project version not found")
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project_version.renamed",
        entity_type="project_version",
        entity_id=version_id,
        data={"label": payload.label.strip()},
    )
    await session.commit()
    detail = await project_version_detail(session, project_id, version_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Project version not found")
    return detail


@router.post("/{project_id}/versions/{version_id}/restore")
async def restore_project_version(
    project_id: UUID,
    version_id: UUID,
    _payload: ProjectVersionRestore,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "administrator")
    project = await session.scalar(select(Project).where(
        Project.id == project_id,
        Project.deleted_at.is_(None),
    ).with_for_update())
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    target = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ))
    if not target:
        raise HTTPException(status_code=404, detail="Project version not found")
    try:
        target_state = await reconstruct_version_state(session, target)
        latest = await latest_project_version(session, project_id)
        safety = await create_project_version(
            session,
            project_id,
            user,
            f"Before restoring V{target.sequence}",
            commit=False,
        )
        await materialize_inherited_restrictions(session, project_id, user.id)
        await restore_project_state(session, project_id, target_state, user_id=user.id)
        from ..table_contracts import audit as audit_shared_tables
        shared_report = await audit_shared_tables(session, project_id)
        if any(
            member["status"] == "missing" or (member["mode"] == "enforced" and member["status"] != "aligned")
            for contract in shared_report["contracts"]
            for member in contract["members"]
        ) or any(contract["source"].get("status") == "missing" for contract in shared_report["contracts"]):
            raise HTTPException(status_code=409, detail="The restored version contains a broken enforced shared structure contract")
        restored = await create_project_version(
            session,
            project_id,
            user,
            f"Restored V{target.sequence}: {target.label}",
            commit=False,
        )
        await bind_restored_bpmn_definitions_to_version(
            session,
            project_id=project_id,
            version_id=restored.id,
        )
        from ..bpmn.draft_history import replay_restored_drafts
        await replay_restored_drafts(session, project_id=project_id, user_id=user.id)
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type="project_version.restored",
            entity_type="project_version",
            entity_id=restored.id,
            data={
                "target_version_id": str(target.id),
                "target_sequence": target.sequence,
                "previous_latest_version_id": str(latest.id) if latest else None,
                "safety_version_id": str(safety.id),
            },
        )
        project_sequence = await next_project_sequence(session, project_id)
        await session.commit()
    except ValueError as error:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception:
        await session.rollback()
        raise

    detail = await project_version_detail(session, project_id, restored.id)
    await connections.broadcast(project_id, {
        "type": "project.version.restored",
        "projectId": str(project_id),
        "projectSequence": project_sequence,
        "actorId": str(user.id),
        "targetVersionId": str(target.id),
        "restoredVersionId": str(restored.id),
    })
    return {
        "target_version_id": str(target.id),
        "safety_version_id": str(safety.id),
        "board_ids": sorted(target_state.get("sections", {}).get("boards", {}).keys()),
        "restored_version": detail,
    }


@router.post("/{project_id}/versions/{version_id}/release")
async def release_project_version(
    project_id: UUID,
    version_id: UUID,
    payload: ProjectVersionRelease,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Publish one immutable version after every assigned reviewer has approved it."""
    await require_project_role(session, project_id, user, "administrator")
    await _lock_project_version_boundary(session, project_id)
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ).with_for_update())
    if not version:
        raise HTTPException(status_code=404, detail="Project version not found")
    if version.release_status == "released":
        detail = await project_version_detail(session, project_id, version_id)
        if not detail:
            raise HTTPException(status_code=404, detail="Project version not found")
        return detail
    if version.goal_id:
        goal = await session.scalar(select(AIGoal).where(
            AIGoal.id == version.goal_id,
            AIGoal.project_id == project_id,
        ))
        if goal and goal.final_version_id == version.id and goal.status != "completed":
            raise HTTPException(status_code=409, detail={
                "code": "goal_lead_approval_required",
                "message": "The Goal's assigned lead reviewer must approve this final version before release.",
            })

    reviews = list(await session.scalars(select(ProjectVersionReview).where(
        ProjectVersionReview.version_id == version_id,
        ProjectVersionReview.project_id == project_id,
    ).with_for_update()))
    if not reviews:
        raise HTTPException(status_code=409, detail={
            "code": "release_requires_review",
            "message": "Request and approve at least one review before publishing this release.",
        })
    blocking = [review for review in reviews if review.status != "approved"]
    if blocking:
        raise HTTPException(status_code=409, detail={
            "code": "release_reviews_not_approved",
            "message": "Every assigned reviewer must approve this version before it can be released.",
            "blocking_reviews": len(blocking),
            "statuses": sorted({review.status for review in blocking}),
        })

    from ..version_governance import scoped_release_blockers
    scoped_blocking = await scoped_release_blockers(session, version_id)
    if scoped_blocking:
        raise HTTPException(status_code=409, detail={
            "code": "release_item_signoffs_not_approved",
            "message": "Every required item signer must approve this version before it can be released.",
            "blocking_signoffs": len(scoped_blocking),
            "statuses": sorted({item.status for item in scoped_blocking}),
        })

    release_state = await reconstruct_version_state(session, version)
    sections = release_state.get("sections", {})
    pinned_definitions = list((sections.get("definition_placement_bindings", {}) or {}).values())
    projected_model_ids = {
        str(model_object_id)
        for model_object_id, model_object in (sections.get("model_objects", {}) or {}).items()
        if isinstance(model_object, dict)
        and isinstance(model_object.get("metadata_values"), dict)
        and isinstance(model_object["metadata_values"].get("definition_projection"), dict)
    }
    pinned_node_ids = {str(binding.get("canvas_node_id")) for binding in pinned_definitions}
    unpinned_source_nodes = [
        str(node_id)
        for node_id, node in (sections.get("canvas_nodes", {}) or {}).items()
        if isinstance(node, dict)
        and (
            str(node.get("model_object_id")) in projected_model_ids
            or str(node.get("source_model_object_id")) in projected_model_ids
        )
        and str(node_id) not in pinned_node_ids
    ]
    if unpinned_source_nodes:
        raise HTTPException(status_code=409, detail={
            "code": "definition_placement_pin_required",
            "message": "Every source-backed canvas item must pin an exact definition revision.",
            "canvas_node_ids": unpinned_source_nodes,
        })
    if pinned_definitions:
        identity_ids = {UUID(str(binding["identity_id"])) for binding in pinned_definitions}
        revision_ids = {UUID(str(binding["revision_id"])) for binding in pinned_definitions}
        identities = {row.id: row for row in await session.scalars(select(DefinitionIdentity).where(DefinitionIdentity.id.in_(identity_ids)))}
        revisions = {row.id: row for row in await session.scalars(select(DefinitionRevision).where(DefinitionRevision.id.in_(revision_ids)))}
        sources = {row.id: row for row in await session.scalars(select(DefinitionSource).where(
            DefinitionSource.id.in_({identity.source_id for identity in identities.values()})
        ))}
        blockers: list[dict[str, str]] = []
        compatibility_required: list[dict[str, str]] = []
        for binding in pinned_definitions:
            identity_id = UUID(str(binding["identity_id"]))
            revision_id = UUID(str(binding["revision_id"]))
            identity = identities.get(identity_id)
            revision = revisions.get(revision_id)
            source = sources.get(identity.source_id) if identity else None
            if identity is None or revision is None or source is None:
                blockers.append({"identity_id": str(identity_id), "reason": "projection_record_missing"})
                continue
            if (
                identity.project_id != project_id
                or source.project_id != project_id
                or revision.identity_id != identity.id
                or str(binding.get("project_id")) != str(project_id)
            ):
                blockers.append({"identity_id": str(identity_id), "reason": "projection_project_mismatch"})
            elif binding.get("semantic_digest") != revision.semantic_digest:
                blockers.append({"identity_id": str(identity_id), "reason": "pinned_digest_mismatch"})
            elif binding.get("digest_contract_version") != revision.digest_contract_version:
                blockers.append({"identity_id": str(identity_id), "reason": "pinned_digest_contract_mismatch"})
            elif not revision.authoritative or revision.lifecycle not in {"approved", "scheduled", "active", "superseded"}:
                blockers.append({"identity_id": str(identity_id), "reason": "draft_definition"})
            elif source.verification_state != "verified" or identity.verification_state != "verified":
                blockers.append({"identity_id": str(identity_id), "reason": identity.verification_state})
            elif identity.tombstone or identity.source_lifecycle == "withdrawn":
                blockers.append({"identity_id": str(identity_id), "reason": "withdrawn"})
            elif identity.successor_identity_id or identity.source_lifecycle == "superseded":
                decision = payload.definition_compatibility_decisions.get(str(identity.id), "").strip()
                if not decision:
                    compatibility_required.append({"identity_id": str(identity.id), "name": identity.canonical_name})
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "definition_release_blocked",
                "message": "One or more pinned source definitions cannot enter a release.",
                "definitions": blockers,
            })
        if compatibility_required:
            raise HTTPException(status_code=409, detail={
                "code": "definition_compatibility_decision_required",
                "message": "Record why each superseded definition remains compatible before release.",
                "definitions": compatibility_required,
            })

    has_definition_source = await session.scalar(select(DefinitionSource.id).where(
        DefinitionSource.project_id == project_id,
        DefinitionSource.deleted_at.is_(None),
        DefinitionSource.state == "active",
    ).limit(1)) is not None
    catalogue_roles_required = await session.scalar(select(DefinitionSource.id).where(
        DefinitionSource.project_id == project_id,
        DefinitionSource.deleted_at.is_(None),
        DefinitionSource.state == "active",
        DefinitionSource.role_binding_policy == "catalogue_required",
    ).limit(1)) is not None
    bpmn_definitions = list((release_state.get("sections", {}).get("bpmn_definitions", {}) or {}).values())
    source_references: list[dict] = []
    release_definition_pins: dict[str, dict] = {}
    missing_catalogue_bindings: list[str] = []
    manual_lane_bindings: list[dict[str, str]] = []
    for definition in bpmn_definitions:
        semantic = definition.get("semantic_document", {}) if isinstance(definition, dict) else {}
        process = semantic.get("process", {}) if isinstance(semantic, dict) else {}
        catalogue = process.get("catalogue_binding") if isinstance(process, dict) else None
        if isinstance(catalogue, dict):
            source_references.append({**catalogue, "_binding_type": "catalogue"})
        elif has_definition_source:
            missing_catalogue_bindings.append(str(definition.get("id") or "unknown"))
        for lane in semantic.get("lanes", []) if isinstance(semantic, dict) and isinstance(semantic.get("lanes"), list) else []:
            actor = lane.get("actor_binding") if isinstance(lane, dict) else None
            source_reference = actor.get("source_reference") if isinstance(actor, dict) else None
            if isinstance(source_reference, dict) and source_reference.get("kind") == PLATFORM_DEFINITION_KIND:
                source_references.append({
                    **source_reference,
                    "_binding_type": "business_role",
                    "_actor_binding": actor,
                })
            elif catalogue_roles_required and isinstance(actor, dict) and actor.get("actor_kind") in {"human", "agent"}:
                manual_lane_bindings.append({"lane_key": str(lane.get("key") or "unknown"), "reason": "exact_source_reference_required"})
    if missing_catalogue_bindings or manual_lane_bindings:
        raise HTTPException(status_code=409, detail={
            "code": "bpmn_definition_source_binding_required",
            "message": "Bind each BPMN process and every human or AI role lane to exact definition-library revisions before release.",
            "definitions": missing_catalogue_bindings,
            "lanes": manual_lane_bindings,
        })
    if source_references:
        try:
            referenced_identity_ids = {UUID(str(reference["identity_id"])) for reference in source_references}
            referenced_revision_ids = {UUID(str(reference["revision_id"])) for reference in source_references}
        except (KeyError, ValueError, TypeError):
            raise HTTPException(status_code=409, detail={
                "code": "bpmn_definition_source_binding_invalid",
                "message": "A BPMN source binding is incomplete.",
            }) from None
        identities = {row.id: row for row in await session.scalars(select(DefinitionIdentity).where(DefinitionIdentity.id.in_(referenced_identity_ids)))}
        revisions = {row.id: row for row in await session.scalars(select(DefinitionRevision).where(DefinitionRevision.id.in_(referenced_revision_ids)))}
        definition_sources = {
            row.id: row
            for row in await session.scalars(select(DefinitionSource).where(
                DefinitionSource.id.in_({identity.source_id for identity in identities.values()})
            ))
        }
        revisions_by_identity: dict[UUID, set[UUID]] = {}
        for reference in source_references:
            identity_id = UUID(str(reference["identity_id"]))
            revisions_by_identity.setdefault(identity_id, set()).add(UUID(str(reference["revision_id"])))
        mixed_revision_identities = [
            str(identity_id)
            for identity_id, revision_ids in revisions_by_identity.items()
            if len(revision_ids) > 1
        ]
        if mixed_revision_identities:
            raise HTTPException(status_code=409, detail={
                "code": "mixed_definition_revisions",
                "message": "One BPMN release cannot use multiple revisions of the same definition identity.",
                "identity_ids": mixed_revision_identities,
            })
        blockers: list[dict[str, str]] = []
        compatibility_required: list[dict[str, str]] = []
        for reference in source_references:
            identity_id = UUID(str(reference["identity_id"]))
            revision_id = UUID(str(reference["revision_id"]))
            identity = identities.get(identity_id)
            revision = revisions.get(revision_id)
            revision_payload = revision.payload if revision is not None and isinstance(revision.payload, dict) else {}
            binding_type = reference.get("_binding_type")
            if identity is None or revision is None or revision.identity_id != identity_id:
                blockers.append({"identity_id": str(identity_id), "reason": "projection_record_missing"})
            elif identity.project_id != project_id:
                blockers.append({"identity_id": str(identity_id), "reason": "projection_project_mismatch"})
            elif (
                identity.source_id not in definition_sources
                or definition_sources[identity.source_id].state != "active"
                or definition_sources[identity.source_id].verification_state != "verified"
            ):
                blockers.append({"identity_id": str(identity_id), "reason": "source_unverifiable"})
            elif str(reference.get("source_id")) != str(identity.source_id):
                blockers.append({"identity_id": str(identity_id), "reason": "source_id_mismatch"})
            elif reference.get("semantic_key") != identity.semantic_key:
                blockers.append({"identity_id": str(identity_id), "reason": "semantic_key_mismatch"})
            elif str(reference.get("source_version")) != revision.source_version:
                blockers.append({"identity_id": str(identity_id), "reason": "source_version_mismatch"})
            elif reference.get("digest_contract_version") != revision.digest_contract_version:
                blockers.append({"identity_id": str(identity_id), "reason": "digest_contract_mismatch"})
            elif reference.get("semantic_digest", reference.get("digest")) != revision.semantic_digest:
                blockers.append({"identity_id": str(identity_id), "reason": "source_digest_mismatch"})
            elif binding_type == "catalogue" and identity.definition_kind != "catalogue_item":
                blockers.append({"identity_id": str(identity_id), "reason": "definition_kind_mismatch"})
            elif binding_type == "catalogue" and any(
                reference.get(field) != revision_payload.get(field)
                for field in (
                    "catalogue_key", "service_key", "process_definition_key",
                    "process_definition_version", "process_definition_digest",
                )
            ):
                blockers.append({"identity_id": str(identity_id), "reason": "catalogue_binding_mismatch"})
            elif binding_type == "business_role" and identity.definition_kind != "business_role":
                blockers.append({"identity_id": str(identity_id), "reason": "definition_kind_mismatch"})
            elif binding_type == "business_role" and (
                not isinstance(reference.get("_actor_binding"), dict)
                or reference["_actor_binding"].get("role_release", {}).get("release_key") != revision_payload.get("release_key")
                or str(reference["_actor_binding"].get("role_release", {}).get("version")) != revision.source_version
                or reference["_actor_binding"].get("role_release", {}).get("content_digest") != revision_payload.get("role_release_digest")
                or reference["_actor_binding"].get("primary_business_role", {}).get("role_key") != revision_payload.get("role_key")
                or reference["_actor_binding"].get("primary_business_role", {}).get("role_version") != revision_payload.get("role_version")
                or reference["_actor_binding"].get("primary_business_role", {}).get("name") != revision.canonical_name
                or reference["_actor_binding"].get("primary_business_role", {}).get("kind") != revision_payload.get("kind")
                or (
                    reference["_actor_binding"].get("actor_kind") == "agent"
                    and not str(revision_payload.get("kind") or "").endswith("_agent")
                )
                or (
                    reference["_actor_binding"].get("actor_kind") == "human"
                    and str(revision_payload.get("kind") or "").endswith("_agent")
                )
                or (
                    reference["_actor_binding"].get("actor_kind") == "agent"
                    and reference["_actor_binding"].get("supported_business_role_key")
                    != (
                        revision_payload.get("supported_roles", [{}])[0].get("role_key")
                        if len(revision_payload.get("supported_roles", [])) == 1
                        else None
                    )
                )
                or (
                    reference["_actor_binding"].get("actor_kind") == "agent"
                    and reference["_actor_binding"].get("non_human_actor")
                    != revision_payload.get("agent_actor")
                )
            ):
                blockers.append({"identity_id": str(identity_id), "reason": "business_role_binding_mismatch"})
            elif binding_type == "business_role" and {
                (
                    str(selected.get("application_key") or ""),
                    str(selected.get("application_version_reference") or ""),
                    str(selected.get("role_key") or ""),
                    str(selected.get("name") or ""),
                )
                for selected in reference["_actor_binding"].get("application_roles", [])
                if isinstance(selected, dict)
            } != {
                (
                    str(available.get("application_key") or ""),
                    str(available.get("application_version_reference") or ""),
                    str(available.get("role_key") or ""),
                    str(available.get("name") or ""),
                )
                for available in revision_payload.get("application_roles", [])
                if isinstance(available, dict)
            }:
                blockers.append({"identity_id": str(identity_id), "reason": "application_role_binding_mismatch"})
            elif not revision.authoritative or revision.lifecycle not in {"approved", "scheduled", "active", "superseded"}:
                blockers.append({"identity_id": str(identity_id), "reason": "draft_definition"})
            elif identity.verification_state != "verified" or identity.tombstone or identity.source_lifecycle == "withdrawn":
                blockers.append({"identity_id": str(identity_id), "reason": identity.verification_state if identity.verification_state != "verified" else "withdrawn"})
            elif binding_type == "catalogue" and (identity.successor_identity_id or identity.source_lifecycle == "superseded"):
                if not payload.definition_compatibility_decisions.get(str(identity_id), "").strip():
                    compatibility_required.append({"identity_id": str(identity_id), "name": identity.canonical_name})
            if identity is not None and revision is not None and revision.identity_id == identity.id:
                release_definition_pins[str(identity.id)] = {
                    "source_system": PLATFORM_SOURCE_SYSTEM,
                    "definition_kind": identity.definition_kind.replace("_", "-"),
                    "stable_id": identity.semantic_key,
                    "revision_id": revision.source_revision_id,
                    "version": revision.source_version,
                    "semantic_digest": revision.semantic_digest,
                    "digest_contract_version": revision.digest_contract_version,
                    "lifecycle": (
                        "superseded"
                        if identity.successor_identity_id or identity.source_lifecycle == "superseded"
                        else revision.lifecycle
                    ),
                    "compatibility_decision": (
                        payload.definition_compatibility_decisions.get(str(identity.id), "").strip()
                        or None
                    ),
                }
        application_role_requests: dict[str, tuple[dict, str]] = {}
        for reference in source_references:
            actor = reference.get("_actor_binding")
            if not isinstance(actor, dict):
                continue
            release_key = str((actor.get("role_release") or {}).get("release_key") or "")
            source_version = str(reference.get("source_version") or "")
            for selected in actor.get("application_roles", []):
                if not isinstance(selected, dict):
                    continue
                semantic_key = ":".join((
                    release_key,
                    str(selected.get("application_key") or ""),
                    str(selected.get("role_key") or ""),
                ))
                previous_request = application_role_requests.get(semantic_key)
                if previous_request is not None and previous_request[1] != source_version:
                    blockers.append({
                        "identity_id": semantic_key,
                        "reason": "mixed_application_role_revisions",
                    })
                    continue
                application_role_requests[semantic_key] = (selected, source_version)
        if application_role_requests:
            application_identities = {
                row.semantic_key: row
                for row in await session.scalars(select(DefinitionIdentity).where(
                    DefinitionIdentity.project_id == project_id,
                    DefinitionIdentity.definition_kind == "application_role",
                    DefinitionIdentity.semantic_key.in_(application_role_requests),
                ))
            }
            for semantic_key, (selected, source_version) in application_role_requests.items():
                identity = application_identities.get(semantic_key)
                revision = None if identity is None else await session.scalar(
                    select(DefinitionRevision).where(
                        DefinitionRevision.identity_id == identity.id,
                        DefinitionRevision.source_version == source_version,
                    ).order_by(DefinitionRevision.created_at.desc()).limit(1)
                )
                revision_payload = revision.payload if revision is not None else {}
                if identity is None or revision is None:
                    blockers.append({"identity_id": semantic_key, "reason": "application_role_projection_missing"})
                    continue
                if (
                    selected.get("application_key") != revision_payload.get("application_key")
                    or selected.get("application_version_reference")
                    != revision_payload.get("application_version_reference")
                    or selected.get("role_key") != revision_payload.get("role_key")
                    or selected.get("name") != revision.canonical_name
                ):
                    blockers.append({"identity_id": str(identity.id), "reason": "application_role_binding_mismatch"})
                elif (
                    identity.verification_state != "verified"
                    or identity.tombstone
                    or identity.source_lifecycle == "withdrawn"
                    or not revision.authoritative
                    or revision.lifecycle not in {"approved", "scheduled", "active", "superseded"}
                ):
                    blockers.append({"identity_id": str(identity.id), "reason": "application_role_unavailable"})
                elif identity.successor_identity_id or identity.source_lifecycle == "superseded":
                    if not payload.definition_compatibility_decisions.get(str(identity.id), "").strip():
                        compatibility_required.append({
                            "identity_id": str(identity.id),
                            "name": identity.canonical_name,
                        })
                release_definition_pins[str(identity.id)] = {
                    "source_system": PLATFORM_SOURCE_SYSTEM,
                    "definition_kind": "application-role",
                    "stable_id": identity.semantic_key,
                    "revision_id": revision.source_revision_id,
                    "version": revision.source_version,
                    "semantic_digest": revision.semantic_digest,
                    "digest_contract_version": revision.digest_contract_version,
                    "lifecycle": (
                        "superseded"
                        if identity.successor_identity_id or identity.source_lifecycle == "superseded"
                        else revision.lifecycle
                    ),
                    "compatibility_decision": (
                        payload.definition_compatibility_decisions.get(str(identity.id), "").strip()
                        or None
                    ),
                }
        if blockers:
            raise HTTPException(status_code=409, detail={
                "code": "bpmn_definition_source_binding_blocked",
                "message": "A BPMN source binding is missing, withdrawn, unverified or not released.",
                "definitions": blockers,
            })
        if compatibility_required:
            raise HTTPException(status_code=409, detail={
                "code": "definition_compatibility_decision_required",
                "message": "Record why each superseded definition remains compatible before release.",
                "definitions": compatibility_required,
            })

    version.release_status = "released"
    version.release_notes = payload.release_notes.strip()
    version.released_at = datetime.now(timezone.utc)
    version.released_by_id = user.id
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project_version.released",
        entity_type="project_version",
        entity_id=version_id,
        data={
            "sequence": version.sequence,
            "label": version.label,
            "review_count": len(reviews),
            "release_notes": version.release_notes,
            "definition_compatibility_decisions": payload.definition_compatibility_decisions,
        },
    )
    project_sequence = await next_project_sequence(session, project_id)
    _stage_process_release_feed_events(
        session,
        project_sequence=project_sequence,
        version=version,
        state=release_state,
        review_ids=[str(review.id) for review in reviews if review.status == "approved"],
        event_type="released",
        definition_pin_by_identity=release_definition_pins,
    )
    await session.commit()
    detail = await project_version_detail(session, project_id, version_id)
    await connections.broadcast(project_id, {
        "type": "project.version.released",
        "projectId": str(project_id),
        "projectSequence": project_sequence,
        "actorId": str(user.id),
        "versionId": str(version_id),
    })
    if not detail:
        raise HTTPException(status_code=404, detail="Project version not found")
    return detail


@router.post("/{project_id}/versions/{version_id}/release/withdraw")
async def withdraw_project_version_release(
    project_id: UUID,
    version_id: UUID,
    payload: ProjectVersionReleaseWithdrawal,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Withdraw a published release without deleting its version or release evidence."""
    await require_project_role(session, project_id, user, "administrator")
    await _lock_project_version_boundary(session, project_id)
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ).with_for_update())
    if not version:
        raise HTTPException(status_code=404, detail="Project version not found")
    if version.release_status != "released":
        raise HTTPException(status_code=409, detail={
            "code": "version_not_released",
            "message": "Only a published release can be withdrawn.",
        })

    version.release_status = "withdrawn"
    reason = payload.reason.strip()
    withdrawn_state = await reconstruct_version_state(session, version)
    review_ids = [
        str(value)
        for value in await session.scalars(
            select(ProjectVersionReview.id).where(
                ProjectVersionReview.project_id == project_id,
                ProjectVersionReview.version_id == version.id,
                ProjectVersionReview.status == "approved",
            )
        )
    ]
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project_version.release_withdrawn",
        entity_type="project_version",
        entity_id=version_id,
        data={"sequence": version.sequence, "label": version.label, "reason": reason},
    )
    project_sequence = await next_project_sequence(session, project_id)
    _stage_process_release_feed_events(
        session,
        project_sequence=project_sequence,
        version=version,
        state=withdrawn_state,
        review_ids=review_ids,
        event_type="withdrawn",
    )
    await session.commit()
    detail = await project_version_detail(session, project_id, version_id)
    await connections.broadcast(project_id, {
        "type": "project.version.release_withdrawn",
        "projectId": str(project_id),
        "projectSequence": project_sequence,
        "actorId": str(user.id),
        "versionId": str(version_id),
    })
    if not detail:
        raise HTTPException(status_code=404, detail="Project version not found")
    return detail


def review_view(review: ProjectVersionReview, reviewer: User) -> dict:
    return {
        "id": review.id,
        "project_id": review.project_id,
        "version_id": review.version_id,
        "reviewer": {
            "id": reviewer.id,
            "display_name": reviewer.display_name,
            "email": reviewer.email,
        },
        "requested_by_id": review.requested_by_id,
        "goal_id": review.goal_id,
        "is_lead": review.is_lead,
        "status": review.status,
        "comment": review.comment,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
    }


@router.get("/{project_id}/versions/{version_id}/reviews")
async def get_project_version_reviews(
    project_id: UUID,
    version_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ))
    if not version:
        raise HTTPException(status_code=404, detail="Project version not found")
    rows = (await session.execute(
        select(ProjectVersionReview, User)
        .join(User, User.id == ProjectVersionReview.reviewer_id)
        .where(ProjectVersionReview.version_id == version_id)
        .order_by(ProjectVersionReview.created_at)
    )).all()
    return [review_view(review, reviewer) for review, reviewer in rows]


@router.post("/{project_id}/versions/{version_id}/reviews", status_code=201)
async def request_project_version_review(
    project_id: UUID,
    version_id: UUID,
    payload: ProjectVersionReviewRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    if payload.is_lead:
        await require_project_role(session, project_id, user, "administrator")
    await _lock_project_version_boundary(session, project_id)
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ).with_for_update())
    if not version:
        raise HTTPException(status_code=404, detail="Project version not found")
    if version.release_status == "released":
        raise HTTPException(status_code=409, detail={
            "code": "released_version_reviews_locked",
            "message": "Withdraw this release before changing its review evidence.",
        })
    reviewer = await session.get(User, payload.reviewer_id)
    if not reviewer or not reviewer.is_active:
        raise HTTPException(status_code=422, detail={"code": "invalid_reviewer"})
    try:
        await require_project_role(session, project_id, reviewer)
    except HTTPException as error:
        raise HTTPException(status_code=422, detail={"code": "reviewer_not_in_project"}) from error
    reviewer_state = await reconstruct_version_state(session, version)
    _visible_state, protected = await filter_version_state_for_user(
        session, project_id, reviewer.id, reviewer_state
    )
    if protected["boards"] or protected["items"]:
        raise HTTPException(status_code=422, detail={
            "code": "reviewer_cannot_access_complete_version",
            "message": "Choose a reviewer who can inspect all protected content in this version.",
            "protected_content": protected,
        })
    review = await session.scalar(select(ProjectVersionReview).where(
        ProjectVersionReview.version_id == version_id,
        ProjectVersionReview.reviewer_id == reviewer.id,
    ))
    goal: AIGoal | None = None
    if payload.is_lead:
        if not version.goal_id:
            raise HTTPException(status_code=409, detail={
                "code": "lead_review_requires_goal_version",
                "message": "A lead reviewer can only be assigned to a Goal final version.",
            })
        goal = await session.scalar(select(AIGoal).where(
            AIGoal.id == version.goal_id,
            AIGoal.project_id == project_id,
        ).with_for_update())
        if not goal or goal.status != "awaiting_review" or goal.final_version_id != version.id:
            raise HTTPException(status_code=409, detail={
                "code": "goal_not_awaiting_this_review",
                "message": "This version is not the Goal final version currently awaiting review.",
            })
        existing_lead = await session.scalar(select(ProjectVersionReview).where(
            ProjectVersionReview.goal_id == goal.id,
            ProjectVersionReview.is_lead.is_(True),
        ).with_for_update())
        if existing_lead and (not review or existing_lead.id != review.id):
            existing_lead.is_lead = False
            await session.flush()
    if review:
        review.requested_by_id = user.id
        review.status = "pending"
        review.comment = payload.comment.strip()
        if version.goal_id and review.goal_id is None:
            review.goal_id = version.goal_id
        if payload.is_lead:
            review.goal_id = goal.id if goal else None
            review.is_lead = True
    else:
        review = ProjectVersionReview(
            project_id=project_id,
            version_id=version_id,
            reviewer_id=reviewer.id,
            requested_by_id=user.id,
            goal_id=version.goal_id,
            is_lead=payload.is_lead,
            status="pending",
            comment=payload.comment.strip(),
        )
        session.add(review)
        await session.flush()
    if goal:
        goal.review_id = review.id
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project_version.review_requested",
        entity_type="project_version",
        entity_id=version_id,
        data={
            "reviewer_id": str(reviewer.id),
            "goal_id": str(review.goal_id) if review.goal_id else None,
            "is_lead": review.is_lead,
        },
    )
    await session.commit()
    await session.refresh(review)
    return review_view(review, reviewer)


@router.patch("/{project_id}/versions/{version_id}/reviews/{review_id}")
async def decide_project_version_review(
    project_id: UUID,
    version_id: UUID,
    review_id: UUID,
    payload: ProjectVersionReviewDecision,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    await _lock_project_version_boundary(session, project_id)
    version = await session.scalar(select(ProjectVersion).where(
        ProjectVersion.id == version_id,
        ProjectVersion.project_id == project_id,
    ).with_for_update())
    if not version:
        raise HTTPException(status_code=404, detail="Project version not found")
    review = await session.scalar(select(ProjectVersionReview).where(
        ProjectVersionReview.id == review_id,
        ProjectVersionReview.project_id == project_id,
        ProjectVersionReview.version_id == version_id,
    ).with_for_update())
    if not review:
        raise HTTPException(status_code=404, detail="Project version review not found")
    if review.reviewer_id != user.id:
        raise HTTPException(status_code=403, detail="Only the assigned reviewer can decide this review")
    reviewer_state = await reconstruct_version_state(session, version)
    _visible_state, protected = await filter_version_state_for_user(
        session, project_id, user.id, reviewer_state
    )
    if protected["boards"] or protected["items"]:
        raise HTTPException(status_code=403, detail={
            "code": "protected_version_content",
            "message": "This review cannot be decided until you can inspect the complete version.",
            "protected_content": protected,
        })
    if version.release_status == "released":
        raise HTTPException(status_code=409, detail={
            "code": "released_version_reviews_locked",
            "message": "Withdraw this release before changing its review evidence.",
        })
    goal: AIGoal | None = None
    if review.is_lead and review.goal_id:
        goal = await session.scalar(select(AIGoal).where(
            AIGoal.id == review.goal_id,
            AIGoal.project_id == project_id,
        ).with_for_update())
        if not goal or goal.review_id != review.id or goal.final_version_id != version.id:
            raise HTTPException(status_code=409, detail={
                "code": "stale_goal_lead_review",
                "message": "This review is no longer the Goal's assigned lead review.",
            })
        already_matching = (
            payload.status == "approved" and goal.status == "completed"
        ) or (
            payload.status == "changes_requested" and goal.status == "paused" and review.status == "changes_requested"
        )
        if goal.status != "awaiting_review" and not already_matching:
            raise HTTPException(status_code=409, detail={
                "code": "goal_not_awaiting_review",
                "message": "The Goal is no longer awaiting a lead review decision.",
            })
    review.status = payload.status
    review.comment = payload.comment.strip()
    if goal and goal.status == "awaiting_review":
        now = datetime.now(timezone.utc)
        if payload.status == "approved":
            goal.status = "completed"
            goal.active_slot = None
            goal.completed_at = now
            goal.pause_reason = ""
            goal_event_type = "goal.completed"
            goal_message = "The assigned lead reviewer approved the Goal result."
        else:
            goal.status = "paused"
            goal.active_slot = True
            goal.completed_at = None
            goal.pause_reason = review.comment
            goal_event_type = "goal.changes_requested"
            goal_message = review.comment
        session.add(AIGoalEvent(
            goal_id=goal.id,
            project_id=project_id,
            actor_id=user.id,
            event_type=goal_event_type,
            message=goal_message,
            data={"review_id": str(review.id), "version_id": str(version.id)},
        ))
        record_project_event(
            session,
            project_id=project_id,
            actor_id=user.id,
            event_type=f"ai_{goal_event_type}",
            entity_type="ai_goal",
            entity_id=goal.id,
            source="user",
            data={
                "review_id": str(review.id),
                "version_id": str(version.id),
                "review_status": payload.status,
                "comment": review.comment,
            },
        )
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type=f"project_version.review_{payload.status}",
        entity_type="project_version",
        entity_id=version_id,
        data={"review_id": str(review.id), "comment": review.comment},
    )
    await session.commit()
    await session.refresh(review)
    return review_view(review, user)


@router.get("/{project_id}/audit-events")
async def get_project_audit_events(
    project_id: UUID,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    rows = (await session.execute(
        select(ProjectAuditEvent, User)
        .outerjoin(User, User.id == ProjectAuditEvent.actor_id)
        .where(ProjectAuditEvent.project_id == project_id)
        .order_by(ProjectAuditEvent.created_at.desc(), ProjectAuditEvent.id.desc())
        .limit(limit)
    )).all()
    return [{
        "id": event.id,
        "project_id": event.project_id,
        "actor": ({
            "id": actor.id,
            "display_name": actor.display_name,
            "email": actor.email,
        } if actor else None),
        "event_type": event.event_type,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "source": event.source,
        "request_id": event.request_id,
        "data": event.data,
        "created_at": event.created_at,
    } for event, actor in rows]


@router.get("/{project_id}/versions/{version_id}/boards/{board_id}/snapshot")
async def get_project_version_board_snapshot(
    project_id: UUID,
    version_id: UUID,
    board_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    snapshot = await project_version_board_snapshot(session, project_id, version_id, board_id, user.id)
    if not snapshot:
        raise HTTPException(status_code=404, detail="This board did not exist in the selected version")
    return snapshot
