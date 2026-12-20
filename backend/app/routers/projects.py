from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import base64
import re
from time import perf_counter
from uuid import UUID, uuid4

from ..item_appearance import ITEM_APPEARANCE, apply_item_appearance

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from ..ai_access import effective_member_ai_access
from ..audit import record_project_event
from ..content_access import effective_permission, require_content_permission
from ..content_access_bulk import effective_model_object_permissions
from ..database import get_session
from ..dependencies import ROLE_LEVEL, get_current_user, project_role, require_project_role, require_project_roster_access
from ..entitlements import enforce_project_capacity, enforce_project_member_capacity, lock_project_collaboration_boundary, require_organization_creator
from ..events import next_project_sequence
from ..node_colour_defaults import normalize_node_colour_defaults
from ..model_objects import AESTHETIC_MODEL_OBJECT_TYPES, create_model_object, model_object_view
from ..mcp_proposals import proposal_view
from ..models import Board, BoardFolder, BpmnDefinition, CanvasEdge, CanvasNode, ContentAccessGrant, ContentAccessPolicy, DatabaseInstance, DefinitionIdentity, ModelObject, ModelObjectFolder, OrganizationMembership, Project, ProjectChangeProposal, ProjectInvitation, ProjectMembership, ProjectPresenceLease, ProjectVersion, ProjectVersionArtifact, ProjectVersionReview, ProjectVersionSubject, Task, TaskAssignment, Timeline, TimelineDependency, TimelineTask, User, UserProjectPreference, VersionSignoffPolicy, VersionSubjectSignoff
from ..portfolio import build_portfolio_summary
from ..project_versions import filter_version_state_for_user, reconstruct_version_state
from ..project_users import is_pending_project_user, project_user_email
from ..schemas import BoardFolderCreate, BoardFolderPatch, MemberAIAccessPatch, MembershipCreate, MembershipPatch, ModelObjectCreate, ModelObjectFolderCreate, ModelObjectFolderPatch, ModelObjectPatch, ProjectCreate, ProjectPaneState, ProjectPreferenceUpdate, ProjectView
from ..serialization import model_dict
from ..websocket_manager import connections
from ..canvas_relationships import filter_relationship_neighborhood, relationship_neighborhood, truncate_relationship_neighborhood
from ..model_explorer import model_object_neighborhood

router = APIRouter(prefix="/projects", tags=["projects"])


