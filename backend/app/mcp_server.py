from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings as FastMCPSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolResult,
    ImageContent,
    ResourceLink,
    TextContent,
    ToolAnnotations,
)
from sqlalchemy import select

from .audit import record_project_event
from .canvas_relationships import VISUAL_GROUP_CREATION_DISABLED, is_visual_group_payload
from .config import settings
from .database import SessionLocal
from .dependencies import ROLE_LEVEL, project_role
from .mcp_architecture import (
    read_managed_architecture_board as read_managed_architecture_board_content,
)
from .mcp_architecture import (
    sync_managed_architecture_board as sync_managed_architecture_board_content,
)
from .mcp_architecture import (
    validate_architecture_payload,
)
from .mcp_board_guides import read_board_guide as read_board_guide_content
from .mcp_bpmn import (
    import_canonical_bpmn as import_canonical_bpmn_content,
)
from .mcp_bpmn import (
    prepare_canonical_bpmn_relocation as prepare_canonical_bpmn_relocation_content,
)
from .mcp_bpmn import (
    relocate_canonical_bpmn as relocate_canonical_bpmn_content,
)
from .mcp_bpmn import adopt_canonical_bpmn as adopt_canonical_bpmn_content
from .mcp_bpmn import revise_canonical_bpmn as revise_canonical_bpmn_content
from .mcp_native_bpmn_routes import (
    NativeBpmnRouteEdit,
    set_native_bpmn_edge_route as set_native_bpmn_edge_route_content,
)
from .mcp_bpmn import (
    preview_canonical_bpmn_import as preview_canonical_bpmn_import_content,
)
from .mcp_bpmn import (
    preview_canonical_bpmn_relocation as preview_canonical_bpmn_relocation_content,
)
from .mcp_bpmn import (
    validate_canonical_bpmn_import_payload,
)
from .mcp_content import (
    connect_model_object_placements as connect_model_objects_content,
)
from .mcp_content import (
    connect_nodes as connect_nodes_content,
)
from .mcp_content import (
    create_board as create_board_content,
)
from .mcp_content import (
    create_canvas_node as create_canvas_node_content,
)
from .mcp_content import (
    delete_content_link as delete_content_link_content,
    list_content_links as list_content_links_content,
    upsert_content_link as upsert_content_link_content,
)
from .mcp_content import (
    create_semantic_object,
    place_semantic_object,
    update_semantic_object,
)
from .mcp_content import (
    get_board_snapshot as get_board_snapshot_content,
)
from .mcp_content import (
    get_model_object_relationships as get_model_object_relationships_content,
)
from .mcp_content import (
    get_project_context as get_project_context_content,
)
from .mcp_content import (
    get_definition_role_catalogue as get_definition_role_catalogue_content,
)
from .mcp_board_presentation import (
    apply_board_presentation_patch as apply_board_presentation_patch_content,
)
from .mcp_content import (
    list_model_objects as list_model_objects_content,
)
from .mcp_content import (
    promote_canvas_node_to_model_object as promote_canvas_node_content,
)
from .mcp_content import (
    search_project_documents as search_project_documents_content,
)
from .mcp_documents import (
    upsert_project_document as upsert_project_document_content,
)
from .mcp_folders import (
    organize_board_folders as organize_board_folders_content,
    organize_item_folders as organize_item_folders_content,
    read_project_folders as read_project_folders_content,
    validate_board_folder_payload,
    validate_item_folder_payload,
)
from .mcp_dbml import (
    create_canonical_dbml_database as create_canonical_dbml_database_content,
    list_dbml_table_governance as list_dbml_table_governance_content,
    preview_canonical_dbml_schema as preview_canonical_dbml_schema_content,
    read_canonical_dbml_database as read_canonical_dbml_database_content,
    update_canonical_dbml_database as update_canonical_dbml_database_content,
    validate_dbml_create_payload,
    validate_dbml_patch_payload,
)
from .mcp_documents import (
    validate_project_document_payload,
)
from .mcp_exports import (
    BoardExportError,
    board_export_store,
    canonical_request_digest,
    export_capabilities,
    export_requires_async,
    inspect_layout,
    normalize_settings,
    render_preview,
    validate_revision,
)
from .mcp_proposals import create_change_proposal
from .mcp_proposals import list_change_proposals as list_change_proposals_content
from .mcp_rate_limit import MCPRateLimitExceeded, mcp_rate_limiter
from .mcp_roadmap_patches import (
    RoadmapPatchConflict,
    RoadmapPatchOperationInput,
    roadmap_etags,
    validate_roadmap_patch_payload,
)
from .mcp_roadmap_patches import (
    patch_managed_roadmap as patch_managed_roadmap_content,
)
from .mcp_roadmaps import (
    read_managed_roadmap as read_managed_roadmap_content,
)
from .mcp_roadmaps import (
    sync_managed_roadmap as sync_managed_roadmap_content,
)
from .mcp_roadmaps import (
    validate_roadmap_payload,
)
from .mcp_versions import (
    create_project_version_candidate as create_project_version_candidate_content,
)
from .mcp_versions import (
    prepare_project_version_candidate,
)
from .mcp_versions import (
    read_project_version_candidate as read_project_version_candidate_content,
)
from .mcp_process_sources import read_project_version_bpmn as read_project_version_bpmn_content
from .metrics import observe_mcp, record_mcp_conflict
from .models import Project, ProjectMCPToken, User
from .security import token_digest

logger = logging.getLogger(__name__)

# MCP 1.29 ships this generic settings model with a deferred forward reference.
# Resolve it once so Pydantic 2.13 does not warn on every lazily-built server.
FastMCPSettings.model_rebuild()

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _compact_result(payload: dict[str, Any], summary: str, *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=summary[:1_000])],
        structuredContent=payload,
        isError=is_error,
    )


def _export_error(error: BoardExportError) -> CallToolResult:
    return _compact_result(error.payload(), str(error), is_error=True)


def _export_record_result(record: Any) -> CallToolResult:
    metadata = record.metadata()
    content: list[Any] = [TextContent(
        type="text",
        text=(
            f"Export {record.export_id} is complete and available until {metadata['expiresAt']}."
            if record.status == "complete" else
            f"Export {record.export_id} is {record.status}. Use get_board_export_status to check it."
        ),
    )]
    if record.status == "complete" and record.artifact:
        content.append(ResourceLink(
            type="resource_link",
            name=record.artifact.filename,
            title=f"Costruct board export ({record.format.upper()})",
            uri=metadata["resourceUri"],
            description=(
                f"Read-only export of board revision {record.board_revision}; "
                f"SHA-256 {metadata['sha256']}."
            ),
            mimeType=record.artifact.mime_type,
            size=len(record.artifact.data),
        ))
    return CallToolResult(content=content, structuredContent=metadata, isError=record.status == "failed")


async def _audit_export_request(context: MCPAuthContext, record: Any) -> None:
    metadata = record.metadata()
    async with SessionLocal() as session:
        record_project_event(
            session,
            project_id=context.project_id,
            actor_id=context.user_id,
            event_type="mcp.board.export",
            entity_type="board",
            entity_id=UUID(record.board_id),
            source="mcp",
            request_id=record.idempotency_key,
            data={
                "exportId": record.export_id,
                "tokenId": str(context.token_id),
                "revision": record.board_revision,
                "format": record.format,
                "status": record.status,
                "size": metadata.get("byteSize"),
                "sha256": metadata.get("sha256"),
            },
        )
        await session.commit()


async def _render_queued_export(
    context: MCPAuthContext,
    record: Any,
    snapshot: dict[str, Any],
    settings: dict[str, Any],
) -> None:
    if await board_export_store.render(record, snapshot, settings):
        await _audit_export_request(context, record)