def encode_model_object_summary_cursor(name: str, object_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{name.lower()}\0{object_id}".encode()).decode().rstrip("=")


def decode_model_object_summary_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        name, object_id = base64.urlsafe_b64decode(padded.encode()).decode().split("\0", 1)
        return name, UUID(object_id)
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(status_code=422, detail={"code": "invalid_catalogue_cursor"}) from error


@router.get("/{project_id}/model-explorer")
async def get_model_explorer(
    project_id: UUID,
    focus_object_id: UUID,
    board_id: UUID | None = None,
    view: str = "relationships",
    depth: int = 1,
    relationship_type: str | None = Query(default=None, max_length=80),
    direction: str | None = None,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Explore canonical model objects with board occurrences as provenance."""

    await require_project_role(session, project_id, user, "viewer")
    try:
        return await model_object_neighborhood(
            session,
            project_id,
            user,
            focus_object_id=focus_object_id,
            board_id=board_id,
            view=view,
            depth=depth,
            relationship_type=relationship_type,
            direction=direction,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Content resource not found") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.get("/{project_id}/relationships")
async def get_project_relationships(
    project_id: UUID,
    node_id: UUID | None = None,
    model_object_id: UUID | None = None,
    board_id: UUID | None = None,
    scope: str = "project",
    depth: int = 1,
    semantic_type: str | None = None,
    direction: str | None = None,
    query: str | None = Query(default=None, max_length=120),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "viewer")
    if board_id is not None:
        await require_content_permission(session, project_id, user, "board", board_id, "view")
    if model_object_id is not None:
        await require_content_permission(session, project_id, user, "model_object", model_object_id, "view")
    try:
        candidate = await relationship_neighborhood(
            session, project_id, node_id=node_id, model_object_id=model_object_id,
            board_id=board_id, scope=scope, depth=depth,
        )
        visible_node_ids: set[UUID] = set()
        for node in candidate["nodes"]:
            node_board_id = UUID(node["boardId"])
            node_object_id = UUID(node["modelObjectId"]) if node.get("modelObjectId") else None
            node_source_id = UUID(node["sourceModelObjectId"]) if node.get("sourceModelObjectId") else None
            if await effective_permission(session, project_id, user.id, "board", node_board_id) == "none":
                continue
            if node_object_id and await effective_permission(session, project_id, user.id, "model_object", node_object_id) == "none":
                continue
            if node_source_id and await effective_permission(session, project_id, user.id, "model_object", node_source_id) == "none":
                continue
            visible_node_ids.add(UUID(node["id"]))
        if not any(UUID(item) in visible_node_ids for item in candidate["startingNodeIds"]):
            raise HTTPException(status_code=404, detail="Content resource not found")
        result = await relationship_neighborhood(
            session, project_id, node_id=node_id, model_object_id=model_object_id,
            board_id=board_id, scope=scope, depth=depth, visible_node_ids=visible_node_ids,
        )
        if not result["startingNodeIds"]:
            raise HTTPException(status_code=404, detail="Content resource not found")
        filtered = filter_relationship_neighborhood(
            result,
            semantic_type=semantic_type,
            direction=direction,
            query=query,
        )
        return truncate_relationship_neighborhood(filtered)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


async def project_membership_view(
    session: AsyncSession,
    project_id: UUID,
    member: User,
    *,
    membership: ProjectMembership | None,
    role: str,
) -> dict:
    access = await effective_member_ai_access(session, project_id, member.id)
    direct_ai = membership.ai_enabled if membership else True
    direct_goal = membership.goal_enabled if membership else True
    return {
        "id": membership.id if membership else None,
        "user_id": member.id,
        "email": project_user_email(member),
        "display_name": member.display_name,
        "role": role,
        "needs_email": is_pending_project_user(member),
        "ai_access": "allowed" if direct_ai else "blocked",
        "goal_access": "allowed" if direct_goal else "blocked",
        "effective_ai_access": "allowed" if access.ai_enabled else "blocked",
        "effective_goal_access": "allowed" if access.goal_enabled else "blocked",
        "restriction_source": access.restriction_source,
    }

def model_object_folder_view(folder: ModelObjectFolder) -> dict:
    return model_dict(folder, "id", "project_id", "parent_folder_id", "root_group", "name", "sort_order", "created_at", "updated_at")


def board_folder_view(folder: BoardFolder) -> dict:
    return model_dict(folder, "id", "project_id", "parent_folder_id", "name", "sort_order", "created_at", "updated_at")


def model_object_folder_descendant_ids(folders: list[ModelObjectFolder], folder_id: UUID) -> set[UUID]:
    children_by_parent: dict[UUID, list[UUID]] = defaultdict(list)
    for candidate in folders:
        if candidate.parent_folder_id is not None:
            children_by_parent[candidate.parent_folder_id].append(candidate.id)
    visited: set[UUID] = {folder_id}
    descendants: set[UUID] = set()
    pending = list(children_by_parent.get(folder_id, []))
    while pending:
        candidate_id = pending.pop()
        if candidate_id in visited:
            continue
        visited.add(candidate_id)
        descendants.add(candidate_id)
        pending.extend(children_by_parent.get(candidate_id, []))
    return descendants


def board_folder_descendant_ids(folders: list[BoardFolder], folder_id: UUID) -> set[UUID]:
    children_by_parent: dict[UUID, list[UUID]] = defaultdict(list)
    for candidate in folders:
        if candidate.parent_folder_id is not None:
            children_by_parent[candidate.parent_folder_id].append(candidate.id)
    visited: set[UUID] = {folder_id}
    descendants: set[UUID] = set()
    pending = list(children_by_parent.get(folder_id, []))
    while pending:
        candidate_id = pending.pop()
        if candidate_id in visited:
            continue
        visited.add(candidate_id)
        descendants.add(candidate_id)
        pending.extend(children_by_parent.get(candidate_id, []))
    return descendants


async def broadcast_catalogue_change(session: AsyncSession, project_id: UUID, user: User, entity_type: str, entity_id: UUID) -> int:
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "model.catalogue.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityType": entity_type,
        "entityId": str(entity_id),
    })
    return sequence


async def model_object_usage_count(session: AsyncSession, item: ModelObject) -> int:
    node_count = await session.scalar(select(func.count(CanvasNode.id)).where(
        or_(
            CanvasNode.model_object_id == item.id,
            CanvasNode.source_model_object_id == item.id,
        ),
        CanvasNode.deleted_at.is_(None),
    )) or 0
    edge_count = await session.scalar(select(func.count(CanvasEdge.id)).where(
        CanvasEdge.model_object_id == item.id,
        CanvasEdge.deleted_at.is_(None),
    )) or 0
    schedule_count = await session.scalar(
        select(func.count(TimelineTask.id))
        .join(Task, Task.id == TimelineTask.task_id)
        .where(Task.model_object_id == item.id, Task.deleted_at.is_(None))
    ) or 0
    return node_count + edge_count + schedule_count


async def model_object_placement_views(
    session: AsyncSession,
    item: ModelObject,
    user: User,
) -> list[dict[str, object | None]]:
    rows = (await session.execute(
        select(CanvasNode, Board)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == item.project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            or_(
                CanvasNode.model_object_id == item.id,
                CanvasNode.source_model_object_id == item.id,
            ),
        )
        .order_by(Board.name, CanvasNode.sort_order, CanvasNode.id)
    )).all()
    visible_rows = [
        (node, board) for node, board in rows
        if await effective_permission(session, item.project_id, user.id, "board", board.id) != "none"
        and (not node.model_object_id or await effective_permission(session, item.project_id, user.id, "model_object", node.model_object_id) != "none")
    ]
    board_ids = {board.id for _, board in visible_rows}
    context_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.board_id.in_(board_ids),
        CanvasNode.deleted_at.is_(None),
    ))) if board_ids else []
    permitted_context_nodes = []
    for node in context_nodes:
        if node.model_object_id and await effective_permission(session, item.project_id, user.id, "model_object", node.model_object_id) == "none":
            continue
        if node.source_model_object_id and await effective_permission(session, item.project_id, user.id, "model_object", node.source_model_object_id) == "none":
            continue
        permitted_context_nodes.append(node)
    context_nodes = permitted_context_nodes
    visible_ids = {node.id for node in context_nodes}
    changed = True
    while changed:
        retained = [node for node in context_nodes if not node.parent_node_id or node.parent_node_id in visible_ids]
        next_ids = {node.id for node in retained}
        changed = next_ids != visible_ids
        context_nodes, visible_ids = retained, next_ids
    visible_rows = [(node, board) for node, board in visible_rows if node.id in visible_ids]
    nodes_by_id = {node.id: node for node in context_nodes}

    def context(node: CanvasNode) -> tuple[CanvasNode | None, CanvasNode | None, CanvasNode | None]:
        process = pool = lane = None
        current: CanvasNode | None = node
        seen: set[UUID] = set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            if current.node_type == "bpmnContainer" and process is None:
                process = current
            elif current.node_type == "bpmnPool" and pool is None:
                pool = current
            elif current.node_type == "bpmnLane" and lane is None:
                lane = current
            current = nodes_by_id.get(current.parent_node_id) if current.parent_node_id else None
        return process, pool, lane

    result: list[dict[str, object | None]] = []
    for node, board in visible_rows:
        process, pool, lane = context(node)
        result.append({
            "board_id": str(board.id),
            "board_name": board.name,
            "canvas_node_id": str(node.id),
            "node_type": node.node_type,
            "label": str((node.label or {}).get("text") or ""),
            "link_type": "primary" if node.model_object_id == item.id else "bpmn_source",
            "process_id": str(process.id) if process else None,
            "process_name": str((process.label or {}).get("text") or "") if process else None,
            "pool_id": str(pool.id) if pool else None,
            "pool_name": str((pool.label or {}).get("text") or "") if pool else None,
            "lane_id": str(lane.id) if lane else None,
            "lane_name": str((lane.label or {}).get("text") or "") if lane else None,
        })
    return result


async def project_user_usage_count(session: AsyncSession, project_id: UUID, user_id: UUID) -> int:
    assignment_count = await session.scalar(
        select(func.count(TaskAssignment.id))
        .join(Task, Task.id == TaskAssignment.task_id)
        .where(Task.project_id == project_id, Task.deleted_at.is_(None), TaskAssignment.user_id == user_id)
    ) or 0
    nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(Board.project_id == project_id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None))
    ))
    reference_count = sum(
        1 for node in nodes
        if isinstance(node.payload, dict) and str(node.payload.get("projectUserId") or "") == str(user_id)
    )
    return assignment_count + reference_count


async def touch_boards(session: AsyncSession, board_ids: set[UUID]) -> None:
    if not board_ids:
        return
    boards = list(await session.scalars(
        select(Board)
        .where(Board.id.in_(sorted(board_ids, key=str)))
        .order_by(Board.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ))
    if {board.id for board in boards} != board_ids:
        raise HTTPException(status_code=409, detail={"code": "board_state_changed"})
    for board in boards:
        board.revision += 1


async def lock_project_content_boundary(
    session: AsyncSession,
    project_id: UUID,
) -> Project:
    """Serialize every version-visible project-content mutation first."""

    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


async def normative_owned_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    model_object_id: UUID,
) -> bool:
    direct_definition = await session.scalar(select(BpmnDefinition).where(
        BpmnDefinition.project_id == project_id,
        BpmnDefinition.process_model_object_id == model_object_id,
    ))
    if (
        direct_definition is not None
        and isinstance(direct_definition.semantic_document, dict)
        and isinstance(
            direct_definition.semantic_document.get("normative_document"),
            dict,
        )
    ):
        return True
    # Without a direct normative definition, ownership requires a live primary
    # placement. Discarded fixture identities need not load every live graph.
    live_node = await session.scalar(
        select(CanvasNode.id)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.model_object_id == model_object_id,
        )
        .limit(1)
    )
    live_edge = await session.scalar(
        select(CanvasEdge.id)
        .join(Board, Board.id == CanvasEdge.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.model_object_id == model_object_id,
        )
        .limit(1)
    )
    if live_node is None and live_edge is None:
        return False
    roots = (
        await session.execute(
            select(CanvasNode, BpmnDefinition)
            .join(
                BpmnDefinition,
                BpmnDefinition.process_model_object_id == CanvasNode.model_object_id,
            )
            .join(Board, Board.id == CanvasNode.board_id)
            .where(
                BpmnDefinition.project_id == project_id,
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
                CanvasNode.deleted_at.is_(None),
                CanvasNode.node_type == "bpmnContainer",
            )
        )
    ).all()
    normative_root_ids = {
        root.id
        for root, definition in roots
        if isinstance(definition.semantic_document, dict)
        and isinstance(definition.semantic_document.get("normative_document"), dict)
    }
    if not normative_root_ids:
        return False
    all_nodes = list(
        await session.scalars(
            select(CanvasNode)
            .join(Board, Board.id == CanvasNode.board_id)
            .where(
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
                CanvasNode.deleted_at.is_(None),
            )
        )
    )
    nodes_by_id = {node.id: node for node in all_nodes}

    def governed(node: CanvasNode | None) -> bool:
        if node is None:
            return False
        if node.id in normative_root_ids:
            return True
        payload = node.payload if isinstance(node.payload, dict) else {}
        try:
            explicit_root = UUID(str(payload.get("bpmn_process_container_id")))
        except (TypeError, ValueError):
            explicit_root = None
        if explicit_root in normative_root_ids:
            return True
        parent_id = node.parent_node_id
        seen: set[UUID] = set()
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            if parent_id in normative_root_ids:
                return True
            parent = nodes_by_id.get(parent_id)
            if parent is None:
                break
            parent_id = parent.parent_node_id
        return False

    if any(
        governed(node)
        for node in all_nodes
        if node.model_object_id == model_object_id
    ):
        return True
    governed_node_ids = {node.id for node in all_nodes if governed(node)}
    return bool(
        await session.scalar(
            select(CanvasEdge.id)
            .join(Board, Board.id == CanvasEdge.board_id)
            .where(
                Board.project_id == project_id,
                Board.deleted_at.is_(None),
                CanvasEdge.deleted_at.is_(None),
                CanvasEdge.model_object_id == model_object_id,
                or_(
                    CanvasEdge.source_node_id.in_(governed_node_ids),
                    CanvasEdge.target_node_id.in_(governed_node_ids),
                ),
            )
            .limit(1)
        )
    )


async def source_owned_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    model_object_id: UUID,
) -> bool:
    return await session.scalar(select(DefinitionIdentity.id).where(
        DefinitionIdentity.project_id == project_id,
        DefinitionIdentity.model_object_id == model_object_id,
    )) is not None


@router.get("", response_model=list[ProjectView])
async def list_projects(
    session: AsyncSession = Depends(get_session), user: User = Depends(get_current_user)
) -> list[dict]:
    membership_ids = select(ProjectMembership.project_id).where(ProjectMembership.user_id == user.id)
    administered_organization_ids = select(OrganizationMembership.organization_id).where(
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.role.in_(("owner", "administrator")),
    )
    projects = list(await session.scalars(
        select(Project).where(
            Project.deleted_at.is_(None),
            or_(
                Project.owner_id == user.id,
                Project.id.in_(membership_ids),
                Project.organization_id.in_(administered_organization_ids),
            ),
        ).order_by(Project.updated_at.desc())
    ))
    if not projects:
        return []

    project_ids = [project.id for project in projects]
    member_counts = dict((await session.execute(
        select(ProjectMembership.project_id, func.count(ProjectMembership.id))
        .join(User, User.id == ProjectMembership.user_id)
        .where(
            ProjectMembership.project_id.in_(project_ids),
            User.is_active.is_(True),
        )
        .group_by(ProjectMembership.project_id)
    )).all())
    organization_roles = dict((await session.execute(
        select(OrganizationMembership.organization_id, OrganizationMembership.role).where(
            OrganizationMembership.organization_id.in_({project.organization_id for project in projects}),
            OrganizationMembership.user_id == user.id,
        )
    )).all())

    result: list[dict] = []
    for project in projects:
        explicit_role = await project_role(session, project.id, user.id)
        organization_role = organization_roles.get(project.organization_id)
        result.append({
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "owner_id": project.owner_id,
            "organization_id": project.organization_id,
            "project_role": explicit_role,
            "member_count": int(member_counts.get(project.id, 0)) + 1,
            "can_open": explicit_role is not None,
            "can_manage_access": (
                explicit_role in {"owner", "administrator"}
                or organization_role in {"owner", "administrator"}
            ),
            "model_object_count": project.model_object_count,
            "model_object_counted_at": project.model_object_counted_at,
        })
    return result


@router.get("/portfolio")
async def get_portfolio(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    return await build_portfolio_summary(session, user)


@router.get("/my-approvals")
async def get_my_approvals(
    project_id: UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Return only pending decisions the current user can actually make."""
    if project_id is not None:
        await require_project_role(session, project_id, user)
        projects = [await session.get(Project, project_id)]
        projects = [project for project in projects if project is not None and project.deleted_at is None]
    else:
        membership_ids = select(ProjectMembership.project_id).where(ProjectMembership.user_id == user.id)
        projects = list(await session.scalars(select(Project).where(
            Project.deleted_at.is_(None),
            or_(Project.owner_id == user.id, Project.id.in_(membership_ids)),
        )))

    project_by_id = {project.id: project for project in projects}
    project_ids = list(project_by_id)
    actionable_roles = {
        candidate_id: await project_role(session, candidate_id, user.id)
        for candidate_id in project_ids
    }

    items: list[dict] = []
    if project_ids:
        version_creator = aliased(User)
        review_rows = (await session.execute(
            select(ProjectVersionReview, ProjectVersion, User, version_creator, ProjectVersionArtifact.compressed_byte_count)
            .join(ProjectVersion, ProjectVersion.id == ProjectVersionReview.version_id)
            .join(User, User.id == ProjectVersionReview.requested_by_id)
            .join(version_creator, version_creator.id == ProjectVersion.created_by_id)
            .join(ProjectVersionArtifact, ProjectVersionArtifact.version_id == ProjectVersion.id)
            .where(
                ProjectVersionReview.project_id.in_(project_ids),
                ProjectVersionReview.reviewer_id == user.id,
                ProjectVersionReview.status == "pending",
            )
        )).all()
        latest_sequences = dict((await session.execute(
            select(ProjectVersion.project_id, func.max(ProjectVersion.sequence))
            .where(ProjectVersion.project_id.in_(project_ids))
            .group_by(ProjectVersion.project_id)
        )).all())
        for review, version, requester, creator, compressed_bytes in review_rows:
            project = project_by_id[review.project_id]
            version_state = await reconstruct_version_state(session, version)
            _visible_state, protected = await filter_version_state_for_user(
                session, review.project_id, user.id, version_state
            )
            if protected["boards"] or protected["items"]:
                continue
            items.append({
                "kind": "version_review",
                "id": str(review.id),
                "project": {
                    "id": str(project.id),
                    "name": project.name,
                    "organization_id": str(project.organization_id),
                },
                "requested_by": {
                    "id": str(requester.id),
                    "display_name": requester.display_name,
                    "email": requester.email,
                },
                "created_at": review.created_at.isoformat(),
                "updated_at": review.updated_at.isoformat(),
                "review": {
                    "id": str(review.id),
                    "project_id": str(review.project_id),
                    "version_id": str(review.version_id),
                    "goal_id": str(review.goal_id) if review.goal_id else None,
                    "is_lead": review.is_lead,
                    "status": review.status,
                    "comment": review.comment,
                },
                "version": {
                    "id": str(version.id),
                    "project_id": str(version.project_id),
                    "sequence": version.sequence,
                    "label": version.label,
                    "artifact_kind": version.artifact_kind,
                    "created_at": version.created_at.isoformat(),
                    "created_by": {
                        "id": str(creator.id),
                        "display_name": creator.display_name,
                        "email": creator.email,
                    },
                    "is_latest": latest_sequences.get(version.project_id) == version.sequence,
                    "storage_bytes": compressed_bytes,
                    "release_status": version.release_status,
                    "release_notes": version.release_notes,
                    "released_at": version.released_at.isoformat() if version.released_at else None,
                    "released_by_id": str(version.released_by_id) if version.released_by_id else None,
                    "goal_id": str(version.goal_id) if version.goal_id else None,
                    "provenance": dict(version.ai_provenance or {}),
                },
            })

        signoff_requester = aliased(User)
        signoff_rows = (await session.execute(
            select(VersionSubjectSignoff, ProjectVersionSubject, ProjectVersion, VersionSignoffPolicy, signoff_requester)
            .join(ProjectVersionSubject, ProjectVersionSubject.id == VersionSubjectSignoff.version_subject_id)
            .join(ProjectVersion, ProjectVersion.id == ProjectVersionSubject.version_id)
            .join(VersionSignoffPolicy, and_(
                VersionSignoffPolicy.project_id == ProjectVersionSubject.project_id,
                VersionSignoffPolicy.subject_type == ProjectVersionSubject.subject_type,
                VersionSignoffPolicy.subject_id == ProjectVersionSubject.subject_id,
                VersionSignoffPolicy.signer_id == VersionSubjectSignoff.signer_id,
            ))
            .outerjoin(signoff_requester, signoff_requester.id == VersionSignoffPolicy.assigned_by_id)
            .where(
                ProjectVersionSubject.project_id.in_(project_ids),
                VersionSubjectSignoff.signer_id == user.id,
                VersionSubjectSignoff.status == "pending",
                VersionSignoffPolicy.active.is_(True),
            )
        )).all()
        for signoff, subject, version, policy, requester in signoff_rows:
            project = project_by_id[subject.project_id]
            from ..version_governance import _visible_subject
            if not await _visible_subject(session, subject.project_id, user, subject, actionable_roles.get(subject.project_id)):
                continue
            items.append({
                "kind": "item_signoff", "id": str(signoff.id),
                "project": {"id": str(project.id), "name": project.name, "organization_id": str(project.organization_id)},
                "requested_by": {"id": str(requester.id) if requester else str(project.owner_id), "display_name": requester.display_name if requester else "Project owner", "email": requester.email if requester else ""},
                "created_at": signoff.created_at.isoformat(), "updated_at": signoff.updated_at.isoformat(),
                "signoff": {"id": str(signoff.id), "version_subject_id": str(subject.id), "status": signoff.status, "comment": signoff.comment},
                "subject": {"type": subject.subject_type, "id": str(subject.subject_id), "name": subject.subject_name, "sequence": subject.subject_sequence},
                "version": {"id": str(version.id), "sequence": version.sequence, "label": version.label},
            })

        administrator_ids = [
            candidate_id for candidate_id, role in actionable_roles.items()
            if role in {"owner", "administrator"}
        ]
        if administrator_ids:
            proposal_rows = (await session.execute(
                select(ProjectChangeProposal, User)
                .join(User, User.id == ProjectChangeProposal.created_by_id)
                .where(
                    ProjectChangeProposal.project_id.in_(administrator_ids),
                    ProjectChangeProposal.status == "pending",
                )
            )).all()
            for proposal, requester in proposal_rows:
                project = project_by_id[proposal.project_id]
                items.append({
                    "kind": "change_proposal",
                    "id": str(proposal.id),
                    "project": {
                        "id": str(project.id),
                        "name": project.name,
                        "organization_id": str(project.organization_id),
                    },
                    "requested_by": {
                        "id": str(requester.id),
                        "display_name": requester.display_name,
                        "email": requester.email,
                    },
                    "created_at": proposal.created_at.isoformat(),
                    "updated_at": proposal.updated_at.isoformat(),
                    "proposal": proposal_view(proposal, requester),
                })

    items.sort(key=lambda item: item["created_at"], reverse=True)
    version_reviews = sum(item["kind"] == "version_review" for item in items)
    item_signoffs = sum(item["kind"] == "item_signoff" for item in items)
    change_proposals = sum(item["kind"] == "change_proposal" for item in items)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "total": len(items),
            "version_reviews": version_reviews,
            "change_proposals": change_proposals,
            **({"item_signoffs": item_signoffs} if item_signoffs else {}),
        },
        "items": items,
    }


@router.post("", response_model=ProjectView, status_code=201)
async def create_project(
    payload: ProjectCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Project:
    organization, _membership = await require_organization_creator(session, user, payload.organization_id)
    await enforce_project_capacity(session, organization)
    project = Project(
        name=payload.name,
        description=payload.description,
        owner_id=user.id,
        organization_id=organization.id,
    )
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return project


@router.get("/{project_id}", response_model=ProjectView)
async def get_project(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Project:
    await require_project_role(session, project_id, user)
    project = await session.get(Project, project_id)
    if not project or project.deleted_at:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> Response:
    project = await session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None))
        .with_for_update()
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the project owner can delete this project")

    project.deleted_at = datetime.now(timezone.utc)
    record_project_event(
        session,
        project_id=project.id,
        actor_id=user.id,
        event_type="project.deleted",
        entity_id=project.id,
        data={"name": project.name},
    )
    await session.commit()
    return Response(status_code=204)


@router.get("/{project_id}/preferences")
async def get_project_preferences(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    preference = await session.scalar(select(UserProjectPreference).where(
        UserProjectPreference.project_id == project_id,
        UserProjectPreference.user_id == user.id,
    ))
    project = await session.get(Project, project_id)
    state = ProjectPaneState.model_validate(preference.pane_state if preference else {})
    return {
        "pane_state": state.model_dump(mode="json"),
        "export_settings": dict(preference.export_settings or {}) if preference else {},
        "colour_presets": list(project.colour_presets or []) if project else [],
        "node_colour_defaults": normalize_node_colour_defaults(project.node_colour_defaults if project else {}),
        "project_collaboration": {
            "live_cursors_enabled": bool(
                (project.collaboration_settings or {}).get("live_cursors_enabled", False)
            ) if project else False,
        },
        "user_collaboration": {
            "share_cursor": bool(
                (preference.collaboration_settings or {}).get("share_cursor", False)
            ) if preference else False,
        },
        "bpmn_spacing_suggestions": bool((preference.collaboration_settings or {}).get("bpmn_spacing_suggestions", True)) if preference else True,
        "user_access_warnings": {
            "mixed_visibility_dismissed": bool(
                (preference.collaboration_settings or {}).get("mixed_visibility_dismissed", False)
            ) if preference else False,
        },
    }


@router.put("/{project_id}/preferences")
async def update_project_preferences(
    project_id: UUID,
    payload: ProjectPreferenceUpdate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user)
    if payload.project_collaboration is not None:
        await require_project_role(session, project_id, user, "administrator")
    if payload.colour_presets is not None or payload.node_colour_defaults is not None:
        await require_project_role(session, project_id, user, "editor")
    preference = await session.scalar(select(UserProjectPreference).where(
        UserProjectPreference.project_id == project_id,
        UserProjectPreference.user_id == user.id,
    ))
    if not preference:
        preference = UserProjectPreference(project_id=project_id, user_id=user.id)
        session.add(preference)
    if payload.pane_state is not None:
        preference.pane_state = payload.pane_state.model_dump(mode="json")
    if payload.export_settings is not None:
        preference.export_settings = payload.export_settings
    if payload.user_collaboration is not None:
        preference.collaboration_settings = {
            **dict(preference.collaboration_settings or {}),
            "share_cursor": bool(payload.user_collaboration.get("share_cursor", False)),
        }
    if payload.bpmn_spacing_suggestions is not None:
        preference.collaboration_settings = {
            **dict(preference.collaboration_settings or {}),
            "bpmn_spacing_suggestions": payload.bpmn_spacing_suggestions,
        }
    if payload.user_access_warnings is not None:
        preference.collaboration_settings = {
            **dict(preference.collaboration_settings or {}),
            "mixed_visibility_dismissed": bool(payload.user_access_warnings.get("mixed_visibility_dismissed", False)),
        }
    project = await session.get(Project, project_id)
    if payload.colour_presets is not None and project:
        normalized: list[dict[str, str]] = []
        seen: set[str] = set()
        for raw in payload.colour_presets:
            colour = str(raw.get("colour") or raw.get("color") or "").strip().lower()
            if not re.fullmatch(r"#[0-9a-f]{6}", colour) or colour in seen:
                continue
            seen.add(colour)
            normalized.append({"id": str(raw.get("id") or uuid4()), "name": str(raw.get("name") or colour)[:80], "colour": colour})
        project.colour_presets = normalized[:64]
    colour_defaults_sequence: int | None = None
    if payload.node_colour_defaults is not None and project:
        next_defaults = normalize_node_colour_defaults(payload.node_colour_defaults)
        if next_defaults != normalize_node_colour_defaults(project.node_colour_defaults or {}):
            project.node_colour_defaults = next_defaults
            colour_defaults_sequence = await next_project_sequence(session, project_id)
    collaboration_sequence: int | None = None
    if payload.project_collaboration is not None and project:
        next_settings = {
            "live_cursors_enabled": bool(
                payload.project_collaboration.get("live_cursors_enabled", False)
            ),
        }
        if next_settings != dict(project.collaboration_settings or {}):
            project.collaboration_settings = next_settings
            collaboration_sequence = await next_project_sequence(session, project_id)
    await session.commit()
    if collaboration_sequence is not None:
        await connections.broadcast(project_id, {
            "type": "project.collaboration.settings.changed",
            "projectId": str(project_id),
            "projectSequence": collaboration_sequence,
            "actorId": str(user.id),
            "projectCollaboration": dict(project.collaboration_settings or {}),
        })
    if colour_defaults_sequence is not None:
        await connections.broadcast(project_id, {
            "type": "project.node_colour_defaults.changed",
            "projectId": str(project_id),
            "projectSequence": colour_defaults_sequence,
            "actorId": str(user.id),
            "nodeColourDefaults": normalize_node_colour_defaults(project.node_colour_defaults),
        })
    return {
        "pane_state": ProjectPaneState.model_validate(preference.pane_state or {}).model_dump(mode="json"),
        "export_settings": dict(preference.export_settings or {}),
        "colour_presets": list(project.colour_presets or []) if project else [],
        "node_colour_defaults": normalize_node_colour_defaults(project.node_colour_defaults if project else {}),
        "project_collaboration": {
            "live_cursors_enabled": bool(
                (project.collaboration_settings or {}).get("live_cursors_enabled", False)
            ) if project else False,
        },
        "user_collaboration": {
            "share_cursor": bool(
                (preference.collaboration_settings or {}).get("share_cursor", False)
            ),
        },
        "bpmn_spacing_suggestions": bool((preference.collaboration_settings or {}).get("bpmn_spacing_suggestions", True)) if preference else True,
        "user_access_warnings": {
            "mixed_visibility_dismissed": bool(
                (preference.collaboration_settings or {}).get("mixed_visibility_dismissed", False)
            ),
        },
    }


@router.get("/{project_id}/boards")
async def list_project_boards(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    boards = list(await session.scalars(
        select(Board).where(Board.project_id == project_id, Board.deleted_at.is_(None)).order_by(Board.updated_at.desc())
    ))
    result = []
    for item in boards:
        permission = await effective_permission(session, project_id, user.id, "board", item.id)
        if permission == "none":
            continue
        folder_id = item.folder_id
        shared = False
        if folder_id and await effective_permission(session, project_id, user.id, "board_folder", folder_id) == "none":
            folder_id = None
            shared = True
        result.append({
            "id": item.id, "project_id": item.project_id, "folder_id": folder_id,
            "name": item.name, "revision": item.revision,
            "effective_permission": permission, "shared_via_override": shared,
        })
    return result


@router.get("/{project_id}/board-folders")
async def list_board_folders(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    folders = list(await session.scalars(
        select(BoardFolder).where(BoardFolder.project_id == project_id).order_by(
            BoardFolder.sort_order, BoardFolder.name, BoardFolder.created_at
        )
    ))
    visible: dict[UUID, dict] = {}
    for folder in folders:
        permission = await effective_permission(session, project_id, user.id, "board_folder", folder.id)
        if permission == "none":
            continue
        parent_id = folder.parent_folder_id
        shared = False
        if parent_id and await effective_permission(session, project_id, user.id, "board_folder", parent_id) == "none":
            parent_id = None
            shared = True
        view = model_dict(folder, "id", "project_id", "name", "sort_order", "created_at", "updated_at")
        view.update({"parent_folder_id": parent_id, "effective_permission": permission, "shared_via_override": shared})
        visible[folder.id] = view
    return list(visible.values())


@router.post("/{project_id}/board-folders", status_code=201)
async def create_board_folder(
    project_id: UUID,
    payload: BoardFolderCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail={"code": "folder_name_required"})
    duplicate = await session.scalar(select(BoardFolder).where(
        BoardFolder.project_id == project_id,
        BoardFolder.name == name,
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail={"code": "folder_name_exists"})
    parent_folder = None
    if payload.parent_folder_id is not None:
        parent_folder = await session.get(BoardFolder, payload.parent_folder_id)
        if not parent_folder or parent_folder.project_id != project_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_parent_folder"})
    highest_sort_order = max(list(await session.scalars(
        select(BoardFolder.sort_order).where(BoardFolder.project_id == project_id)
    )) or [-1])
    folder = BoardFolder(
        project_id=project_id,
        parent_folder_id=parent_folder.id if parent_folder else None,
        name=name,
        sort_order=highest_sort_order + 1,
    )
    session.add(folder)
    await session.flush()
    await broadcast_catalogue_change(session, project_id, user, "board_folder", folder.id)
    await session.refresh(folder)
    return board_folder_view(folder)


@router.patch("/{project_id}/board-folders/{folder_id}")
async def patch_board_folder(
    project_id: UUID,
    folder_id: UUID,
    payload: BoardFolderPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    folder = await session.scalar(
        select(BoardFolder)
        .where(BoardFolder.id == folder_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not folder or folder.project_id != project_id:
        raise HTTPException(status_code=404, detail="Folder not found")
    fields = payload.model_fields_set
    if "name" in fields:
        name = (payload.name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail={"code": "folder_name_required"})
        duplicate = await session.scalar(select(BoardFolder).where(
            BoardFolder.project_id == project_id,
            BoardFolder.name == name,
            BoardFolder.id != folder_id,
        ))
        if duplicate:
            raise HTTPException(status_code=409, detail={"code": "folder_name_exists"})
        folder.name = name
    if "parent_folder_id" in fields:
        project_folders = list(await session.scalars(select(BoardFolder).where(
            BoardFolder.project_id == project_id,
        )))
        if payload.parent_folder_id is not None:
            parent = next((candidate for candidate in project_folders if candidate.id == payload.parent_folder_id), None)
            if parent is None:
                raise HTTPException(status_code=422, detail={"code": "invalid_parent_folder"})
            if parent.id == folder.id or parent.id in board_folder_descendant_ids(project_folders, folder.id):
                raise HTTPException(status_code=422, detail={"code": "folder_cycle"})
        folder.parent_folder_id = payload.parent_folder_id
    await session.flush()
    await broadcast_catalogue_change(session, project_id, user, "board_folder", folder.id)
    await session.refresh(folder)
    return board_folder_view(folder)


@router.delete("/{project_id}/board-folders/{folder_id}", status_code=204)
async def delete_board_folder(
    project_id: UUID,
    folder_id: UUID,
    recursive: bool = False,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    role = await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    folder = await session.scalar(select(BoardFolder).where(
        BoardFolder.id == folder_id, BoardFolder.project_id == project_id,
    ).with_for_update().execution_options(populate_existing=True))
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    all_folders = list(await session.scalars(select(BoardFolder).where(BoardFolder.project_id == project_id)))
    subtree_ids = {folder.id, *board_folder_descendant_ids(all_folders, folder.id)}
    affected_folder_ids = subtree_ids
    affected_boards = list(await session.scalars(select(Board).where(
        Board.project_id == project_id,
        Board.folder_id.in_(subtree_ids),
        Board.deleted_at.is_(None),
    ).with_for_update()))
    if ROLE_LEVEL[role] < ROLE_LEVEL["administrator"]:
        for affected_id in affected_folder_ids:
            if await effective_permission(session, project_id, user.id, "board_folder", affected_id) != "edit":
                raise HTTPException(status_code=403, detail={"code": "folder_delete_access_denied"})
        for board in affected_boards:
            if await effective_permission(session, project_id, user.id, "board", board.id) != "edit":
                raise HTTPException(status_code=403, detail={"code": "folder_delete_access_denied"})
        active_cutoff = datetime.now(timezone.utc) - timedelta(seconds=90)
        occupants = list(await session.scalars(select(ProjectPresenceLease).where(
            ProjectPresenceLease.project_id == project_id,
            ProjectPresenceLease.board_id.in_([board.id for board in affected_boards]),
            ProjectPresenceLease.user_id != user.id,
            ProjectPresenceLease.last_seen_at >= active_cutoff,
        ))) if affected_boards else []
        for occupant in occupants:
            if occupant.board_id and await effective_permission(session, project_id, occupant.user_id, "board", occupant.board_id) == "edit":
                raise HTTPException(status_code=409, detail={"code": "folder_board_in_use"})
    if recursive:
        from .boards import normative_process_delete_plans, retire_normative_processes

        deleted_at = datetime.now(timezone.utc)
        for board in affected_boards:
            await retire_normative_processes(
                session,
                board,
                await normative_process_delete_plans(session, board, None),
                deleted_at=deleted_at,
            )
            board.revision += 1
            board.deleted_at = deleted_at
        await session.execute(delete(BoardFolder).where(BoardFolder.project_id == project_id, BoardFolder.id.in_(subtree_ids)))
    else:
        source_policy = await session.scalar(select(ContentAccessPolicy).where(
            ContentAccessPolicy.project_id == project_id,
            ContentAccessPolicy.resource_type == "board_folder",
            ContentAccessPolicy.resource_id == folder.id,
        ))
        if source_policy is not None:
            source_grants = list(await session.scalars(select(ContentAccessGrant).where(
                ContentAccessGrant.policy_id == source_policy.id,
            )))
            promoted = [
                *(("board_folder", child.id) for child in all_folders if child.parent_folder_id == folder.id),
                *(("board", board.id) for board in affected_boards if board.folder_id == folder.id),
            ]
            for resource_type, resource_id in promoted:
                own_policy = await session.scalar(select(ContentAccessPolicy.id).where(
                    ContentAccessPolicy.project_id == project_id,
                    ContentAccessPolicy.resource_type == resource_type,
                    ContentAccessPolicy.resource_id == resource_id,
                ))
                if own_policy is not None:
                    continue
                copied_policy = ContentAccessPolicy(
                    project_id=project_id, resource_type=resource_type, resource_id=resource_id,
                    created_by_id=user.id, updated_by_id=user.id,
                )
                session.add(copied_policy)
                await session.flush()
                session.add_all(ContentAccessGrant(
                    policy_id=copied_policy.id, user_id=grant.user_id, permission=grant.permission,
                ) for grant in source_grants)
        await session.execute(update(Board).where(Board.project_id == project_id, Board.folder_id == folder.id).values(folder_id=folder.parent_folder_id))
        await session.execute(update(BoardFolder).where(BoardFolder.project_id == project_id, BoardFolder.parent_folder_id == folder.id).values(parent_folder_id=folder.parent_folder_id))
        await session.delete(folder)
    deleted_resources = [("board_folder", item) for item in (subtree_ids if recursive else {folder.id})]
    deleted_resources.extend(("board", board.id) for board in affected_boards if recursive)
    for resource_type, resource_id in deleted_resources:
        policy_ids = select(ContentAccessPolicy.id).where(ContentAccessPolicy.project_id == project_id, ContentAccessPolicy.resource_type == resource_type, ContentAccessPolicy.resource_id == resource_id)
        await session.execute(delete(ContentAccessGrant).where(ContentAccessGrant.policy_id.in_(policy_ids)))
        await session.execute(delete(ContentAccessPolicy).where(ContentAccessPolicy.project_id == project_id, ContentAccessPolicy.resource_type == resource_type, ContentAccessPolicy.resource_id == resource_id))
    await broadcast_catalogue_change(session, project_id, user, "board_folder", folder_id)
    if recursive:
        for board in affected_boards:
            await connections.broadcast(project_id, {"type": "entity.deleted", "projectId": str(project_id), "actorId": str(user.id), "entityType": "board", "entityId": str(board.id)})


@router.get("/{project_id}/model-object-summaries")
async def list_model_object_summaries(
    project_id: UUID,
    folder_id: UUID | None = None,
    query: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=100, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Return one lightweight, keyset-paginated Explorer page."""
    role = await require_project_role(session, project_id, user)
    statement = select(ModelObject).options(load_only(
        ModelObject.id, ModelObject.project_id, ModelObject.folder_id,
        ModelObject.object_type, ModelObject.name,
    )).where(
        ModelObject.project_id == project_id,
        ModelObject.deleted_at.is_(None),
        ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
        ModelObject.object_type != "dbmlTableContract",
    )
    if folder_id is not None:
        statement = statement.where(ModelObject.folder_id == folder_id)
    normalized_query = " ".join((query or "").split())
    if normalized_query:
        statement = statement.where(ModelObject.name.ilike(f"%{normalized_query}%"))
    if cursor:
        cursor_name, cursor_id = decode_model_object_summary_cursor(cursor)
        statement = statement.where(or_(
            func.lower(ModelObject.name) > cursor_name,
            and_(func.lower(ModelObject.name) == cursor_name, ModelObject.id > cursor_id),
        ))
    rows = list(await session.scalars(statement.order_by(func.lower(ModelObject.name), ModelObject.id).limit(limit + 1)))
    page = rows[:limit]
    permissions = await effective_model_object_permissions(
        session, project_id, user.id, {item.id for item in page}, role=role,
    ) if page else {}
    items = [{
        "id": str(item.id),
        "name": item.name,
        "object_type": item.object_type,
        "folder_id": str(item.folder_id) if item.folder_id else None,
        "effective_permission": permissions.get(item.id, "none"),
    } for item in page if permissions.get(item.id, "none") != "none"]
    return {
        "items": items,
        "next_cursor": encode_model_object_summary_cursor(page[-1].name, page[-1].id) if len(rows) > limit and page else None,
    }


@router.get("/{project_id}/model-objects")
async def list_model_objects(
    project_id: UUID,
    query: str | None = Query(default=None, max_length=200),
    limit: int | None = Query(default=None, ge=1, le=500),
    board_id: UUID | None = None,
    object_type: str | None = Query(default=None, max_length=80),
    definition_projection: bool = Query(default=False),
    foldered_only: bool = Query(default=False),
    folder_id: UUID | None = None,
    linked_roles: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """Return the canonical project item catalogue used by Explorer → Items."""
    role = await require_project_role(session, project_id, user)
    if board_id is not None:
        await require_content_permission(session, project_id, user, "board", board_id, "view")
    catalogue_query = (
        select(ModelObject)
        .where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            ModelObject.object_type != "dbmlTableContract",
        )
    )
    normalized_query = " ".join((query or "").split())
    normalized_object_type = " ".join((object_type or "").split())
    if board_id is not None:
        catalogue_query = catalogue_query.where(ModelObject.id.in_(
            select(CanvasNode.model_object_id).where(
                CanvasNode.board_id == board_id,
                CanvasNode.deleted_at.is_(None),
                CanvasNode.model_object_id.is_not(None),
            )
        ))
    if normalized_object_type:
        catalogue_query = catalogue_query.where(ModelObject.object_type == normalized_object_type)
    if definition_projection:
        catalogue_query = catalogue_query.where(
            ModelObject.id.in_(
                select(DefinitionIdentity.model_object_id).where(
                    DefinitionIdentity.project_id == project_id
                )
            )
        )
    if foldered_only:
        catalogue_query = catalogue_query.where(ModelObject.folder_id.is_not(None))
    if folder_id is not None:
        catalogue_query = catalogue_query.where(ModelObject.folder_id == folder_id)
    if linked_roles:
        catalogue_query = catalogue_query.where(ModelObject.object_type == "linkedRecord")
    if normalized_query:
        catalogue_query = catalogue_query.where(ModelObject.name.ilike(f"%{normalized_query}%"))
        normalized_query_lower = normalized_query.casefold()
        catalogue_query = catalogue_query.order_by(
            case(
                (func.lower(ModelObject.name) == normalized_query_lower, 0),
                (func.lower(ModelObject.name).like(f"{normalized_query_lower}%"), 1),
                else_=2,
            ),
            func.lower(ModelObject.name),
            ModelObject.object_type,
            ModelObject.created_at,
        )
    else:
        catalogue_query = catalogue_query.order_by(ModelObject.object_type, ModelObject.name, ModelObject.created_at)
    if limit is not None:
        catalogue_query = catalogue_query.limit(limit)
    items = list(await session.scalars(catalogue_query))
    if linked_roles:
        items = [item for item in items if (
            isinstance((item.metadata_values or {}).get("linked_record"), dict)
            and str((item.metadata_values or {})["linked_record"].get("role_kind") or "")
            in {"business_role", "application_role"}
        )]
    if not items:
        return []
    item_ids = {item.id for item in items}
    timeline_rows = (await session.execute(
        select(Timeline.model_object_id, Timeline.id).where(
            Timeline.project_id == project_id,
            Timeline.deleted_at.is_(None),
            Timeline.model_object_id.in_(item_ids),
        )
    )).all()
    timeline_id_by_object_id = {model_object_id: timeline_id for model_object_id, timeline_id in timeline_rows}

    activity_rows = (await session.execute(
        select(Task.model_object_id, TimelineTask.timeline_id, Timeline.model_object_id)
        .join(TimelineTask, TimelineTask.task_id == Task.id)
        .join(Timeline, Timeline.id == TimelineTask.timeline_id)
        .where(
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
            Task.model_object_id.in_(item_ids),
            Timeline.deleted_at.is_(None),
        )
        .order_by(TimelineTask.timeline_id, TimelineTask.sibling_order, TimelineTask.created_at)
    )).all()
    timeline_ids_by_activity_id: defaultdict[UUID, list[UUID]] = defaultdict(list)
    timeline_model_object_ids_by_activity_id: defaultdict[UUID, list[UUID]] = defaultdict(list)
    for model_object_id, timeline_id, timeline_model_object_id in activity_rows:
        timeline_ids_by_activity_id[model_object_id].append(timeline_id)
        if timeline_model_object_id is not None:
            timeline_model_object_ids_by_activity_id[model_object_id].append(timeline_model_object_id)

    bpmn_nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            CanvasNode.node_type.like("bpmn%"),
            or_(CanvasNode.model_object_id.in_(item_ids), CanvasNode.node_type == "bpmnContainer"),
        )
    ))
    bpmn_nodes_by_id = {node.id: node for node in bpmn_nodes}

    def bpmn_process_node(node: CanvasNode) -> CanvasNode | None:
        if node.node_type == "bpmnContainer":
            return node
        payload = node.payload if isinstance(node.payload, dict) else {}
        try:
            explicit_id = UUID(str(payload.get("bpmn_process_container_id")))
        except (TypeError, ValueError):
            explicit_id = None
        explicit = bpmn_nodes_by_id.get(explicit_id) if explicit_id else None
        if explicit and explicit.node_type == "bpmnContainer":
            return explicit
        parent_id = node.parent_node_id
        seen: set[UUID] = set()
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            parent = bpmn_nodes_by_id.get(parent_id)
            if not parent:
                return None
            if parent.node_type == "bpmnContainer":
                return parent
            parent_id = parent.parent_node_id
        return None

    bpmn_process_object_id_by_object_id = {
        node.model_object_id: process.model_object_id
        for node in bpmn_nodes
        if (process := bpmn_process_node(node)) is not None
    }

    dbml_nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type.in_(["dbmlDatabase", "dbmlTableGroup", "dbmlTable"]),
            or_(CanvasNode.model_object_id.in_(item_ids), CanvasNode.node_type.in_(["dbmlDatabase", "dbmlTableGroup"])),
        )
    ))
    dbml_nodes_by_id = {node.id: node for node in dbml_nodes}

    def dbml_database_node(node: CanvasNode) -> CanvasNode | None:
        if node.node_type == "dbmlDatabase":
            return node
        parent_id = node.parent_node_id
        seen: set[UUID] = set()
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            parent = dbml_nodes_by_id.get(parent_id)
            if not parent:
                return None
            if parent.node_type == "dbmlDatabase":
                return parent
            parent_id = parent.parent_node_id
        return None

    dbml_database_object_id_by_object_id = {
        node.model_object_id: database.model_object_id
        for node in dbml_nodes
        if (database := dbml_database_node(node)) is not None
    }
    dbml_group_object_id_by_object_id = {
        node.model_object_id: parent.model_object_id
        for node in dbml_nodes
        if node.node_type == "dbmlTable"
        and node.parent_node_id
        and (parent := dbml_nodes_by_id.get(node.parent_node_id)) is not None
        and parent.node_type == "dbmlTableGroup"
    }

    permissions = await effective_model_object_permissions(
        session,
        project_id,
        user.id,
        item_ids,
        role=role,
    )
    result = []
    for item in items:
        permission = permissions.get(item.id, "none")
        if permission == "none":
            continue
        view = model_object_view(item)
        view["effective_permission"] = permission
        if item.object_type == "timeline":
            view["timeline_id"] = timeline_id_by_object_id.get(item.id)
        elif item.object_type == "activity":
            view["timeline_ids"] = timeline_ids_by_activity_id[item.id]
            view["timeline_model_object_ids"] = timeline_model_object_ids_by_activity_id[item.id]
        elif item.object_type.startswith("bpmn"):
            view["bpmn_process_model_object_id"] = bpmn_process_object_id_by_object_id.get(item.id)
        elif item.object_type.startswith("dbml"):
            view["dbml_database_model_object_id"] = dbml_database_object_id_by_object_id.get(item.id)
            view["dbml_table_group_model_object_id"] = dbml_group_object_id_by_object_id.get(item.id)
        result.append(view)
    return result


@router.post("/{project_id}/model-objects", status_code=201)
async def create_project_model_object(
    project_id: UUID,
    payload: ModelObjectCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Create a reusable project item before placing any canvas instances."""
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    name = payload.name.strip()
    icon = payload.icon.strip()
    if not name:
        raise HTTPException(status_code=422, detail={"code": "item_name_required"})
    if not icon:
        raise HTTPException(status_code=422, detail={"code": "item_icon_required"})
    item = await create_model_object(
        session,
        project_id=project_id,
        object_type=payload.object_type,
        name=name,
        metadata_values={
            "glyph": icon,
            "node_shape": payload.node_shape,
            "node_fill_color": payload.fill_color.lower(),
            "node_border_color": payload.border_color.lower(),
            "node_text_color": payload.text_color.lower(),
        },
    )
    await broadcast_catalogue_change(session, project_id, user, "model_object", item.id)
    await session.refresh(item)
    return model_object_view(item)


@router.post("/{project_id}/model-objects/{object_id}/duplicate", status_code=201)
async def duplicate_project_model_object(
    project_id: UUID,
    object_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Create an independent reusable item for a full canvas paste."""
    await require_content_permission(session, project_id, user, "model_object", object_id, "edit")
    await lock_project_content_boundary(session, project_id)
    source = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == object_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not source or source.project_id != project_id or source.deleted_at:
        raise HTTPException(status_code=404, detail="Model object not found")
    if await source_owned_model_object(session, project_id=project_id, model_object_id=source.id):
        raise HTTPException(status_code=409, detail={"code": "source_managed_item"})
    if source.object_type != "item":
        raise HTTPException(status_code=422, detail={"code": "item_duplicate_not_supported"})
    duplicate = await create_model_object(
        session,
        project_id=project_id,
        object_type="item",
        name=f"{source.name} (Copy)",
        metadata_values=deepcopy(source.metadata_values or {}),
    )
    duplicate.folder_id = source.folder_id
    await broadcast_catalogue_change(session, project_id, user, "model_object", duplicate.id)
    await session.refresh(duplicate)
    return model_object_view(duplicate)


@router.get("/{project_id}/model-objects/{object_id}/bpmn-graph")
async def get_bpmn_model_object_graph(
    project_id: UUID,
    object_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Return one live canvas representation of a reusable BPMN process."""
    await require_content_permission(session, project_id, user, "model_object", object_id, "view")
    item = await session.get(ModelObject, object_id)
    if (
        not item
        or item.project_id != project_id
        or item.deleted_at
        or item.object_type != "bpmnContainer"
    ):
        raise HTTPException(status_code=404, detail="BPMN process not found")

    process = await session.scalar(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type == "bpmnContainer",
            CanvasNode.model_object_id == object_id,
        )
        .order_by(CanvasNode.updated_at.desc())
    )
    if not process:
        raise HTTPException(status_code=409, detail={
            "code": "bpmn_source_diagram_missing",
            "message": "The reusable BPMN process no longer has a complete source diagram.",
        })

    candidates = list(await session.scalars(
        select(CanvasNode)
        .where(
            CanvasNode.board_id == process.board_id,
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type.like("bpmn%"),
        )
        .order_by(CanvasNode.sort_order)
    ))
    included_ids = {process.id}
    changed = True
    while changed:
        changed = False
        for node in candidates:
            payload = node.payload if isinstance(node.payload, dict) else {}
            belongs_to_process = str(payload.get("bpmn_process_container_id") or "") == str(process.id)
            if node.id not in included_ids and (node.parent_node_id in included_ids or belongs_to_process):
                included_ids.add(node.id)
                changed = True
    nodes = [node for node in candidates if node.id in included_ids]
    edges = list(await session.scalars(
        select(CanvasEdge)
        .where(
            CanvasEdge.board_id == process.board_id,
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.source_node_id.in_(included_ids),
            CanvasEdge.target_node_id.in_(included_ids),
        )
        .order_by(CanvasEdge.sort_order)
    ))
    node_fields = (
        "id", "model_object_id", "source_model_object_id", "board_id", "node_type", "x", "y", "width", "height",
        "style", "label", "layer_index", "lift", "parent_node_id", "locked", "hidden",
        "payload", "sort_order", "revision",
    )
    edge_fields = (
        "id", "model_object_id", "board_id", "source_node_id", "target_node_id", "source",
        "target", "waypoints", "routing", "style", "label", "directed", "rewirable",
        "sort_order", "revision",
    )
    return {
        "process": model_dict(process, *node_fields),
        "nodes": [model_dict(node, *node_fields) for node in nodes],
        "edges": [model_dict(edge, *edge_fields) for edge in edges],
        "source_board_id": str(process.board_id),
    }


@router.get("/{project_id}/model-object-folders")
async def list_model_object_folders(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_role(session, project_id, user)
    folders = list(await session.scalars(
        select(ModelObjectFolder)
        .where(ModelObjectFolder.project_id == project_id)
        .order_by(ModelObjectFolder.sort_order, ModelObjectFolder.name, ModelObjectFolder.created_at)
    ))
    item_counts = dict((await session.execute(
        select(ModelObject.folder_id, func.count())
        .where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.folder_id.is_not(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            ModelObject.object_type != "dbmlTableContract",
        )
        .group_by(ModelObject.folder_id)
    )).all())
    result = []
    for folder in folders:
        permission = await effective_permission(session, project_id, user.id, "model_object_folder", folder.id)
        if permission == "none":
            continue
        view = model_object_folder_view(folder)
        parent_id = folder.parent_folder_id
        shared = False
        if parent_id and await effective_permission(session, project_id, user.id, "model_object_folder", parent_id) == "none":
            parent_id = None
            shared = True
        view.update({
            "parent_folder_id": parent_id,
            "effective_permission": permission,
            "shared_via_override": shared,
            "item_count": int(item_counts.get(folder.id, 0)),
        })
        result.append(view)
    return result


@router.post("/{project_id}/model-object-folders", status_code=201)
async def create_model_object_folder(
    project_id: UUID,
    payload: ModelObjectFolderCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail={"code": "folder_name_required"})
    duplicate = await session.scalar(select(ModelObjectFolder).where(
        ModelObjectFolder.project_id == project_id,
        ModelObjectFolder.name == name,
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail={"code": "folder_name_exists"})
    parent_folder = None
    if payload.parent_folder_id is not None:
        parent_folder = await session.get(ModelObjectFolder, payload.parent_folder_id)
        if not parent_folder or parent_folder.project_id != project_id:
            raise HTTPException(status_code=422, detail={"code": "invalid_parent_folder"})
    if parent_folder is not None:
        await require_content_permission(session, project_id, user, "model_object_folder", parent_folder.id, "edit")
    highest_sort_order = max(list(await session.scalars(
        select(ModelObjectFolder.sort_order).where(ModelObjectFolder.project_id == project_id)
    )) or [-1])
    if payload.parent_folder_id is not None and payload.root_group is not None:
        raise HTTPException(status_code=422, detail={"code": "invalid_folder_root"})
    folder = ModelObjectFolder(
        project_id=project_id,
        root_group=payload.root_group,
        parent_folder_id=parent_folder.id if parent_folder else None,
        name=name,
        sort_order=highest_sort_order + 1,
    )
    session.add(folder)
    await session.flush()
    await broadcast_catalogue_change(session, project_id, user, "model_object_folder", folder.id)
    await session.refresh(folder)
    return model_object_folder_view(folder)


@router.patch("/{project_id}/model-object-folders/{folder_id}")
async def patch_model_object_folder(
    project_id: UUID,
    folder_id: UUID,
    payload: ModelObjectFolderPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    folder = await session.scalar(
        select(ModelObjectFolder)
        .where(ModelObjectFolder.id == folder_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not folder or folder.project_id != project_id:
        raise HTTPException(status_code=404, detail="Folder not found")
    await require_content_permission(session, project_id, user, "model_object_folder", folder.id, "edit")
    fields = payload.model_fields_set
    if "name" in fields:
        name = (payload.name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail={"code": "folder_name_required"})
        duplicate = await session.scalar(select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
            ModelObjectFolder.name == name,
            ModelObjectFolder.id != folder_id,
        ))
        if duplicate:
            raise HTTPException(status_code=409, detail={"code": "folder_name_exists"})
        folder.name = name
    if "parent_folder_id" in fields:
        project_folders = list(await session.scalars(select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
        )))
        if payload.parent_folder_id is not None:
            parent = next((candidate for candidate in project_folders if candidate.id == payload.parent_folder_id), None)
            if parent is None:
                raise HTTPException(status_code=422, detail={"code": "invalid_parent_folder"})
            await require_content_permission(session, project_id, user, "model_object_folder", parent.id, "edit")
            if parent.id == folder.id or parent.id in model_object_folder_descendant_ids(project_folders, folder.id):
                raise HTTPException(status_code=422, detail={"code": "folder_cycle"})
        folder.parent_folder_id = payload.parent_folder_id
    if "root_group" in fields:
        if payload.root_group is not None and folder.parent_folder_id is not None:
            raise HTTPException(status_code=422, detail={"code": "invalid_folder_root"})
        folder.root_group = payload.root_group
    elif "parent_folder_id" in fields:
        folder.root_group = None
    await broadcast_catalogue_change(session, project_id, user, "model_object_folder", folder.id)
    await session.refresh(folder)
    return model_object_folder_view(folder)


async def soft_delete_model_object(
    session: AsyncSession,
    *,
    project_id: UUID,
    item: ModelObject,
    deleted_at: datetime,
) -> None:
    """Apply the canonical model-object deletion cascade without committing."""
    if item.deleted_at:
        return
    if await source_owned_model_object(session, project_id=project_id, model_object_id=item.id):
        raise HTTPException(status_code=409, detail={"code": "source_managed_item"})
    from ..table_contracts import CONTRACT_TYPE, contracts, relationship_for, table_node
    if item.object_type == CONTRACT_TYPE:
        raise HTTPException(status_code=409, detail="Detach the shared structure contract from its table controls first")
    shared_contracts = await contracts(session, project_id)
    if relationship_for(shared_contracts, item.id):
        raise HTTPException(status_code=409, detail="Detach this table from shared structure before deleting it")
    if item.object_type == "dbmlDatabase":
        linked_table_ids = {
            identifier for contract in shared_contracts
            for identifier in [
                (contract.metadata_values or {}).get("sourceTableId"),
                *((contract.metadata_values or {}).get("members") or {}).keys(),
            ] if identifier
        }
        if linked_table_ids:
            for identifier in linked_table_ids:
                try:
                    _, root, _ = await table_node(session, project_id, identifier)
                except (ValueError, TypeError):
                    continue
                if root.model_object_id == item.id:
                    raise HTTPException(status_code=409, detail="Detach shared structure contracts before deleting this database model")
    if await normative_owned_model_object(
        session,
        project_id=project_id,
        model_object_id=item.id,
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "normative_graph_patch_required"},
        )
    nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.model_object_id == item.id, CanvasNode.deleted_at.is_(None),
    )))
    source_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.source_model_object_id == item.id, CanvasNode.deleted_at.is_(None),
    )))
    for source_node in source_nodes:
        source_node.source_model_object_id = None
        source_node.revision += 1
    edges = list(await session.scalars(select(CanvasEdge).where(
        CanvasEdge.model_object_id == item.id, CanvasEdge.deleted_at.is_(None),
    )))
    cascade_model_object_ids: set[UUID] = set()
    if item.object_type == "dbmlDatabase" and nodes:
        await session.execute(delete(DatabaseInstance).where(DatabaseInstance.database_model_object_id == item.id))
        database_node_ids = {node.id for node in nodes if node.node_type == "dbmlDatabase"}
        group_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.parent_node_id.in_(database_node_ids),
            CanvasNode.node_type == "dbmlTableGroup",
            CanvasNode.deleted_at.is_(None),
        ))) if database_node_ids else []
        group_node_ids = {node.id for node in group_nodes}
        child_nodes = [*group_nodes, *list(await session.scalars(select(CanvasNode).where(
            CanvasNode.parent_node_id.in_(database_node_ids | group_node_ids),
            CanvasNode.node_type == "dbmlTable",
            CanvasNode.deleted_at.is_(None),
        )))] if database_node_ids else []
        child_node_ids = {node.id for node in child_nodes if node.node_type == "dbmlTable"}
        relationship_edges = list(await session.scalars(select(CanvasEdge).where(
            or_(CanvasEdge.source_node_id.in_(child_node_ids), CanvasEdge.target_node_id.in_(child_node_ids)),
            CanvasEdge.deleted_at.is_(None),
        ))) if child_node_ids else []
        nodes.extend(node for node in child_nodes if node not in nodes)
        edges.extend(edge for edge in relationship_edges if edge not in edges)
        cascade_model_object_ids.update(node.model_object_id for node in child_nodes)
        cascade_model_object_ids.update(edge.model_object_id for edge in relationship_edges)
    timelines = list(await session.scalars(select(Timeline).where(
        Timeline.model_object_id == item.id, Timeline.deleted_at.is_(None),
    )))
    tasks = list(await session.scalars(select(Task).where(
        Task.model_object_id == item.id, Task.deleted_at.is_(None),
    )))
    for member in [*nodes, *edges, *timelines, *tasks]:
        member.deleted_at = deleted_at
    if cascade_model_object_ids:
        await session.execute(update(ModelObject).where(ModelObject.id.in_(cascade_model_object_ids)).values(deleted_at=deleted_at))
    if tasks:
        task_ids = {task.id for task in tasks}
        schedules = list(await session.scalars(select(TimelineTask).where(TimelineTask.task_id.in_(task_ids))))
        schedule_ids = {schedule.id for schedule in schedules}
        if schedule_ids:
            await session.execute(delete(TimelineDependency).where(or_(
                TimelineDependency.predecessor_id.in_(schedule_ids),
                TimelineDependency.successor_id.in_(schedule_ids),
            )))
            parent_by_id = {schedule.id: schedule.parent_id for schedule in schedules}
            children = list(await session.scalars(select(TimelineTask).where(TimelineTask.parent_id.in_(schedule_ids))))
            for child in children:
                parent_id = child.parent_id
                while parent_id in parent_by_id:
                    parent_id = parent_by_id[parent_id]
                child.parent_id = parent_id
            await session.execute(update(Timeline).where(
                Timeline.id.in_({schedule.timeline_id for schedule in schedules})
            ).values(revision=Timeline.revision + 1))
        await session.execute(delete(TaskAssignment).where(TaskAssignment.task_id.in_(task_ids)))
        await session.execute(delete(TimelineTask).where(TimelineTask.task_id.in_(task_ids)))
    item.deleted_at = deleted_at
    await touch_boards(session, {member.board_id for member in [*nodes, *source_nodes, *edges]})


async def _retire_governed_processes(
    session: AsyncSession,
    project_id: UUID,
    removals: list["_GovernedProcessRemoval"],
    *,
    deleted_at: datetime,
) -> None:
    """Delete whole BPMN processes the way deleting them on their boards does."""
    from types import SimpleNamespace
    from .boards import normative_process_delete_plans, retire_normative_processes

    if not removals:
        return
    retired_ids = {removal.process.id for removal in removals}
    touched_board_ids: set[UUID] = set()
    by_board: dict[UUID, list[tuple[CanvasNode, dict, dict]]] = defaultdict(list)
    for removal in removals:
        for board_id, placement in removal.placements.items():
            by_board[board_id].append(placement)
    for board_id, placements in sorted(by_board.items(), key=lambda entry: str(entry[0])):
        board = await session.get(Board, board_id)
        operations = [
            SimpleNamespace(entity=entity, action="delete", id=member_id)
            for _root, nodes, edges in placements
            for entity, members in (("node", nodes), ("edge", edges))
            for member_id in members
        ]
        plans = await normative_process_delete_plans(session, board, operations)
        for _root, nodes, edges in placements:
            for member in [*nodes.values(), *edges.values()]:
                member.deleted_at = deleted_at
                retired_ids.update([member.model_object_id] if member.model_object_id else [])
        await retire_normative_processes(session, board, plans, deleted_at=deleted_at)
        touched_board_ids.add(board_id)
    # A process with no live placement still owns its definition.
    for removal in removals:
        if not removal.placements:
            await session.delete(removal.definition)
        removal.process.deleted_at = deleted_at
    # Links from other boards to retired items become plain shapes.
    linked_nodes = list(await session.scalars(select(CanvasNode).where(
        CanvasNode.source_model_object_id.in_(list(retired_ids)),
        CanvasNode.deleted_at.is_(None),
    )))
    for node in linked_nodes:
        node.source_model_object_id = None
        node.revision += 1
        touched_board_ids.add(node.board_id)
    await touch_boards(session, touched_board_ids)


def _is_normative_definition(definition: BpmnDefinition) -> bool:
    semantic = definition.semantic_document
    return isinstance(semantic, dict) and isinstance(semantic.get("normative_document"), dict)


@dataclass
class _GovernedProcessRemoval:
    process: ModelObject
    definition: BpmnDefinition
    # Board id -> (process root node, governed nodes, governed BPMN flows)
    placements: dict[UUID, tuple[CanvasNode, dict[UUID, CanvasNode], dict[UUID, CanvasEdge]]]


@dataclass
class _FolderDeletePlan:
    folder: ModelObjectFolder
    subtree_ids: set[UUID]
    items: list[ModelObject]
    processes: list[_GovernedProcessRemoval]
    # Items owned by a governed process that is filed outside this folder.
    blocked: list[tuple[ModelObject, ModelObject]]
    # Parts of the removed processes that are filed elsewhere; removed with them.
    outside_parts: list[ModelObject]


async def _plan_model_object_folder_delete(
    session: AsyncSession,
    project_id: UUID,
    folder: ModelObjectFolder,
    *,
    lock: bool,
) -> _FolderDeletePlan:
    """Everything a recursive folder delete removes, including whole BPMN processes."""
    from .boards import bpmn_process_members

    project_folders = list(await session.scalars(select(ModelObjectFolder).where(
        ModelObjectFolder.project_id == project_id,
    )))
    subtree_ids = {folder.id, *model_object_folder_descendant_ids(project_folders, folder.id)}
    items_query = select(ModelObject).where(
        ModelObject.project_id == project_id,
        ModelObject.folder_id.in_(subtree_ids),
        ModelObject.deleted_at.is_(None),
    )
    items = list(await session.scalars(items_query.with_for_update() if lock else items_query))
    items_by_id = {item.id: item for item in items}
    if not items:
        return _FolderDeletePlan(folder, subtree_ids, items, [], [], [])

    definitions = [
        definition for definition in await session.scalars(select(BpmnDefinition).where(
            BpmnDefinition.project_id == project_id,
        ))
        if _is_normative_definition(definition)
    ]
    definitions_by_process = {definition.process_model_object_id: definition for definition in definitions}
    roots = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type == "bpmnContainer",
            CanvasNode.model_object_id.in_(list(definitions_by_process)),
        )
    )) if definitions_by_process else []

    # Which governed process owns each placed BPMN item, across every board.
    owner_by_item: dict[UUID, UUID] = {}
    placements_by_process: dict[UUID, dict[UUID, tuple[CanvasNode, dict, dict]]] = defaultdict(dict)
    for board_id in sorted({root.board_id for root in roots}, key=str):
        live_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board_id, CanvasNode.deleted_at.is_(None),
        )))
        live_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board_id, CanvasEdge.deleted_at.is_(None),
        )))
        nodes_by_id = {node.id: node for node in live_nodes}
        for root in (root for root in roots if root.board_id == board_id):
            nodes, edges = bpmn_process_members(root, live_nodes, live_edges, nodes_by_id=nodes_by_id)
            placements_by_process[root.model_object_id][board_id] = (root, nodes, edges)
            for member in [*nodes.values(), *edges.values()]:
                if member.model_object_id is not None:
                    owner_by_item.setdefault(member.model_object_id, root.model_object_id)

    processes = [
        _GovernedProcessRemoval(
            process=items_by_id[process_id],
            definition=definition,
            placements=placements_by_process.get(process_id, {}),
        )
        for process_id, definition in definitions_by_process.items()
        if process_id in items_by_id
    ]
    removed_process_ids = {removal.process.id for removal in processes}
    blocked: list[tuple[ModelObject, ModelObject]] = []
    outside_owner_ids = {
        owner_id for item_id, owner_id in owner_by_item.items()
        if item_id in items_by_id and owner_id not in removed_process_ids
    }
    outside_owners = {
        owner.id: owner for owner in await session.scalars(select(ModelObject).where(
            ModelObject.id.in_(list(outside_owner_ids)),
        ))
    } if outside_owner_ids else {}
    for item in items:
        owner_id = owner_by_item.get(item.id)
        if owner_id is not None and owner_id not in removed_process_ids and owner_id in outside_owners:
            blocked.append((item, outside_owners[owner_id]))
    outside_part_ids = [
        item_id for item_id, owner_id in owner_by_item.items()
        if owner_id in removed_process_ids and item_id not in items_by_id
    ]
    outside_parts = list(await session.scalars(select(ModelObject).where(
        ModelObject.id.in_(outside_part_ids),
        ModelObject.deleted_at.is_(None),
    ))) if outside_part_ids else []
    return _FolderDeletePlan(folder, subtree_ids, items, processes, blocked, outside_parts)