def _compact_roadmap_view(
    result: dict[str, Any],
    *,
    view: str,
    task_keys: list[str] | None,
    task_statuses: list[str] | None,
    cursor: int,
    limit: int,
    include_deliverables: bool,
    include_dependencies: bool,
) -> dict[str, Any]:
    if not result.get("found"):
        return result
    if view not in {"summary", "tasks", "document", "diagram", "full"}:
        raise ValueError("view must be summary, tasks, document, diagram, or full")
    if cursor < 0:
        raise ValueError("cursor must be zero or greater")
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    spec = result.get("syncSpec")
    if not isinstance(spec, dict):
        raise ValueError("A compact roadmap view requires the complete managed specification")
    versions = roadmap_etags(spec)
    if view == "full":
        result["etags"] = versions
        return result
    timeline = spec["timeline"]
    deliverable_count = sum(len(item.get("deliverables") or []) for item in timeline["tasks"])
    compact: dict[str, Any] = {
        "roadmapKey": spec["roadmap_key"],
        "found": True,
        "board": result["board"],
        "document": {
            "title": spec["title"],
            "characterCount": len(spec["document_markdown"]),
            "etag": versions["document"],
        },
        "diagram": {
            "totalNodes": len(spec["diagram_nodes"]),
            "totalEdges": len(spec["diagram_edges"]),
            "nodeCollectionEtag": versions["collections"]["diagram_node"],
            "edgeCollectionEtag": versions["collections"]["diagram_edge"],
        },
        "timeline": {
            "id": result["timeline"]["id"],
            "externalKey": timeline["external_key"],
            "name": timeline["name"],
            "revision": result["timeline"]["revision"],
            "rangeStart": timeline["range_start"],
            "rangeEnd": timeline["range_end"],
            "etag": versions["timeline"],
            "counts": {
                "lanes": len(timeline["lanes"]),
                "tasks": len(timeline["tasks"]),
                "dependencies": len(timeline["dependencies"]),
                "deliverables": deliverable_count,
            },
            "collectionEtags": {
                "lanes": versions["collections"]["lane"],
                "tasks": versions["collections"]["task"],
                "dependencies": versions["collections"]["dependency"],
            },
        },
    }
    if view == "document":
        compact["document"]["markdown"] = spec["document_markdown"]
    elif view == "diagram":
        compact["diagram"]["nodes"] = [
            {**item, "etag": versions["entities"]["diagram_node"][item["external_key"]]}
            for item in spec["diagram_nodes"]
        ]
        compact["diagram"]["edges"] = [
            {**item, "etag": versions["entities"]["diagram_edge"][item["external_key"]]}
            for item in spec["diagram_edges"]
        ]
    elif view == "tasks":
        requested_keys = set(task_keys or [])
        requested_statuses = set(task_statuses or [])
        selected = [
            item for item in timeline["tasks"]
            if (not requested_keys or item["external_key"] in requested_keys)
            and (not requested_statuses or item["status"] in requested_statuses)
        ]
        page = selected[cursor:cursor + limit]
        task_outputs: list[dict[str, Any]] = []
        for item in page:
            task = dict(item)
            deliverables = list(task.pop("deliverables", []) or [])
            task["etag"] = versions["entities"]["task"][task["external_key"]]
            task["deliverablesEtag"] = versions["deliverableCollections"][task["external_key"]]
            task["deliverableCount"] = len(deliverables)
            if include_deliverables:
                task["deliverables"] = [
                    {
                        **deliverable,
                        "etag": versions["entities"]["deliverable"][task["external_key"]][
                            deliverable["external_key"]
                        ],
                    }
                    for deliverable in deliverables
                ]
            task_outputs.append(task)
        compact["timeline"]["lanes"] = [
            {**item, "etag": versions["entities"]["lane"][item["external_key"]]}
            for item in timeline["lanes"]
        ]
        compact["timeline"]["tasks"] = task_outputs
        if include_dependencies:
            selected_keys = {item["external_key"] for item in page}
            compact["timeline"]["dependencies"] = [
                {**item, "etag": versions["entities"]["dependency"][item["external_key"]]}
                for item in timeline["dependencies"]
                if item["predecessor_key"] in selected_keys or item["successor_key"] in selected_keys
            ]
        compact["page"] = {
            "cursor": cursor,
            "limit": limit,
            "returned": len(page),
            "total": len(selected),
            "nextCursor": cursor + len(page) if cursor + len(page) < len(selected) else None,
        }
    return compact


@dataclass(frozen=True)
class MCPAuthContext:
    project_id: UUID
    project_name: str
    token_id: UUID
    user_id: UUID
    role: str
    can_write: bool
    direct_apply: bool
    capabilities: frozenset[str]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def validate_bearer_token(raw_token: str) -> MCPAuthContext | None:
    """Revalidate the stored digest, expiry, user, and current project role."""
    async with SessionLocal() as session:
        token = await session.scalar(select(ProjectMCPToken).where(
            ProjectMCPToken.token_hash == token_digest(raw_token),
            ProjectMCPToken.is_active.is_(True),
        ))
        if not token or (token.expires_at and _aware(token.expires_at) <= datetime.now(timezone.utc)):
            return None
        user = await session.get(User, token.created_by_id)
        project = await session.scalar(select(Project).where(
            Project.id == token.project_id, Project.deleted_at.is_(None),
        ))
        if not user or not user.is_active or not project:
            return None
        role = await project_role(session, project.id, user.id)
        if role is None:
            return None
        capabilities = set(token.capabilities or [])
        if ROLE_LEVEL[role] < ROLE_LEVEL["editor"]:
            capabilities -= {
                "objects.propose", "canvas.propose", "boards.propose",
                "roadmaps.propose", "documents.propose", "architecture.propose",
                "bpmn.propose", "dbml.propose", "versions.propose",
                "objects.write",
                "canvas.write", "boards.write", "roadmaps.write", "documents.write",
                "architecture.write",
                "bpmn.write", "dbml.write", "versions.write", "boards.presentation.write",
            }
        elif ROLE_LEVEL[role] < ROLE_LEVEL["administrator"]:
            capabilities -= {
                "boards.propose", "objects.write", "canvas.write", "boards.write",
                "roadmaps.write", "documents.write", "architecture.write", "bpmn.write",
                "dbml.write", "versions.write", "boards.presentation.write",
            }
        now = datetime.now(timezone.utc)
        if not token.last_used_at or _aware(token.last_used_at) <= now - timedelta(minutes=1):
            token.last_used_at = now
            await session.commit()
        return MCPAuthContext(
            project_id=project.id,
            project_name=project.name,
            token_id=token.id,
            user_id=user.id,
            role=role,
            can_write=bool(capabilities & {
                "objects.propose", "canvas.propose", "boards.propose", "roadmaps.propose",
                "documents.propose", "architecture.propose", "bpmn.propose",
                "dbml.propose", "versions.propose", "objects.write",
                "canvas.write", "boards.write", "roadmaps.write", "documents.write",
                "architecture.write",
                "bpmn.write", "dbml.write", "versions.write", "boards.presentation.write",
            }),
            direct_apply=bool(capabilities & {
                "objects.write", "canvas.write", "boards.write", "roadmaps.write",
                "documents.write", "architecture.write", "bpmn.write", "versions.write",
                "dbml.write", "boards.presentation.write",
            }),
            capabilities=frozenset(capabilities),
        )


def _mcp_instructions(context: MCPAuthContext) -> str:
    access_text = "privileged direct-write" if context.direct_apply else "reviewable proposal" if context.can_write else "read-only"
    parts = [f"You have {access_text} access to the '{context.project_name}' project."]
    if "project.read" in context.capabilities:
        parts.append("Use get_project_context only when you need compact project discovery.")
    if "boards.read" in context.capabilities:
        parts.append(
            "For visual work, read the revision with get_board_snapshot, retrieve any concise board explanation with get_board_guide, "
            "call render_board_preview, inspect the returned image and "
            "inspect_board_layout findings, correct content only with authorised tools present in this registry, render again, and "
            "call export_board only after the visual checks pass. Use get_board_export_status for a queued export. Canonical model "
            "objects represent real architecture entities; their board nodes are placements of those objects. Decorative canvas "
            "nodes are only for headings, boundaries, and annotations. Rendering and export never mutate project content or create a project version."
        )
        parts.append("Use list_content_links to inspect board, process, and web links attached to any canvas or BPMN element.")
    if "objects.read" in context.capabilities:
        parts.append("Use list_model_objects to find existing canonical model objects before proposing duplicates.")
    if {"boards.read", "objects.read"} & context.capabilities:
        parts.append(
            "Use read_project_folders before folder changes, then pass its exact state SHA-256 to the available "
            "organize_board_folders or organize_item_folders tool."
        )
    object_capability = "objects.write" if "objects.write" in context.capabilities else "objects.propose"
    if object_capability in context.capabilities:
        parts.append(
            "Use create_model_object and update_model_object for canonical entities, place_model_object for placements, "
            "and promote_canvas_node_to_model_object only for an explicit annotation migration."
        )
    canvas_capability = "canvas.write" if "canvas.write" in context.capabilities else "canvas.propose"
    if canvas_capability in context.capabilities:
        parts.append(
            "Use create_canvas_annotation for canvas-only content and connect_model_objects only between real placements. "
            "create_canvas_node and connect_nodes are deprecated visual-only aliases."
        )
        if canvas_capability == "canvas.write":
            parts.append("Use upsert_content_link and delete_content_link to maintain attached links.")
    if "boards.presentation.write" in context.capabilities:
        parts.append("Use apply_board_presentation_patch only for ordinary annotations, named layers, and the saved board camera; DBML and BPMN semantics have specialist tools.")
    if "roadmaps.read" in context.capabilities:
        parts.append("Use read_managed_roadmap with the smallest suitable view for existing managed roadmaps.")
    roadmap_capability = "roadmaps.write" if "roadmaps.write" in context.capabilities else "roadmaps.propose"
    if roadmap_capability in context.capabilities:
        parts.append("Use apply_managed_roadmap_patch with returned ETags; reserve replace_managed_roadmap for bootstrap or recovery.")
    if "architecture.read" in context.capabilities:
        parts.append("Use read_managed_architecture_board for bounded, lossless architecture diagrams.")
    architecture_capability = "architecture.write" if "architecture.write" in context.capabilities else "architecture.propose"
    if architecture_capability in context.capabilities:
        parts.append("Use sync_managed_architecture_board for architecture diagrams; it never imitates BPMN. Model every visible badge as an attached canvas node with parentRelation=visual_attachment, attachmentRole=badge, and badge metadata; do not paint a badge into its parent payload.")
    if "bpmn.read" in context.capabilities:
        parts.append(
            "Use preview_canonical_bpmn_import to validate a new BPMN 2.0 process. "
            "Use preview_canonical_bpmn_relocation only to plan identity-preserving moves of existing canonical processes between boards; its final-state collision check supports swaps and blocks stacked destinations."
        )
    bpmn_capability = "bpmn.write" if "bpmn.write" in context.capabilities else "bpmn.propose"
    if bpmn_capability in context.capabilities:
        parts.append(
            "Use import_canonical_bpmn only after import preview to create a new process on a new or existing board. "
            "Use relocate_canonical_bpmn with an inspected, collision-free relocation plan digest to move an existing process without changing its identity. "
            "Use revise_canonical_bpmn only to publish changed process semantics; importing, relocating, and revising are different operations. "
            "Use adopt_canonical_bpmn once on an editor-created process so later successors are revision-checked."
        )
    if "dbml.read" in context.capabilities:
        parts.append("Use preview_canonical_dbml_schema before creating or updating a canonical DBML database.")
    dbml_capability = "dbml.write" if "dbml.write" in context.capabilities else "dbml.propose"
    if dbml_capability in context.capabilities:
        parts.append("Use create_canonical_dbml_database or update_canonical_dbml_database for governed DBML changes.")
    if "versions.read" in context.capabilities:
        parts.append("Use read_project_version_candidate to inspect an exact-label immutable version candidate.")
    version_capability = "versions.write" if "versions.write" in context.capabilities else "versions.propose"
    if version_capability in context.capabilities:
        parts.append("Use create_project_version_candidate only when version creation is explicitly required; export never calls it.")
    if context.can_write:
        parts.append("Every mutation requires a stable idempotency_key; proposal-mode calls do not change content until approved.")
    return " ".join(parts)