@router.get("/{project_id}/model-object-folders/{folder_id}/delete-preview")
async def preview_model_object_folder_delete(
    project_id: UUID,
    folder_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """What deleting this folder and its contents would remove, for confirmation."""
    await require_project_role(session, project_id, user, "editor")
    folder = await session.get(ModelObjectFolder, folder_id)
    if not folder or folder.project_id != project_id:
        raise HTTPException(status_code=404, detail="Folder not found")
    await require_content_permission(session, project_id, user, "model_object_folder", folder.id, "edit")
    plan = await _plan_model_object_folder_delete(session, project_id, folder, lock=False)
    counts: dict[str, int] = defaultdict(int)
    for item in plan.items:
        counts[item.object_type] += 1
    outside_counts: dict[str, int] = defaultdict(int)
    for item in plan.outside_parts:
        outside_counts[item.object_type] += 1
    board_ids = {board_id for removal in plan.processes for board_id in removal.placements}
    board_names = {
        board.id: board.name for board in await session.scalars(select(Board).where(Board.id.in_(list(board_ids))))
    } if board_ids else {}
    return {
        "folder_id": str(folder.id),
        "folder_name": folder.name,
        "nested_folder_count": len(plan.subtree_ids) - 1,
        "item_count": len(plan.items),
        "items_by_type": [
            {"object_type": object_type, "count": count}
            for object_type, count in sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
        ],
        "bpmn_processes": [
            {
                "id": str(removal.process.id),
                "name": removal.process.name,
                "boards": sorted(board_names.get(board_id, "Board") for board_id in removal.placements),
                "board_ids": sorted(str(board_id) for board_id in removal.placements),
            }
            for removal in sorted(plan.processes, key=lambda removal: removal.process.name.casefold())
        ],
        "boards_affected": sorted(set(board_names.values())),
        # Process parts filed outside this folder that go with their process.
        "outside_item_count": len(plan.outside_parts),
        "outside_items_by_type": [
            {"object_type": object_type, "count": count}
            for object_type, count in sorted(outside_counts.items(), key=lambda entry: (-entry[1], entry[0]))
        ],
        "blocked": [
            {"id": str(item.id), "name": item.name, "object_type": item.object_type, "process_name": owner.name}
            for item, owner in plan.blocked
        ],
    }


@router.delete("/{project_id}/model-object-folders/{folder_id}", status_code=204)
async def delete_model_object_folder(
    project_id: UUID,
    folder_id: UUID,
    recursive: bool = False,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    await require_project_role(session, project_id, user, "editor")
    await lock_project_content_boundary(session, project_id)
    folder = await session.scalar(
        select(ModelObjectFolder)
        .where(ModelObjectFolder.id == folder_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not folder or folder.project_id != project_id:
        raise HTTPException(status_code=404, detail="Folder not found")
    await require_content_permission(session, project_id, user, "model_object_folder", folder.id, "edit")
    if recursive:
        plan = await _plan_model_object_folder_delete(session, project_id, folder, lock=True)
        subtree_ids = plan.subtree_ids
        if plan.blocked:
            raise HTTPException(status_code=409, detail={
                "code": "folder_contains_bpmn_elements_of_other_processes",
                "items": [{"name": item.name, "process_name": owner.name} for item, owner in plan.blocked[:20]],
            })
        for board_id in sorted({board_id for removal in plan.processes for board_id in removal.placements}, key=str):
            await require_content_permission(session, project_id, user, "board", board_id, "edit")
        deleted_at = datetime.now(timezone.utc)
        await _retire_governed_processes(session, project_id, plan.processes, deleted_at=deleted_at)
        for item in plan.items:
            await soft_delete_model_object(session, project_id=project_id, item=item, deleted_at=deleted_at)
        await session.execute(delete(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
            ModelObjectFolder.id.in_(subtree_ids),
        ))
    else:
        subtree_ids = {folder.id}
        await session.execute(update(ModelObject).where(
            ModelObject.project_id == project_id,
            ModelObject.folder_id == folder_id,
        ).values(folder_id=folder.parent_folder_id))
        await session.execute(update(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project_id,
            ModelObjectFolder.parent_folder_id == folder_id,
        ).values(parent_folder_id=folder.parent_folder_id, root_group=folder.root_group))
        await session.delete(folder)
    await broadcast_catalogue_change(session, project_id, user, "model_object_folder", folder_id)


@router.get("/{project_id}/model-objects/{object_id}/details")
async def get_model_object_details(
    project_id: UUID,
    object_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_content_permission(session, project_id, user, "model_object", object_id, "view")
    item = await session.get(ModelObject, object_id)
    if not item or item.project_id != project_id or item.deleted_at or item.object_type == "dbmlTableContract":
        raise HTTPException(status_code=404, detail="Model object not found")
    return {
        "id": str(item.id),
        "name": item.name,
        "resource_type": "item",
        "usage_count": await model_object_usage_count(session, item),
        "placements": await model_object_placement_views(session, item, user),
    }


@router.get("/{project_id}/model-objects/{object_id}")
async def get_model_object(
    project_id: UUID,
    object_id: UUID,
    response: Response,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    """Load one catalogue item without hydrating the full project catalogue."""
    started_at = perf_counter()
    item, access = await require_content_permission(
        session, project_id, user, "model_object", object_id, "view"
    )
    if item.object_type == "dbmlTableContract":
        raise HTTPException(status_code=404, detail="Model object not found")
    result = model_object_view(item)
    result["effective_permission"] = access.permission
    response.headers["Server-Timing"] = (
        f"model_object;dur={(perf_counter() - started_at) * 1000:.2f}"
    )
    return result


@router.patch("/{project_id}/model-objects/{object_id}")
async def patch_model_object(
    project_id: UUID,
    object_id: UUID,
    payload: ModelObjectPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_content_permission(session, project_id, user, "model_object", object_id, "edit")
    await lock_project_content_boundary(session, project_id)
    item = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == object_id, ModelObject.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not item or item.project_id != project_id or item.deleted_at or item.object_type == "dbmlTableContract":
        raise HTTPException(status_code=404, detail="Model object not found")
    fields = set(payload.model_fields_set)
    if "name" in fields and (payload.name or "").strip() == item.name:
        fields.remove("name")
    if "name" in fields and await source_owned_model_object(
        session,
        project_id=project_id,
        model_object_id=item.id,
    ):
        raise HTTPException(status_code=409, detail={"code": "source_managed_item"})
    if "name" in fields and await normative_owned_model_object(
        session,
        project_id=project_id,
        model_object_id=item.id,
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "normative_graph_patch_required"},
        )
    if "folder_id" in fields:
        if item.object_type == "timeline":
            raise HTTPException(status_code=422, detail={"code": "timeline_folder_is_fixed"})
        if payload.folder_id is not None:
            folder = await session.get(ModelObjectFolder, payload.folder_id)
            if not folder or folder.project_id != project_id:
                raise HTTPException(status_code=422, detail={"code": "invalid_folder"})
            await require_content_permission(session, project_id, user, "model_object_folder", folder.id, "edit")
        item.folder_id = payload.folder_id
    if "name" in fields:
        name = (payload.name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail={"code": "item_name_required"})
        duplicate = await session.scalar(select(ModelObject.id).where(
            ModelObject.project_id == project_id,
            ModelObject.deleted_at.is_(None),
            ModelObject.object_type.not_in(AESTHETIC_MODEL_OBJECT_TYPES),
            func.lower(ModelObject.name) == name.casefold(),
            ModelObject.id != item.id,
        ))
        if duplicate:
            raise HTTPException(status_code=409, detail={"code": "item_name_exists"})
        previous_name = item.name
        item.name = name
        nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.model_object_id == item.id, CanvasNode.deleted_at.is_(None),
        )))
        source_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.source_model_object_id == item.id, CanvasNode.deleted_at.is_(None),
        )))
        edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.model_object_id == item.id, CanvasEdge.deleted_at.is_(None),
        )))
        timelines = list(await session.scalars(select(Timeline).where(
            Timeline.model_object_id == item.id, Timeline.deleted_at.is_(None),
        )))
        tasks = list(await session.scalars(select(Task).where(
            Task.model_object_id == item.id, Task.deleted_at.is_(None),
        )))
        renamed_board_ids = set()
        for node in nodes:
            if (node.label or {}).get("text") == previous_name:
                node.label = {**(node.label or {}), "text": name}
                node.revision += 1
                renamed_board_ids.add(node.board_id)
        for node in source_nodes:
            if (node.label or {}).get("text") == previous_name:
                node.label = {**(node.label or {}), "text": name}
                node.revision += 1
                renamed_board_ids.add(node.board_id)
        for edge in edges:
            if edge.label != name:
                edge.label = name
                edge.revision += 1
                renamed_board_ids.add(edge.board_id)
        for timeline in timelines:
            timeline.name = name
            timeline.revision += 1
        for task in tasks:
            task.title = name
        await touch_boards(session, renamed_board_ids)
    appearance_fields = fields & ITEM_APPEARANCE.keys()
    if appearance_fields:
        if item.object_type not in {"item", "role"}:
            raise HTTPException(status_code=422, detail={"code": "item_appearance_not_editable"})
        old_metadata = dict(item.metadata_values or {})
        metadata = dict(old_metadata)
        changes = {}
        for field in appearance_fields:
            value = getattr(payload, field)
            if value is None:
                raise HTTPException(status_code=422, detail={"code": "item_appearance_required", "field": field})
            if field == "icon":
                value = value.strip()
                if not value:
                    raise HTTPException(status_code=422, detail={"code": "item_icon_required"})
            if field == "corner_radius" and value != "pill" and not 0 <= value <= 999:
                raise HTTPException(status_code=422, detail={"code": "invalid_corner_radius"})
            if field.endswith("_color"):
                value = value.lower()
            changes[field] = value
            metadata[ITEM_APPEARANCE[field][2]] = value
        if "text_color" in changes:
            metadata["node_text_color_explicit"] = True
        item.metadata_values = metadata
        reference_nodes = list(await session.scalars(select(CanvasNode).where(
            CanvasNode.model_object_id == item.id,
            CanvasNode.deleted_at.is_(None),
            CanvasNode.node_type == "icon",
        )))
        changed_boards = set()
        for node in reference_nodes:
            if apply_item_appearance(node, old_metadata, changes, payload.appearance_propagation == "preserve_custom"):
                node.revision += 1
                changed_boards.add(node.board_id)
        await touch_boards(session, changed_boards)
    await broadcast_catalogue_change(session, project_id, user, "model_object", item.id)
    await session.refresh(item)
    return model_object_view(item)


@router.delete("/{project_id}/model-objects/{object_id}", status_code=204)
async def delete_model_object(
    project_id: UUID,
    object_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    await require_content_permission(session, project_id, user, "model_object", object_id, "edit")
    await lock_project_content_boundary(session, project_id)
    item = await session.scalar(
        select(ModelObject)
        .where(ModelObject.id == object_id, ModelObject.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not item or item.project_id != project_id or item.deleted_at:
        raise HTTPException(status_code=404, detail="Model object not found")
    await soft_delete_model_object(
        session,
        project_id=project_id,
        item=item,
        deleted_at=datetime.now(timezone.utc),
    )
    await broadcast_catalogue_change(session, project_id, user, "model_object", item.id)


@router.get("/{project_id}/memberships")
async def list_memberships(
    project_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> list[dict]:
    await require_project_roster_access(session, project_id, user)
    project = await session.get(Project, project_id)
    if not project or project.deleted_at:
        raise HTTPException(status_code=404, detail="Project not found")
    owner = await session.get(User, project.owner_id)
    rows = (await session.execute(
        select(ProjectMembership, User)
        .join(User, User.id == ProjectMembership.user_id)
        .where(ProjectMembership.project_id == project_id, User.is_active.is_(True))
        .order_by(User.display_name, User.email)
    )).all()
    users = [await project_membership_view(
        session, project_id, owner, membership=None, role="owner",
    )] if owner and owner.is_active else []
    users.extend([
        await project_membership_view(session, project_id, member, membership=membership, role=membership.role)
        for membership, member in rows if member.id != project.owner_id
    ])
    return users


@router.get("/{project_id}/memberships/users/{member_user_id}/details")
async def get_membership_details(
    project_id: UUID,
    member_user_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_roster_access(session, project_id, user)
    project = await session.get(Project, project_id)
    member = await session.get(User, member_user_id)
    membership = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.project_id == project_id,
        ProjectMembership.user_id == member_user_id,
    ))
    if not project or project.deleted_at or not member or (project.owner_id != member_user_id and not membership):
        raise HTTPException(status_code=404, detail="Project user not found")
    return {
        "id": str(member_user_id),
        "name": member.display_name,
        "resource_type": "project_user",
        "usage_count": await project_user_usage_count(session, project_id, member_user_id),
    }


@router.post("/{project_id}/memberships", status_code=201)
async def create_membership(
    project_id: UUID,
    payload: MembershipCreate,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_roster_access(session, project_id, user, manage=True)
    member = await session.scalar(select(User).where(User.email == payload.email.lower(), User.is_active.is_(True)))
    if not member:
        raise HTTPException(status_code=422, detail={"code": "unknown_user"})
    project, _organization = await lock_project_collaboration_boundary(session, project_id)
    if project.owner_id == member.id:
        raise HTTPException(status_code=409, detail={"code": "membership_exists"})
    existing = await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id == project_id, ProjectMembership.user_id == member.id))
    if existing:
        raise HTTPException(status_code=409, detail={"code": "membership_exists"})
    await enforce_project_member_capacity(
        session,
        project,
        member.email,
        payload.role,
        prospective_user_id=member.id,
    )
    membership = ProjectMembership(project_id=project_id, user_id=member.id, role=payload.role)
    session.add(membership)
    await session.execute(update(ProjectInvitation).where(
        ProjectInvitation.project_id == project_id,
        ProjectInvitation.email == member.email.lower(),
        ProjectInvitation.accepted_at.is_(None),
        ProjectInvitation.revoked_at.is_(None),
    ).values(revoked_at=datetime.now(timezone.utc)))
    await session.flush()
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "project.membership.changed", "projectId": str(project_id),
        "projectSequence": sequence, "actorId": str(user.id), "entityId": str(membership.id),
        "affectedUserId": str(membership.user_id),
    })
    await session.refresh(membership)
    return await project_membership_view(session, project_id, member, membership=membership, role=membership.role)