def build_mcp_app(context: MCPAuthContext) -> FastMCP:
    mcp = FastMCP(
        name=f"Project Canvas — {context.project_name}",
        instructions=_mcp_instructions(context),
        stateless_http=True,
        # The production reverse proxy presents the trusted internal host
        # without a port. FastMCP's localhost default accepts only :* hosts.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["localhost", "localhost:*", "127.0.0.1:*", "[::1]:*", *settings.allowed_host_list],
            allowed_origins=[settings.api_public_origin, settings.frontend_origin,
                             "http://localhost:*", "http://127.0.0.1:*"],
        ),
    )

    if "project.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def get_project_context() -> CallToolResult:
            """Get compact project, board, count, and managed-roadmap discovery context."""
            payload = await get_project_context_content(context.project_id, context.user_id)
            return _compact_result(
                payload,
                f"Project context: {payload['counts']['boards']} boards, "
                f"{payload['counts']['managedRoadmaps']} managed roadmaps.",
            )

        @mcp.tool(annotations=READ_ONLY)
        async def get_definition_role_catalogue() -> CallToolResult:
            """Read exact current Role Manager projection revisions for lane drift checks."""
            payload = await get_definition_role_catalogue_content(
                context.project_id,
                context.user_id,
            )
            return _compact_result(
                payload,
                f"Role definition revisions: {payload['count']} current items.",
            )

    if "objects.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def list_model_objects(
            query: str = "",
            object_type: str | None = None,
            cursor: int = 0,
            limit: int = 50,
            detail: str = "summary",
        ) -> CallToolResult:
            """Search a bounded page of canonical semantic objects."""
            payload = await list_model_objects_content(
                context.project_id,
                query=query,
                object_type=object_type,
                cursor=cursor,
                limit=limit,
                detail=detail,
                user_id=context.user_id,
            )
            return _compact_result(
                payload,
                f"Model objects: returned {len(payload['items'])} of {payload['total']}.",
            )

    if {"boards.read", "objects.read"} & context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def read_project_folders(
            surface: Literal["boards", "items"],
            cursor: int = 0,
            limit: int = 100,
        ) -> dict[str, Any]:
            """Read the native board or item folder tree, assignments, and exact change-detection hash."""
            required_capability = "boards.read" if surface == "boards" else "objects.read"
            if required_capability not in context.capabilities:
                raise ValueError(f"{required_capability} capability is required for this surface")
            return await read_project_folders_content(
                context.project_id,
                context.user_id,
                surface=surface,
                cursor=cursor,
                limit=limit,
            )

    if "boards.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def get_board_snapshot(board_id: str) -> dict[str, Any]:
            """Get a board's current nodes, edges, and the model objects used by them."""
            return await get_board_snapshot_content(context.project_id, board_id, context.user_id)

        @mcp.tool(annotations=READ_ONLY)
        async def get_board_guide(
            board_id: str,
            query: str = "",
            include_full: bool = False,
        ) -> dict[str, Any]:
            """Read a board guide summary and bounded matched sections; request the full guide explicitly."""
            return await read_board_guide_content(
                context.project_id,
                board_id,
                context.user_id,
                query=query,
                include_full=include_full,
            )

        @mcp.tool(annotations=READ_ONLY)
        async def list_content_links(board_id: str, node_id: str) -> dict[str, Any]:
            """List visible board, process, and web links attached to one canvas or BPMN element."""
            return await list_content_links_content(
                context.project_id, board_id, node_id, context.user_id,
            )

        @mcp.tool(annotations=READ_ONLY)
        async def get_model_object_relationships(
            model_object_id: str,
            board_id: str | None = None,
            scope: str = "project",
            depth: int = 1,
        ) -> dict[str, Any]:
            """Traverse labelled, directional and parent-child relationships for one model object."""
            return await get_model_object_relationships_content(
                context.project_id,
                model_object_id,
                board_id=board_id,
                scope=scope,
                depth=depth,
                user_id=context.user_id,
            )

        @mcp.tool(annotations=READ_ONLY)
        async def get_board_export_capabilities(board_id: str) -> CallToolResult:
            """Read board-specific server export formats, scopes, metadata options, and safety limits."""
            try:
                snapshot = await get_board_snapshot_content(context.project_id, board_id, context.user_id)
                payload = export_capabilities(board_id, int(snapshot["board"]["revision"]))
                return _compact_result(payload, f"Board {board_id} supports {len(payload['formats'])} export formats.")
            except BoardExportError as error:
                return _export_error(error)

        @mcp.tool(annotations=READ_ONLY)
        async def render_board_preview(
            board_id: str,
            expected_board_revision: int,
            scope: str = "full_canvas",
            selection_node_ids: list[str] | None = None,
            theme: str = "light",
            max_dimension_px: int = 2048,
            include_hidden_layers: bool = False,
            background_color: str | None = None,
        ) -> CallToolResult:
            """Render an inline PNG for the read → preview → inspect → correct → re-render → export workflow.

            This is read-only. It returns the exact rendered board revision and never saves preferences,
            changes the board, or creates a project version. Real architecture entities should remain
            canonical model objects; canvas-only nodes are for headings, boundaries, and annotations.
            """
            try:
                snapshot = await get_board_snapshot_content(context.project_id, board_id, context.user_id)
                revision = validate_revision(snapshot, expected_board_revision)
                settings = normalize_settings(
                    scope=scope, selection_node_ids=selection_node_ids, theme=theme,
                    max_dimension_px=max_dimension_px, include_hidden_layers=include_hidden_layers,
                    background_color=background_color, resolution=1,
                )
                artifact = await asyncio.to_thread(render_preview, snapshot, settings)
                payload = {
                    "boardId": board_id, "renderedBoardRevision": revision,
                    "width": artifact.width, "height": artifact.height,
                    "mimeType": artifact.mime_type, "byteSize": len(artifact.data),
                    "sha256": artifact.sha256, "rendererVersion": export_capabilities(board_id, revision)["rendererVersion"],
                    "warnings": list(artifact.warnings),
                }
                return CallToolResult(
                    content=[
                        TextContent(type="text", text=f"Rendered board {board_id} revision {revision} as a {artifact.width}×{artifact.height} PNG preview."),
                        ImageContent(type="image", data=base64.b64encode(artifact.data).decode(), mimeType=artifact.mime_type),
                    ],
                    structuredContent=payload,
                    isError=False,
                )
            except BoardExportError as error:
                return _export_error(error)

        @mcp.tool(annotations=READ_ONLY)
        async def inspect_board_layout(
            board_id: str,
            expected_board_revision: int,
            scope: str = "full_canvas",
            selection_node_ids: list[str] | None = None,
            theme: str = "light",
            include_hidden_layers: bool = False,
            severity_threshold: str = "info",
        ) -> CallToolResult:
            """Inspect the same deterministic render geometry for overlap, clipping, contrast, routing, and labelling defects.

            Review these machine-readable findings together with render_board_preview, correct canonical
            model objects and their placements using authorised tools, and render again before export_board.
            """
            try:
                snapshot = await get_board_snapshot_content(context.project_id, board_id, context.user_id)
                validate_revision(snapshot, expected_board_revision)
                settings = normalize_settings(
                    scope=scope, selection_node_ids=selection_node_ids, theme=theme,
                    include_hidden_layers=include_hidden_layers, max_dimension_px=2048,
                )
                payload = await asyncio.to_thread(inspect_layout, snapshot, settings, severity_threshold)
                return _compact_result(
                    payload,
                    f"Layout inspection found {payload['counts']['findings']} findings on board revision {payload['renderedBoardRevision']}.",
                )
            except BoardExportError as error:
                return _export_error(error)

        @mcp.tool(annotations=WRITE)
        async def export_board(
            board_id: str,
            expected_board_revision: int,
            format: str,
            scope: str,
            idempotency_key: str,
            selection_node_ids: list[str] | None = None,
            theme: str = "light",
            max_dimension_px: int = 4096,
            include_hidden_layers: bool = False,
            background_color: str | None = None,
            resolution: int = 2,
            transparent_background: bool = False,
            page_size: str = "a4",
            orientation: str = "landscape",
            pdf_layout: str = "fit",
            document_title: str | None = None,
            author: str | None = None,
            header_left: str | None = None,
            header_centre: str | None = None,
            header_right: str | None = None,
            footer_left: str | None = None,
            footer_centre: str | None = None,
            footer_right: str | None = None,
            filename: str | None = None,
        ) -> CallToolResult:
            """Create a temporary deterministic export only after preview and layout inspection pass.

            The idempotency key binds to board revision and settings. Exporting is read-only with respect
            to project content: it never saves UI preferences, increments revision, changes Timeline, or
            creates a project version. Large jobs can be queued for get_board_export_status.
            """
            try:
                snapshot = await get_board_snapshot_content(context.project_id, board_id, context.user_id)
                revision = validate_revision(snapshot, expected_board_revision)
                settings = normalize_settings(
                    format=format, scope=scope, selection_node_ids=selection_node_ids, theme=theme,
                    max_dimension_px=max_dimension_px, include_hidden_layers=include_hidden_layers,
                    background_color=background_color, resolution=resolution,
                    transparent_background=transparent_background, page_size=page_size,
                    orientation=orientation, pdf_layout=pdf_layout, document_title=document_title,
                    author=author, header_left=header_left, header_centre=header_centre,
                    header_right=header_right, footer_left=footer_left,
                    footer_centre=footer_centre, footer_right=footer_right, filename=filename,
                )
                inspection = await asyncio.to_thread(inspect_layout, snapshot, settings, "error")
                semantic_codes = {
                    "canvas_node_masquerading_as_item",
                    "model_object_id_on_canvas_annotation",
                    "semantic_relationship_uses_canvas_endpoint",
                    "context_menu_semantics_mismatch",
                }
                semantic_findings = [
                    finding for finding in inspection["findings"]
                    if finding.get("findingCode") in semantic_codes
                ]
                if semantic_findings:
                    raise BoardExportError(
                        "semantic_validation_failed",
                        "Clean architecture export is blocked by invalid canvas/model semantics",
                        findings=semantic_findings,
                    )
                digest = canonical_request_digest(board_id, revision, settings)
                record, created = await board_export_store.reserve(
                    project_id=context.project_id, token_id=context.token_id,
                    board_id=board_id, board_revision=revision, request_sha256=digest,
                    idempotency_key=idempotency_key, format=format,
                    snapshot=snapshot, settings=settings,
                )
                if created:
                    if export_requires_async(snapshot):
                        await _audit_export_request(context, record)
                        asyncio.create_task(_render_queued_export(context, record, snapshot, settings))
                    else:
                        await board_export_store.render(record, snapshot, settings)
                        await _audit_export_request(context, record)
                return _export_record_result(record)
            except BoardExportError as error:
                return _export_error(error)

        @mcp.tool(annotations=READ_ONLY)
        async def get_board_export_status(export_id: str) -> CallToolResult:
            """Get queued, rendering, complete, failed, or expired status and the completed resource link."""
            try:
                record = await board_export_store.get(
                    export_id, project_id=context.project_id, token_id=context.token_id,
                )
                if record.status == "queued":
                    snapshot, settings = await board_export_store.load_render_input(
                        export_id, project_id=context.project_id, token_id=context.token_id,
                    )
                    if await board_export_store.render(record, snapshot, settings):
                        await _audit_export_request(context, record)
                    record = await board_export_store.get(
                        export_id, project_id=context.project_id, token_id=context.token_id,
                    )
                return _export_record_result(record)
            except BoardExportError as error:
                return _export_error(error)

    if "proposals.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def list_change_proposals(status: str = "pending") -> list[dict[str, Any]]:
            """List this project's governed MCP change proposals, optionally filtered by status."""
            return await list_change_proposals_content(context.project_id, status=status or None)

    if "documents.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def search_project_documents(query: str = "", model_object_id: str | None = None) -> list[dict[str, Any]]:
            """Search project and element documentation, returning bounded Markdown content."""
            return await search_project_documents_content(
                context.project_id, query, model_object_id, context.user_id,
            )

    if "roadmaps.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def read_managed_roadmap(
            roadmap_key: str,
            view: str = "summary",
            task_keys: list[str] | None = None,
            task_statuses: list[str] | None = None,
            cursor: int = 0,
            limit: int = 50,
            include_deliverables: bool = False,
            include_dependencies: bool = False,
            max_nodes: int = 100,
            max_edges: int = 200,
            max_tasks: int = 200,
            max_dependencies: int = 400,
            max_deliverables: int = 4_000,
            document_char_limit: int = 12_000,
            include_sync_spec: bool = False,
        ) -> CallToolResult:
            """Read a compact roadmap view; select only the entities needed for the next patch."""
            legacy_bounds = (
                max_nodes != 100 or max_edges != 200 or max_tasks != 200
                or max_dependencies != 400 or max_deliverables != 4_000
                or document_char_limit != 12_000
            )
            raw = await read_managed_roadmap_content(
                context.project_id,
                roadmap_key,
                max_nodes=max_nodes if legacy_bounds else 100,
                max_edges=max_edges if legacy_bounds else 200,
                max_tasks=max_tasks if legacy_bounds else 200,
                max_dependencies=max_dependencies if legacy_bounds else 400,
                max_deliverables=max_deliverables if legacy_bounds else 4_000,
                document_char_limit=(
                    document_char_limit if legacy_bounds else 30_000
                ),
                include_sync_spec=(include_sync_spec or not legacy_bounds),
            )
            if legacy_bounds or include_sync_spec:
                payload = raw
                if isinstance(raw.get("syncSpec"), dict):
                    payload["etags"] = roadmap_etags(raw["syncSpec"])
            else:
                payload = _compact_roadmap_view(
                    raw,
                    view=view,
                    task_keys=task_keys,
                    task_statuses=task_statuses,
                    cursor=cursor,
                    limit=limit,
                    include_deliverables=include_deliverables,
                    include_dependencies=include_dependencies,
                )
            summary = (
                f"Managed roadmap {roadmap_key} was not found."
                if not payload.get("found") else
                f"Managed roadmap {roadmap_key}: {payload.get('timeline', {}).get('counts', {}).get('tasks', payload.get('timeline', {}).get('totalTasks', 0))} tasks."
            )
            return _compact_result(payload, summary)

    if "architecture.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def read_managed_architecture_board(
            architecture_key: str,
            max_nodes: int = 100,
            max_edges: int = 200,
            document_char_limit: int = 12_000,
            include_sync_spec: bool = False,
        ) -> dict[str, Any]:
            """Read a bounded architecture board; opt into a complete sync-ready specification."""
            return await read_managed_architecture_board_content(
                context.project_id,
                architecture_key,
                max_nodes=max_nodes,
                max_edges=max_edges,
                document_char_limit=document_char_limit,
                include_sync_spec=include_sync_spec,
            )

    if "bpmn.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def preview_canonical_bpmn_import(
            xml: str,
            process_xml_id: str | None = None,
            diagram_xml_id: str | None = None,
            view_token: str | None = None,
            max_findings: int = 20,
            max_views: int = 16,
            catalog_definition_id: str | None = None,
        ) -> dict[str, Any]:
            """Validate bounded BPMN 2.0 XML and return hashes, view tokens, and bounded findings.

            Pass catalog_definition_id (a BPMN definition UUID in this project) to validate
            bpmn:import declarations, such as call activities to child processes, against that
            definition's stored offline import catalog. Read-only; catalog content cannot be supplied.
            """
            return await preview_canonical_bpmn_import_content(
                context.project_id,
                xml,
                user_id=context.user_id,
                catalog_definition_id=catalog_definition_id,
                process_xml_id=process_xml_id,
                diagram_xml_id=diagram_xml_id,
                view_token=view_token,
                max_findings=max_findings,
                max_views=max_views,
            )

        @mcp.tool(annotations=READ_ONLY)
        async def preview_canonical_bpmn_relocation(
            moves: list[dict[str, Any]],
        ) -> dict[str, Any]:
            """Preview 1-20 revision-checked, identity-preserving canonical BPMN board moves."""
            return await preview_canonical_bpmn_relocation_content(
                context.project_id,
                context.user_id,
                moves,
            )

    if "dbml.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def audit_shared_table_structures() -> dict[str, Any]:
            """Read deterministic shared-table construction, drift, roles, and checked revisions."""
            from .routers.table_contracts import read_audit
            async with SessionLocal() as session:
                user = await session.get(User, context.user_id)
                return await read_audit(context.project_id, session, user)

        @mcp.tool(annotations=READ_ONLY)
        async def preview_canonical_dbml_schema(
            schema: dict[str, Any],
            examples: dict[str, Any] | None = None,
            version: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Validate semantic DBML, native example rows, and optional version documentation."""
            return await asyncio.to_thread(
                preview_canonical_dbml_schema_content, schema, examples, version
            )

        @mcp.tool(annotations=READ_ONLY)
        async def read_canonical_dbml_database(database_model_object_id: str) -> dict[str, Any]:
            """Read the latest canonical DBML and exact revisions for one project database."""
            return await read_canonical_dbml_database_content(
                context.project_id, UUID(database_model_object_id)
            )

        @mcp.tool(annotations=READ_ONLY)
        async def list_dbml_table_governance(
            database_model_object_id: str,
            cursor: int = 0,
            limit: int = 50,
            data_category: str | None = None,
            system_of_record: str | None = None,
            cell_placement: str | None = None,
            synchronization_to_others: str | None = None,
            classification: str | None = None,
        ) -> dict[str, Any]:
            """List and filter paginated table governance from the latest immutable DBML version."""
            return await list_dbml_table_governance_content(
                context.project_id,
                UUID(database_model_object_id),
                cursor=cursor,
                limit=limit,
                data_category=data_category,
                system_of_record=system_of_record,
                cell_placement=cell_placement,
                synchronization_to_others=synchronization_to_others,
                classification=classification,
            )

    if "versions.read" in context.capabilities:
        @mcp.tool(annotations=READ_ONLY)
        async def read_project_version_candidate(label: str) -> dict[str, Any]:
            """Read bounded evidence for one exact-label immutable version candidate."""
            return await read_project_version_candidate_content(context.project_id, label)

    if {"versions.read", "bpmn.read"}.issubset(context.capabilities):
        @mcp.tool(annotations=READ_ONLY)
        async def read_project_version_bpmn(
            project_version_id: str, board_id: str, definition_id: str,
        ) -> dict[str, Any]:
            """Read exact immutable BPMN bytes and board/diagram provenance; grants no execution authority."""
            return await read_project_version_bpmn_content(
                context.project_id, context.user_id, project_version_id, board_id, definition_id,
            )

    document_capability = (
        "documents.write" if "documents.write" in context.capabilities else "documents.propose"
    )
    if document_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def upsert_project_document(
            external_key: str,
            title: str,
            markdown: str,
            idempotency_key: str,
            expected_content_sha256: str | None = None,
            model_object_id: str | None = None,
        ) -> dict[str, Any]:
            """Propose or upsert one keyed document using a fail-closed expected content hash."""
            payload = validate_project_document_payload({
                "external_key": external_key,
                "title": title,
                "markdown": markdown,
                "expected_content_sha256": expected_content_sha256,
                "model_object_id": model_object_id,
            })
            if document_capability != "documents.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="upsert_project_document",
                    summary=f"Upsert project document: {title}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await upsert_project_document_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=payload,
                idempotency_key=idempotency_key,
            )

    if "project.read" in context.capabilities:
        @mcp.resource(
            "project-canvas://project/context",
            name="Project context",
            description="Compact project metadata, board summaries, counts, and managed-roadmap index as JSON.",
            mime_type="application/json",
        )
        async def project_context_resource() -> str:
            return json.dumps(await get_project_context_content(context.project_id, context.user_id))

    if "boards.read" in context.capabilities:
        @mcp.resource(
            "project-canvas://boards/{board_id}",
            name="Board snapshot",
            description="A board's nodes, labelled edges, and referenced model objects as JSON.",
            mime_type="application/json",
        )
        async def board_snapshot_resource(board_id: str) -> str:
            return json.dumps(await get_board_snapshot_content(context.project_id, board_id, context.user_id))

        @mcp.resource(
            "project-canvas://exports/{export_id}",
            name="Temporary board export",
            description="A short-lived, project-token-scoped export artifact. Read get_board_export_status before fetching.",
            mime_type="application/octet-stream",
        )
        async def board_export_resource(export_id: str) -> bytes:
            record = await board_export_store.get(
                export_id, project_id=context.project_id, token_id=context.token_id,
            )
            if record.status != "complete" or not record.artifact:
                raise ValueError(f"Export is {record.status}; no artifact is available")
            return record.artifact.data

    object_capability = "objects.write" if "objects.write" in context.capabilities else "objects.propose"
    if object_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def create_model_object(
            name: str,
            idempotency_key: str,
            object_type: str = "item",
            metadata: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Create one canonical semantic project object, independent of any canvas placement."""
            payload = {"name": name, "object_type": object_type, "metadata": metadata}
            if object_capability != "objects.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="create_model_object", summary=f"Create model object: {name}",
                    payload=payload, idempotency_key=idempotency_key,
                )
            return await create_semantic_object(
                context.project_id, context.user_id, context.token_id,
                **payload, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def update_model_object(
            model_object_id: str,
            idempotency_key: str,
            name: str | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Update one canonical model object without changing any placement semantics."""
            payload = {"model_object_id": model_object_id, "name": name, "metadata": metadata}
            if object_capability != "objects.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="update_model_object", summary=f"Update model object {model_object_id}",
                    payload=payload, idempotency_key=idempotency_key,
                )
            return await update_semantic_object(
                context.project_id, context.user_id, context.token_id,
                **payload, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def place_model_object(
            board_id: str,
            model_object_id: str,
            x: float,
            y: float,
            idempotency_key: str,
            width: float = 150,
            height: float = 100,
            label: str | None = None,
            style: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Place another visual reference to an existing canonical object on a board."""
            payload = {
                "board_id": board_id, "model_object_id": model_object_id, "x": x, "y": y,
                "width": width, "height": height, "label": label, "style": style,
            }
            if object_capability != "objects.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="place_model_object", summary=f"Place model object on board {board_id}",
                    payload=payload, idempotency_key=idempotency_key,
                )
            return await place_semantic_object(
                context.project_id, context.user_id, context.token_id,
                **payload, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def organize_item_folders(
            folders: list[dict[str, Any]],
            assignments: list[dict[str, Any]],
            expected_state_sha256: str,
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Create, rename, nest, reorder, or move existing project items into native item folders."""
            payload = validate_item_folder_payload({
                "folders": folders,
                "assignments": assignments,
                "expected_state_sha256": expected_state_sha256,
            })
            if object_capability != "objects.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="organize_item_folders",
                    summary="Organize project items into folders",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await organize_item_folders_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=payload,
                idempotency_key=idempotency_key,
            )

    canvas_capability = "canvas.write" if "canvas.write" in context.capabilities else "canvas.propose"
    if canvas_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def create_canvas_annotation(
            board_id: str,
            node_type: str,
            label: str,
            x: float,
            y: float,
            idempotency_key: str,
            width: float = 160,
            height: float = 80,
            style: dict[str, Any] | None = None,
            payload: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Create canvas-only content. model_object_id and modelObjectReference are forbidden."""
            if is_visual_group_payload(payload):
                raise ValueError(VISUAL_GROUP_CREATION_DISABLED)
            request = {
                "board_id": board_id, "node_type": node_type, "label": label, "x": x, "y": y,
                "width": width, "height": height, "style": style, "payload": payload,
            }
            if canvas_capability != "canvas.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="create_canvas_annotation", summary=f"Create canvas annotation: {label}",
                    payload=request, idempotency_key=idempotency_key,
                )
            return await create_canvas_node_content(
                context.project_id, context.user_id, context.token_id,
                **request, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def create_canvas_node(
            board_id: str,
            node_type: str,
            label: str,
            x: float,
            y: float,
            idempotency_key: str,
            width: float = 160,
            height: float = 80,
            style: dict[str, Any] | None = None,
            payload: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Deprecated alias for create_canvas_annotation; generic node dictionaries cannot carry identity."""
            if is_visual_group_payload(payload):
                raise ValueError(VISUAL_GROUP_CREATION_DISABLED)
            request = {
                "board_id": board_id, "node_type": node_type, "label": label, "x": x, "y": y,
                "width": width, "height": height, "style": style, "payload": payload,
            }
            if canvas_capability != "canvas.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="create_canvas_node", summary=f"Create {node_type} canvas node: {label}",
                    payload=request, idempotency_key=idempotency_key,
                )
            return await create_canvas_node_content(
                context.project_id, context.user_id, context.token_id,
                **request, idempotency_key=idempotency_key,
            )

        if canvas_capability == "canvas.write":
            @mcp.tool(annotations=WRITE)
            async def upsert_content_link(
                board_id: str,
                node_id: str,
                link: dict[str, Any],
                expected_board_revision: int,
                idempotency_key: str,
            ) -> dict[str, Any]:
                """Create or replace one board, process, or HTTP(S) link on a canvas or BPMN element."""
                return await upsert_content_link_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    board_id=board_id,
                    node_id=node_id,
                    link=link,
                    expected_board_revision=expected_board_revision,
                    idempotency_key=idempotency_key,
                )

            @mcp.tool(annotations=WRITE)
            async def delete_content_link(
                board_id: str,
                node_id: str,
                link_id: str,
                expected_board_revision: int,
                idempotency_key: str,
            ) -> dict[str, Any]:
                """Delete one attached content link from a canvas or BPMN element."""
                return await delete_content_link_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    board_id=board_id,
                    node_id=node_id,
                    link_id=link_id,
                    expected_board_revision=expected_board_revision,
                    idempotency_key=idempotency_key,
                )

        @mcp.tool(annotations=WRITE)
        async def connect_nodes(
            board_id: str,
            source_node_id: str,
            target_node_id: str,
            idempotency_key: str,
            label: str = "",
            directed: bool = True,
            routing: str = "smoothstep",
            style: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Connect two board nodes with an optionally directed, easily editable labelled edge."""
            payload = {
                "board_id": board_id, "source_node_id": source_node_id, "target_node_id": target_node_id,
                "label": label, "directed": directed, "routing": routing, "style": style,
            }
            if canvas_capability != "canvas.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="connect_nodes", summary=f"Connect two nodes on board {board_id}",
                    payload=payload, idempotency_key=idempotency_key,
                )
            return await connect_nodes_content(
                context.project_id, context.user_id, context.token_id,
                **payload, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def connect_model_objects(
            board_id: str,
            source_node_id: str,
            target_node_id: str,
            idempotency_key: str,
            label: str = "",
            directed: bool = True,
            routing: str = "smoothstep",
            style: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Create a semantic relationship between two real model-object placements."""
            payload = {
                "board_id": board_id, "source_node_id": source_node_id, "target_node_id": target_node_id,
                "label": label, "directed": directed, "routing": routing, "style": style,
            }
            if canvas_capability != "canvas.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="connect_model_objects", summary=f"Connect model objects on board {board_id}",
                    payload=payload, idempotency_key=idempotency_key,
                )
            return await connect_model_objects_content(
                context.project_id, context.user_id, context.token_id,
                **payload, idempotency_key=idempotency_key,
            )

        if object_capability in context.capabilities:
            @mcp.tool(annotations=WRITE)
            async def promote_canvas_node_to_model_object(
                board_id: str,
                node_id: str,
                idempotency_key: str,
                name: str | None = None,
                object_type: str = "item",
            ) -> dict[str, Any]:
                """Explicitly convert a canvas annotation or legacy hybrid into a reusable placement."""
                payload = {
                    "board_id": board_id, "node_id": node_id,
                    "name": name, "object_type": object_type,
                }
                if canvas_capability != "canvas.write" or object_capability != "objects.write":
                    return await create_change_proposal(
                        context.project_id, context.user_id, context.token_id,
                        operation="promote_canvas_node_to_model_object",
                        summary=f"Promote canvas node {node_id}", payload=payload,
                        idempotency_key=idempotency_key,
                    )
                return await promote_canvas_node_content(
                    context.project_id, context.user_id, context.token_id,
                    **payload, idempotency_key=idempotency_key,
                )

    if "boards.presentation.write" in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def apply_board_presentation_patch(
            board_id: str,
            expected_board_revision: int,
            operations: list[dict[str, Any]],
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Atomically edit a board name, ordinary annotations, named layers, or the saved camera."""
            return await apply_board_presentation_patch_content(
                context.project_id, context.user_id, context.token_id,
                board_id=board_id,
                expected_board_revision=expected_board_revision,
                operations=operations,
                idempotency_key=idempotency_key,
            )

    board_capability = "boards.write" if "boards.write" in context.capabilities else "boards.propose"
    if board_capability in context.capabilities and ROLE_LEVEL[context.role] >= ROLE_LEVEL["administrator"]:
        @mcp.tool(annotations=WRITE)
        async def create_board(name: str, idempotency_key: str) -> dict[str, Any]:
            """Create another canvas/board in this project."""
            if board_capability != "boards.write":
                return await create_change_proposal(
                    context.project_id, context.user_id, context.token_id,
                    operation="create_board", summary=f"Create board: {name}",
                    payload={"name": name}, idempotency_key=idempotency_key,
                )
            return await create_board_content(
                context.project_id, context.user_id, context.token_id,
                name=name, idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def organize_board_folders(
            folders: list[dict[str, Any]],
            assignments: list[dict[str, Any]],
            expected_state_sha256: str,
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Create, rename, nest, reorder, or move existing boards into native board folders."""
            payload = validate_board_folder_payload({
                "folders": folders,
                "assignments": assignments,
                "expected_state_sha256": expected_state_sha256,
            })
            if board_capability != "boards.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="organize_board_folders",
                    summary="Organize project boards into folders",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await organize_board_folders_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=payload,
                idempotency_key=idempotency_key,
            )

    roadmap_capability = (
        "roadmaps.write" if "roadmaps.write" in context.capabilities else "roadmaps.propose"
    )
    if roadmap_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def replace_managed_roadmap(
            board_id: str,
            roadmap_key: str,
            title: str,
            document_markdown: str,
            diagram_nodes: list[dict[str, Any]],
            diagram_edges: list[dict[str, Any]],
            timeline: dict[str, Any],
            expected_board_revision: int,
            idempotency_key: str,
            expected_timeline_revision: int | None = None,
        ) -> CallToolResult:
            """Bootstrap or fully replace a roadmap; use patches for ordinary edits."""
            payload = validate_roadmap_payload({
                "board_id": board_id,
                "roadmap_key": roadmap_key,
                "title": title,
                "document_markdown": document_markdown,
                "diagram_nodes": diagram_nodes,
                "diagram_edges": diagram_edges,
                "timeline": timeline,
                "expected_board_revision": expected_board_revision,
                "expected_timeline_revision": expected_timeline_revision,
            })
            if roadmap_capability != "roadmaps.write":
                result = await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="sync_managed_roadmap",
                    summary=f"Sync managed roadmap: {title}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            else:
                result = await sync_managed_roadmap_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return _compact_result(
                result,
                f"Full roadmap replacement prepared for {roadmap_key}.",
            )

        @mcp.tool(annotations=WRITE)
        async def apply_managed_roadmap_patch(
            roadmap_key: str,
            operations: list[RoadmapPatchOperationInput],
            idempotency_key: str,
        ) -> CallToolResult:
            """Atomically edit selected roadmap entities using entity and collection ETags."""
            payload = validate_roadmap_patch_payload({
                "roadmap_key": roadmap_key,
                "operations": [item.model_dump(exclude_none=True) for item in operations],
            })
            if roadmap_capability != "roadmaps.write":
                result = await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="apply_managed_roadmap_patch",
                    summary=f"Patch managed roadmap: {roadmap_key}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
                return _compact_result(
                    result,
                    f"Roadmap patch proposal prepared for {roadmap_key}.",
                )
            try:
                result = await patch_managed_roadmap_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            except RoadmapPatchConflict as error:
                record_mcp_conflict("apply_managed_roadmap_patch")
                conflict = {
                    "code": "etag_conflict",
                    "roadmapKey": roadmap_key,
                    "conflicts": error.conflicts,
                }
                return _compact_result(
                    conflict,
                    f"Roadmap patch conflict for {roadmap_key}; reread only the named targets.",
                    is_error=True,
                )
            return _compact_result(
                result,
                f"Applied {len(operations)} roadmap operations to {roadmap_key}.",
            )

    architecture_capability = (
        "architecture.write"
        if "architecture.write" in context.capabilities
        else "architecture.propose"
    )
    if architecture_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def sync_managed_architecture_board(
            architecture_key: str,
            board_name: str,
            document_title: str,
            document_markdown: str,
            nodes: list[dict[str, Any]],
            edges: list[dict[str, Any]],
            idempotency_key: str,
            expected_board_revision: int | None = None,
            expected_spec_sha256: str | None = None,
        ) -> dict[str, Any]:
            """Atomically reconcile a native architecture board. Badges are attached child nodes, including managed status badges."""
            payload = validate_architecture_payload({
                "architecture_key": architecture_key,
                "board_name": board_name,
                "expected_board_revision": expected_board_revision,
                "expected_spec_sha256": expected_spec_sha256,
                "document_title": document_title,
                "document_markdown": document_markdown,
                "nodes": nodes,
                "edges": edges,
            })
            if architecture_capability != "architecture.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="sync_managed_architecture_board",
                    summary=f"Sync managed architecture board: {board_name}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await sync_managed_architecture_board_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=payload,
                idempotency_key=idempotency_key,
            )

    bpmn_capability = "bpmn.write" if "bpmn.write" in context.capabilities else "bpmn.propose"
    if bpmn_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def import_canonical_bpmn(
            external_key: str,
            board_name: str,
            process_xml_id: str,
            view_token: str,
            xml: str,
            idempotency_key: str,
            diagram_xml_id: str | None = None,
            governance_controls: list[dict[str, Any]] | None = None,
            destination: Literal["new_board", "existing_board"] = "new_board",
            board_id: str | None = None,
            expected_board_revision: int | None = None,
            anchor: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Propose/import a new BPMN process on a new or revision-checked existing board."""
            payload = {
                "external_key": external_key,
                "board_name": board_name,
                "process_xml_id": process_xml_id,
                "diagram_xml_id": diagram_xml_id,
                "view_token": view_token,
                "xml": xml,
                "governance_controls": governance_controls or [],
                "destination": destination,
                "board_id": board_id,
                "expected_board_revision": expected_board_revision,
                "anchor": anchor,
            }
            if bpmn_capability != "bpmn.write":
                payload = await asyncio.to_thread(validate_canonical_bpmn_import_payload, payload)
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="import_canonical_bpmn",
                    summary=f"Import canonical BPMN: {external_key}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                    validation_reports=[payload["validation_summary"]],
                )
            return await import_canonical_bpmn_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=payload,
                idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def relocate_canonical_bpmn(
            moves: list[dict[str, Any]],
            plan_sha256: str,
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Propose/apply a previewed atomic BPMN-only relocation without changing process identity."""
            if bpmn_capability != "bpmn.write":
                payload = await prepare_canonical_bpmn_relocation_content(
                    context.project_id,
                    context.user_id,
                    moves=moves,
                    plan_sha256=plan_sha256,
                )
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="relocate_canonical_bpmn",
                    summary=f"Relocate {len(payload['moves'])} canonical BPMN process"
                    f"{'es' if len(payload['moves']) != 1 else ''}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await relocate_canonical_bpmn_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload={"moves": moves, "plan_sha256": plan_sha256},
                idempotency_key=idempotency_key,
            )

        if bpmn_capability == "bpmn.write":
            @mcp.tool(annotations=WRITE)
            async def set_native_bpmn_edge_route(
                edit: NativeBpmnRouteEdit,
                idempotency_key: str,
            ) -> dict[str, Any]:
                """Edit one native connector, validate normally and verify its immutable source.

                Requires exact board/definition revisions and source digest; refuses
                pending drafts and any change to business meaning or stable IDs.
                This operation is available only with bpmn.write authority.
                """
                return await set_native_bpmn_edge_route_content(
                    context.project_id, context.user_id, context.token_id,
                    payload=edit.model_dump(mode="json"),
                    idempotency_key=idempotency_key,
                )

            @mcp.tool(annotations=WRITE)
            async def adopt_canonical_bpmn(
                external_key: str,
                board_id: str,
                definition_id: str,
                process_xml_id: str,
                expected_definition_revision: int,
                idempotency_key: str,
            ) -> dict[str, Any]:
                """Give one editor-created BPMN process a managed identity without changing its content."""
                return await adopt_canonical_bpmn_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    payload={
                        "external_key": external_key,
                        "board_id": board_id,
                        "definition_id": definition_id,
                        "process_xml_id": process_xml_id,
                        "expected_definition_revision": expected_definition_revision,
                    },
                    idempotency_key=idempotency_key,
                )

            @mcp.tool(annotations=WRITE)
            async def revise_canonical_bpmn(
                external_key: str,
                board_name: str,
                process_xml_id: str,
                view_token: str,
                xml: str,
                expected_definition_revision: int,
                expected_predecessor_semantic_sha256: str,
                successor_version: str,
                idempotency_key: str,
                diagram_xml_id: str | None = None,
            ) -> dict[str, Any]:
                """Publish a revision-checked successor of one managed canonical BPMN process."""
                payload = {
                    "external_key": external_key,
                    "board_name": board_name,
                    "process_xml_id": process_xml_id,
                    "diagram_xml_id": diagram_xml_id,
                    "view_token": view_token,
                    "xml": xml,
                    "expected_definition_revision": expected_definition_revision,
                    "expected_predecessor_semantic_sha256": expected_predecessor_semantic_sha256,
                    "successor_version": successor_version,
                    "governance_controls": [],
                }
                return await revise_canonical_bpmn_content(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    payload=payload,
                    idempotency_key=idempotency_key,
                )

    dbml_capability = "dbml.write" if "dbml.write" in context.capabilities else "dbml.propose"
    if dbml_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def create_canonical_dbml_database(
            board_id: str,
            expected_board_revision: int,
            schema: dict[str, Any],
            idempotency_key: str,
            examples: dict[str, Any] | None = None,
            version: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Propose/create one validated canonical DBML database and its immutable first version."""
            payload = {
                **schema,
                "board_id": board_id,
                "base_revision": expected_board_revision,
            }
            if examples is not None:
                payload["examples"] = examples
            if version is not None:
                payload["version"] = version
            validated = await asyncio.to_thread(validate_dbml_create_payload, payload)
            if dbml_capability != "dbml.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="create_dbml_database",
                    summary=f"Create canonical DBML database: {validated['name']}",
                    payload=validated,
                    idempotency_key=idempotency_key,
                    validation_reports=[
                        await asyncio.to_thread(
                            preview_canonical_dbml_schema_content,
                            {
                                key: value for key, value in validated.items()
                                if key not in {"board_id", "base_revision", "examples", "version"}
                            },
                            validated.get("examples"),
                            validated.get("version"),
                        )
                    ],
                )
            return await create_canonical_dbml_database_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=validated,
                idempotency_key=idempotency_key,
            )

        @mcp.tool(annotations=WRITE)
        async def update_canonical_dbml_database(
            database_node_id: str,
            expected_database_revision: int,
            board_revision: int,
            patch: dict[str, Any],
            idempotency_key: str,
            examples: dict[str, Any] | None = None,
            version: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Propose/update a DBML database using exact board and database revisions."""
            payload = {
                **patch,
                "database_node_id": database_node_id,
                "base_revision": board_revision,
                "expected_revision": expected_database_revision,
            }
            if examples is not None:
                payload["examples"] = examples
            if version is not None:
                payload["version"] = version
            validated = await asyncio.to_thread(validate_dbml_patch_payload, payload)
            if dbml_capability != "dbml.write":
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="apply_dbml_schema_patch",
                    summary=f"Update canonical DBML database {database_node_id}",
                    payload=validated,
                    idempotency_key=idempotency_key,
                )
            return await update_canonical_dbml_database_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload=validated,
                idempotency_key=idempotency_key,
            )

    version_capability = (
        "versions.write" if "versions.write" in context.capabilities else "versions.propose"
    )
    if version_capability in context.capabilities:
        @mcp.tool(annotations=WRITE)
        async def create_project_version_candidate(
            label: str,
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Propose or create one immutable, unreleased exact-label review candidate."""
            if version_capability != "versions.write":
                payload = await prepare_project_version_candidate(context.project_id, label)
                return await create_change_proposal(
                    context.project_id,
                    context.user_id,
                    context.token_id,
                    operation="create_project_version_candidate",
                    summary=f"Create project version candidate: {payload['label']}",
                    payload=payload,
                    idempotency_key=idempotency_key,
                )
            return await create_project_version_candidate_content(
                context.project_id,
                context.user_id,
                context.token_id,
                payload={"label": label},
                idempotency_key=idempotency_key,
            )

    return mcp


class MCPASGIApp:
    """Authenticate project-scoped Streamable HTTP MCP requests and delegate to FastMCP."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[Any, asyncio.Task[Any] | None, asyncio.Event | None]] = {}
        self._lifespan_started: set[str] = set()

    async def close(self) -> None:
        """Gracefully stop all dynamically-created FastMCP session managers."""
        tasks: list[asyncio.Task[Any]] = []
        for _, task, shutdown in self._cache.values():
            if shutdown:
                shutdown.set()
            if task and not task.done():
                tasks.append(task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._cache.clear()
        self._lifespan_started.clear()

    async def _ensure_lifespan(self, key: str, starlette_app: Any) -> None:
        if key in self._lifespan_started:
            return
        startup_complete = asyncio.Event()

        shutdown = asyncio.Event()

        async def run_lifespan() -> None:
            startup_sent = False

            async def receive() -> dict[str, str]:
                nonlocal startup_sent
                if not startup_sent:
                    startup_sent = True
                    return {"type": "lifespan.startup"}
                await shutdown.wait()
                return {"type": "lifespan.shutdown"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] in {"lifespan.startup.complete", "lifespan.startup.failed"}:
                    startup_complete.set()

            try:
                await starlette_app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("MCP inner application lifespan failed")
                startup_complete.set()

        task = asyncio.create_task(run_lifespan())
        try:
            await asyncio.wait_for(startup_complete.wait(), timeout=10)
        except TimeoutError:
            task.cancel()
            raise RuntimeError("MCP server failed to start") from None
        self._cache[key] = (starlette_app, task, shutdown)
        self._lifespan_started.add(key)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await self.close()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            await _send_json(send, 404, {"detail": "Not found"})
            return

        path = str(scope.get("path", ""))
        parts = path.strip("/").split("/")
        if parts and parts[0] == "mcp":
            parts = parts[1:]
        if len(parts) < 2 or parts[-1] != "mcp":
            await _send_json(send, 404, {"detail": "Use /mcp/<project-id>/mcp"})
            return
        try:
            project_id = UUID(parts[0])
        except ValueError:
            await _send_json(send, 404, {"detail": "Project not found"})
            return

        auth_header = next((value.decode() for name, value in scope.get("headers", []) if name.lower() == b"authorization"), None)
        if not auth_header or not auth_header.startswith("Bearer "):
            await _send_json(send, 401, {"detail": "Bearer token required"})
            return
        context = await validate_bearer_token(auth_header.removeprefix("Bearer ").strip())
        if not context or context.project_id != project_id:
            await _send_json(send, 403, {"detail": "Invalid or expired token"})
            return

        request_body, replay_receive = await _buffer_request_body(scope, receive)
        operation_class = _classify_mcp_request(request_body, context)
        metric_tool = _mcp_request_label(request_body)
        metric_started = perf_counter()
        try:
            lease = await mcp_rate_limiter.admit(context.token_id, operation_class)
        except MCPRateLimitExceeded as exc:
            await _send_json(
                send,
                429,
                {
                    "detail": "MCP concurrency limit exceeded" if exc.concurrency else "MCP rate limit exceeded",
                    "operation_class": exc.operation_class,
                    "retry_after": exc.retry_after,
                },
                headers=[(b"retry-after", str(exc.retry_after).encode())],
            )
            observe_mcp(
                metric_tool,
                "rate_limited",
                perf_counter() - metric_started,
                len(request_body),
                0,
            )
            return

        response_bytes = 0
        response_status = 500

        async def observed_send(message: dict[str, Any]) -> None:
            nonlocal response_bytes, response_status
            if message["type"] == "http.response.start":
                response_status = int(message.get("status") or 500)
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body") or b"")
            await send(message)

        try:
            capability_digest = hashlib.sha256("\n".join(sorted(context.capabilities)).encode()).hexdigest()[:16]
            key = f"{context.token_id}:{context.role}:{capability_digest}"
            cached = self._cache.get(key)
            if cached:
                starlette_app = cached[0]
            else:
                starlette_app = build_mcp_app(context).streamable_http_app()
                if len(self._cache) >= 128:
                    old_key = next(iter(self._cache))
                    _, task, shutdown = self._cache.pop(old_key)
                    self._lifespan_started.discard(old_key)
                    if shutdown:
                        shutdown.set()
                    if task and not task.done():
                        await asyncio.gather(task, return_exceptions=True)
                self._cache[key] = (starlette_app, None, None)
            await self._ensure_lifespan(key, starlette_app)
            inner_scope = dict(scope, path="/mcp", root_path="")
            await starlette_app(inner_scope, replay_receive, observed_send)
        finally:
            await lease.release()
            observe_mcp(
                metric_tool,
                f"{response_status // 100}xx",
                perf_counter() - metric_started,
                len(request_body),
                response_bytes,
            )


async def _buffer_request_body(scope: dict[str, Any], receive: Any) -> tuple[bytes, Any]:
    if str(scope.get("method", "GET")).upper() not in {"POST", "PUT", "PATCH"}:
        return b"", receive
    messages: list[dict[str, Any]] = []
    body_parts: list[bytes] = []
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            break
        body_parts.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    index = 0

    async def replay() -> dict[str, Any]:
        nonlocal index
        if index < len(messages):
            message = messages[index]
            index += 1
            return message
        return await receive()

    return b"".join(body_parts), replay


_READ_TOOLS = {
    "get_project_context",
    "get_definition_role_catalogue",
    "list_model_objects",
    "get_board_snapshot",
    "get_model_object_relationships",
    "get_board_export_capabilities",
    "render_board_preview",
    "get_board_export_status",
    "inspect_board_layout",
    "list_change_proposals",
    "search_project_documents",
    "read_managed_roadmap",
    "read_managed_architecture_board",
    "read_project_folders",
    "preview_canonical_bpmn_import", "preview_canonical_bpmn_relocation",
    "preview_canonical_dbml_schema", "read_canonical_dbml_database", "list_dbml_table_governance", "audit_shared_table_structures",
}
_EXPORT_TOOLS = {"export_board"}
_OBJECT_TOOLS = {
    "create_model_object", "update_model_object", "place_model_object",
    "organize_item_folders",
}
_CANVAS_TOOLS = {
    "create_canvas_annotation", "create_canvas_node", "connect_nodes",
    "connect_model_objects", "promote_canvas_node_to_model_object",
}
_BOARD_TOOLS = {"create_board", "organize_board_folders"}
_BOARD_PRESENTATION_TOOLS = {"apply_board_presentation_patch"}
_ROADMAP_TOOLS = {"replace_managed_roadmap", "apply_managed_roadmap_patch"}
_ARCHITECTURE_TOOLS = {"sync_managed_architecture_board"}
_DOCUMENT_WRITE_TOOLS = {"upsert_project_document"}
_DBML_TOOLS = {"create_canonical_dbml_database", "update_canonical_dbml_database"}


def _mcp_request_label(body: bytes) -> str:
    try:
        request = json.loads(body)
    except (TypeError, ValueError):
        return "malformed"
    if not isinstance(request, dict):
        return "malformed"
    if request.get("method") != "tools/call":
        method = str(request.get("method") or "protocol")
        return method if method in {
            "initialize", "tools/list", "resources/read", "resources/list",
            "resources/templates/list", "notifications/initialized",
        } else "protocol"
    params = request.get("params")
    tool_name = params.get("name") if isinstance(params, dict) else None
    known = (
        _READ_TOOLS | _EXPORT_TOOLS | _OBJECT_TOOLS | _CANVAS_TOOLS | _BOARD_TOOLS
        | _BOARD_PRESENTATION_TOOLS
        | _ROADMAP_TOOLS | _ARCHITECTURE_TOOLS | _DOCUMENT_WRITE_TOOLS
        | _DBML_TOOLS
        | {
            "sync_managed_architecture_board", "preview_canonical_bpmn_import",
            "preview_canonical_bpmn_relocation", "import_canonical_bpmn",
            "relocate_canonical_bpmn", "revise_canonical_bpmn", "adopt_canonical_bpmn",
            "create_project_version_candidate",
        }
    )
    return str(tool_name) if tool_name in known else "unknown_tool"


def _classify_mcp_request(body: bytes, context: MCPAuthContext) -> str:
    if not body:
        return "auth"
    try:
        request = json.loads(body)
    except (TypeError, ValueError):
        return "auth"
    if not isinstance(request, dict):
        # MCP does not support JSON-RPC batching; keep malformed batches on the strictest tier.
        return "write"
    method = request.get("method")
    if method in {"resources/read", "resources/list", "resources/templates/list"}:
        return "read"
    if method != "tools/call":
        return "auth"
    params = request.get("params")
    tool_name = params.get("name") if isinstance(params, dict) else None
    if tool_name in _READ_TOOLS:
        return "read"
    if tool_name in _EXPORT_TOOLS:
        return "export"
    if tool_name in _OBJECT_TOOLS:
        return "write" if "objects.write" in context.capabilities else "proposal"
    if tool_name in _CANVAS_TOOLS:
        return "write" if "canvas.write" in context.capabilities else "proposal"
    if tool_name in _BOARD_TOOLS:
        return "write" if "boards.write" in context.capabilities else "proposal"
    if tool_name in _BOARD_PRESENTATION_TOOLS:
        return "write"
    if tool_name in _ROADMAP_TOOLS:
        return "write" if "roadmaps.write" in context.capabilities else "proposal"
    if tool_name in _ARCHITECTURE_TOOLS:
        return "write" if "architecture.write" in context.capabilities else "proposal"
    if tool_name in _DOCUMENT_WRITE_TOOLS:
        return "write" if "documents.write" in context.capabilities else "proposal"
    if tool_name in _DBML_TOOLS:
        return "write" if "dbml.write" in context.capabilities else "proposal"
    return "write"


async def _send_json(
    send: Any,
    status: int,
    body: dict[str, Any],
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    payload = json.dumps(body).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
            *(headers or []),
        ],
    })
    await send({"type": "http.response.body", "body": payload})


mcp_asgi_app = MCPASGIApp()