@router.patch("/{project_id}/memberships/{membership_id}")
async def patch_membership(
    project_id: UUID,
    membership_id: UUID,
    payload: MembershipPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_roster_access(session, project_id, user, manage=True)
    project, _organization = await lock_project_collaboration_boundary(session, project_id)
    membership = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.id == membership_id,
        ProjectMembership.project_id == project_id,
    ).with_for_update())
    if not membership or membership.project_id != project_id:
        raise HTTPException(status_code=404, detail="Membership not found")
    member = await session.get(User, membership.user_id)
    if payload.role is not None:
        await enforce_project_member_capacity(
            session,
            project,
            member.email if member else "",
            payload.role,
            prospective_user_id=membership.user_id,
        )
        membership.role = payload.role
    nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(Board.project_id == project_id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None))
    ))
    reference_nodes = [node for node in nodes if isinstance(node.payload, dict) and str(node.payload.get("projectUserId") or "") == str(membership.user_id)]
    for node in reference_nodes:
        needs_email = bool(member and is_pending_project_user(member))
        node.payload = {
            **node.payload,
            "projectUserRole": membership.role,
            "projectUserEmail": project_user_email(member) if member else "",
            "projectUserNeedsEmail": needs_email,
        }
        if not needs_email:
            node.style = {**(node.style or {}), "fill": "#101c2d", "stroke": "#67e8f9", "textColor": "#e2e8f0"}
        node.revision += 1
    await touch_boards(session, {node.board_id for node in reference_nodes})
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "project.membership.changed", "projectId": str(project_id),
        "projectSequence": sequence, "actorId": str(user.id), "entityId": str(membership.id),
        "affectedUserId": str(membership.user_id),
    })
    if not member:
        raise HTTPException(status_code=404, detail="Project user not found")
    return await project_membership_view(session, project_id, member, membership=membership, role=membership.role)


@router.patch("/{project_id}/memberships/{membership_id}/ai-access")
async def patch_project_member_ai_access(
    project_id: UUID,
    membership_id: UUID,
    payload: MemberAIAccessPatch,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> dict:
    await require_project_roster_access(session, project_id, user, manage=True)
    await lock_project_collaboration_boundary(session, project_id)
    membership = await session.scalar(select(ProjectMembership).where(
        ProjectMembership.id == membership_id,
        ProjectMembership.project_id == project_id,
    ).with_for_update())
    if not membership:
        raise HTTPException(status_code=404, detail="Membership not found")
    member = await session.get(User, membership.user_id)
    if not member:
        raise HTTPException(status_code=404, detail="Project user not found")
    before = {
        "ai_access": "allowed" if membership.ai_enabled else "blocked",
        "goal_access": "allowed" if membership.goal_enabled else "blocked",
    }
    membership.ai_enabled = payload.ai_access == "allowed"
    membership.goal_enabled = payload.goal_access == "allowed"
    record_project_event(
        session,
        project_id=project_id,
        actor_id=user.id,
        event_type="project.member_ai_access_changed",
        entity_type="project_membership",
        entity_id=membership.id,
        source="user",
        data={
            "user_id": str(member.id),
            "before": before,
            "after": {"ai_access": payload.ai_access, "goal_access": payload.goal_access},
        },
    )
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await session.refresh(membership)
    await connections.broadcast(project_id, {
        "type": "project.membership.changed",
        "projectId": str(project_id),
        "projectSequence": sequence,
        "actorId": str(user.id),
        "entityId": str(membership.id),
    })
    return await project_membership_view(session, project_id, member, membership=membership, role=membership.role)


@router.delete("/{project_id}/memberships/{membership_id}", status_code=204)
async def delete_membership(
    project_id: UUID,
    membership_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
) -> None:
    await require_project_roster_access(session, project_id, user, manage=True)
    await lock_project_collaboration_boundary(session, project_id)
    # Re-check permission after the shared Project lock so a concurrent role
    # downgrade/removal cannot authorize a stale mutation.
    await require_project_roster_access(session, project_id, user, manage=True)
    membership = await session.scalar(
        select(ProjectMembership)
        .where(
            ProjectMembership.id == membership_id,
            ProjectMembership.project_id == project_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not membership or membership.project_id != project_id:
        raise HTTPException(status_code=404, detail="Membership not found")
    task_ids = select(Task.id).where(Task.project_id == project_id)
    await session.execute(delete(TaskAssignment).where(
        TaskAssignment.task_id.in_(task_ids), TaskAssignment.user_id == membership.user_id,
    ))
    nodes = list(await session.scalars(
        select(CanvasNode)
        .join(Board, Board.id == CanvasNode.board_id)
        .where(Board.project_id == project_id, Board.deleted_at.is_(None), CanvasNode.deleted_at.is_(None))
    ))
    reference_nodes = [node for node in nodes if isinstance(node.payload, dict) and str(node.payload.get("projectUserId") or "") == str(membership.user_id)]
    deleted_at = datetime.now(timezone.utc)
    for node in reference_nodes:
        node.deleted_at = deleted_at
    if reference_nodes:
        await session.execute(update(ModelObject).where(
            ModelObject.id.in_({node.model_object_id for node in reference_nodes}),
            ModelObject.object_type.in_(AESTHETIC_MODEL_OBJECT_TYPES),
        ).values(deleted_at=deleted_at))
    await touch_boards(session, {node.board_id for node in reference_nodes})
    affected_user_id = membership.user_id
    await session.delete(membership)
    sequence = await next_project_sequence(session, project_id)
    await session.commit()
    await connections.broadcast(project_id, {
        "type": "project.membership.changed", "projectId": str(project_id),
        "projectSequence": sequence, "actorId": str(user.id), "entityId": str(membership_id), "deleted": True,
        "affectedUserId": str(affected_user_id),
    })
