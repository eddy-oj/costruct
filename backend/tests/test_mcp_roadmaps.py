from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from time import perf_counter
from uuid import UUID

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.mcp_roadmaps import validate_roadmap_payload
from app.models import (
    Board,
    CanvasEdge,
    CanvasNode,
    ProjectDocument,
    Timeline,
    TimelineDependency,
    TimelinePlacement,
    TimelineTask,
)


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def create_project_board(client: AsyncClient, auth: dict[str, str]):
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Roadmap MCP project", "description": "Governed progress"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Delivery control"},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def create_token(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    access_level: str,
    capabilities: list[str],
) -> str:
    response = await client.post(
        f"/api/v1/projects/{project_id}/mcp-tokens",
        headers=auth,
        json={
            "name": f"Roadmap {access_level}",
            "access_level": access_level,
            "capabilities": capabilities,
            "expires_in_days": 30,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["raw_token"]


async def mcp_session(project_id: str, token: str):
    http_client = AsyncClient(
        transport=ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"},
    )
    return http_client, streamable_http_client(
        f"http://localhost:8000/mcp/{project_id}/mcp",
        http_client=http_client,
    )


def roadmap_args(
    board_id: str,
    *,
    idempotency_key: str,
    board_revision: int = 0,
    timeline_revision: int | None = None,
) -> dict:
    return {
        "board_id": board_id,
        "roadmap_key": "ms-erp-stage-progress",
        "title": "Managed ERP stage progress",
        "document_markdown": "# Delivery ledger\n\n- S00 complete\n- S01 in progress",
        "expected_board_revision": board_revision,
        "expected_timeline_revision": timeline_revision,
        "idempotency_key": idempotency_key,
        "diagram_nodes": [
            {
                "external_key": "S00",
                "node_type": "rect",
                "label": "S00 Foundation",
                "x": 40,
                "y": 60,
                "width": 240,
                "height": 100,
                "status": "complete",
                "progress": 100,
                "style": {"fill": "#dcfce7", "stroke": "#16a34a"},
            },
            {
                "external_key": "S01",
                "node_type": "rect",
                "label": "S01 Platform core",
                "x": 340,
                "y": 60,
                "width": 240,
                "height": 100,
                "status": "in_progress",
                "progress": 35,
                "style": {"fill": "#dbeafe", "stroke": "#2563eb"},
            },
        ],
        "diagram_edges": [
            {
                "external_key": "S00-to-S01",
                "source_key": "S00",
                "target_key": "S01",
                "label": "unlocks",
                "directed": True,
            },
        ],
        "timeline": {
            "external_key": "delivery-timeline",
            "name": "ERP delivery roadmap",
            "range_start": "2026-08-01",
            "range_end": "2026-10-31",
            "x": 40,
            "y": 240,
            "width": 1100,
            "height": 520,
            "display_config": {"mode": "both", "dayWidth": 18},
            "lanes": [
                {"external_key": "foundation", "label": "Foundation"},
                {"external_key": "platform", "label": "Platform"},
            ],
            "tasks": [
                {
                    "external_key": "S00",
                    "title": "S00 Foundation",
                    "description": "Governed baseline",
                    "status": "complete",
                    "progress": 100,
                    "lane_key": "foundation",
                    "start_date": "2026-08-01",
                    "finish_date": "2026-08-14",
                },
                {
                    "external_key": "S01",
                    "title": "S01 Platform core",
                    "description": "Tenant-safe platform",
                    "status": "in_progress",
                    "progress": 35,
                    "lane_key": "platform",
                    "start_date": "2026-08-15",
                    "finish_date": "2026-09-30",
                },
                {
                    "external_key": "S01-api",
                    "title": "S01 API contracts",
                    "status": "in_progress",
                    "progress": 50,
                    "lane_key": "platform",
                    "parent_key": "S01",
                    "start_date": "2026-08-20",
                    "finish_date": "2026-09-10",
                },
            ],
            "dependencies": [
                {
                    "external_key": "S00-before-S01",
                    "predecessor_key": "S00",
                    "successor_key": "S01",
                    "dependency_type": "finish_to_start",
                    "lag_days": 0,
                },
            ],
        },
    }


def lossless_roadmap_args(board_id: str, *, idempotency_key: str) -> dict:
    """Exercise every canonical field that can otherwise be lost during a read/sync."""

    args = roadmap_args(board_id, idempotency_key=idempotency_key)
    args["diagram_edges"][0]["style"] = {
        "stroke": "#7c3aed",
        "strokeWidth": 3,
        "dash": [6, 2],
    }
    args["timeline"]["display_config"] = {
        "mode": "both",
        "dayWidth": 18,
        "showWeekends": False,
        "colourRules": {"blocked": "#dc2626"},
    }
    args["timeline"]["lanes"][0].update({
        "collapsed": True,
        "base_height": 84,
    })
    args["timeline"]["lanes"][1].update({
        "collapsed": False,
        "base_height": 72,
    })
    args["timeline"]["tasks"][0].update({
        "is_milestone": True,
        "metadata": {
            "ownerRole": "Platform architect",
            "evidence": ["ADR-001", "TEST-001"],
        },
    })
    args["timeline"]["tasks"][1].update({
        "is_milestone": False,
        "metadata": {
            "ownerRole": "Delivery lead",
            "risk": {"rating": "amber", "reviewed": True},
        },
    })
    args["timeline"]["tasks"][2].update({
        "description": "Publish stable command and event contracts.",
        "is_milestone": False,
        "metadata": {"controlIds": ["CTL-API-01"]},
    })
    return args


def canonical_sync_spec(args: dict, *, board_revision: int, timeline_revision: int) -> dict:
    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["expected_board_revision"] = board_revision
    payload["expected_timeline_revision"] = timeline_revision
    return validate_roadmap_payload(payload)


def managed_resource_ids(view: dict) -> dict:
    """Capture native identities so a sync-spec round trip cannot replace resources."""

    return {
        "board": view["board"]["id"],
        "document": view["document"]["id"],
        "diagramNodes": {
            item["externalKey"]: item["id"] for item in view["diagram"]["nodes"]
        },
        "diagramEdges": {
            item["externalKey"]: item["id"] for item in view["diagram"]["edges"]
        },
        "timeline": view["timeline"]["id"],
        "lanes": {
            item["externalKey"]: item["id"] for item in view["timeline"]["lanes"]
        },
        "tasks": {
            item["externalKey"]: (item["id"], item["timelineTaskId"])
            for item in view["timeline"]["tasks"]
        },
        "dependencies": {
            item["externalKey"]: item["id"]
            for item in view["timeline"]["dependencies"]
        },
    }


async def test_roadmap_tool_discovery_and_capability_narrowing(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Invalid roadmap elevation",
            "access_level": "read",
            "capabilities": ["roadmaps.propose"],
        },
    )
    assert invalid.status_code == 422

    default_write = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Broad write defaults", "access_level": "write", "expires_in_days": 30},
    )
    assert default_write.status_code == 201, default_write.text
    assert "roadmaps.propose" in default_write.json()["capabilities"]
    assert "documents.propose" in default_write.json()["capabilities"]
    assert "roadmaps.write" not in default_write.json()["capabilities"]
    assert "documents.write" not in default_write.json()["capabilities"]

    read_token = await create_token(
        client, auth, project["id"], access_level="read", capabilities=["roadmaps.read"],
    )
    http_client, transport = await mcp_session(project["id"], read_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "read_managed_roadmap",
                }

    proposal_token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["roadmaps.propose"],
    )
    http_client, transport = await mcp_session(project["id"], proposal_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools) == {
                    "replace_managed_roadmap", "apply_managed_roadmap_patch",
                }
                operation_schema = tools["apply_managed_roadmap_patch"].inputSchema
                operation = operation_schema["$defs"]["RoadmapPatchOperationInput"]
                assert operation["additionalProperties"] is False
                assert set(operation["properties"]["entity"]["enum"]) == {
                    "document", "timeline", "diagram_node", "diagram_edge",
                    "lane", "task", "deliverable", "dependency",
                }
                assert set(operation["properties"]["action"]["enum"]) == {
                    "create", "update", "delete", "reorder",
                }


async def test_roadmap_proposal_is_inert_until_approval_then_applies_atomically(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["roadmaps.read", "roadmaps.propose"],
    )
    args = roadmap_args(board["id"], idempotency_key="roadmap-proposal-1")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool("replace_managed_roadmap", args)
                assert not proposed.isError
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]
                replay = await session.call_tool("replace_managed_roadmap", args)
                assert replay.structuredContent["proposal"]["id"] == proposal_id
                conflicting = deepcopy(args)
                conflicting["title"] = "Conflicting proposal payload"
                conflict = await session.call_tool("replace_managed_roadmap", conflicting)
                assert conflict.isError
                assert "different input" in conflict.content[0].text
                before = await session.call_tool(
                    "read_managed_roadmap", {"roadmap_key": args["roadmap_key"]},
                )
                assert before.structuredContent == {
                    "roadmapKey": args["roadmap_key"], "found": False,
                }

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(ProjectDocument.id)).where(
            ProjectDocument.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(Timeline.id)).where(
            Timeline.project_id == project_id,
        )) or 0) == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Reviewed roadmap scope and dates."},
    )
    assert approved.status_code == 200, approved.text
    mutation = approved.json()["result"]["mutation"]
    assert mutation["counts"] == {
        "diagramNodes": 2,
        "diagramEdges": 1,
        "lanes": 2,
        "tasks": 3,
        "dependencies": 1,
    }
    assert mutation["boardRevision"] == 1
    assert mutation["timelineRevision"] == 1

    async with SessionLocal() as session:
        timeline_id = UUID(mutation["timelineId"])
        placement = await session.scalar(select(TimelinePlacement).where(
            TimelinePlacement.timeline_id == timeline_id,
        ))
        assert placement is not None and str(placement.board_id) == board["id"]
        node = await session.get(CanvasNode, placement.canvas_node_id)
        assert node is not None and node.board_id == placement.board_id
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        assert edge.source == {"port": "right", "offset": 0.5}
        assert edge.target == {"port": "left", "offset": 0.5}
    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    assert audit.status_code == 200, audit.text
    assert {item["event_type"] for item in audit.json()} >= {
        "change_proposal.created", "roadmap.synced", "change_proposal.applied",
    }


async def test_direct_roadmap_sync_is_idempotent_fail_closed_and_reconciles_without_duplicates(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    first_args = roadmap_args(board["id"], idempotency_key="roadmap-direct-1")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "read_managed_roadmap", "replace_managed_roadmap",
                    "apply_managed_roadmap_patch",
                }
                first = await session.call_tool("replace_managed_roadmap", first_args)
                assert not first.isError
                replay = await session.call_tool("replace_managed_roadmap", first_args)
                assert replay.structuredContent == first.structuredContent

                async with SessionLocal() as database_session:
                    edge = await database_session.scalar(select(CanvasEdge).where(
                        CanvasEdge.board_id == UUID(board["id"]),
                        CanvasEdge.deleted_at.is_(None),
                    ))
                    assert edge is not None
                    assert edge.source == {"port": "right", "offset": 0.5}
                    assert edge.target == {"port": "left", "offset": 0.5}
                    edge.source = {}
                    edge.target = {}
                    await database_session.commit()

                conflicting = deepcopy(first_args)
                conflicting["title"] = "Different payload with reused key"
                conflict = await session.call_tool("replace_managed_roadmap", conflicting)
                assert conflict.isError
                assert "different input" in conflict.content[0].text

                stale = roadmap_args(
                    board["id"], idempotency_key="roadmap-direct-stale", board_revision=0,
                )
                stale["expected_timeline_revision"] = 1
                stale_result = await session.call_tool("replace_managed_roadmap", stale)
                assert stale_result.isError
                assert "board revision changed" in stale_result.content[0].text.lower()

                update = roadmap_args(
                    board["id"],
                    idempotency_key="roadmap-direct-2",
                    board_revision=1,
                    timeline_revision=1,
                )
                update["title"] = "Managed ERP stage progress — refreshed"
                update["diagram_nodes"][1]["progress"] = 55
                update["timeline"]["tasks"][1]["progress"] = 55
                update["timeline"]["dependencies"][0]["predecessor_key"] = "S01"
                update["timeline"]["dependencies"][0]["successor_key"] = "S00"
                updated = await session.call_tool("replace_managed_roadmap", update)
                assert not updated.isError
                assert updated.structuredContent["boardRevision"] == 2
                assert updated.structuredContent["timelineRevision"] == 2

                async with SessionLocal() as database_session:
                    edge = await database_session.scalar(select(CanvasEdge).where(
                        CanvasEdge.board_id == UUID(board["id"]),
                        CanvasEdge.deleted_at.is_(None),
                    ))
                    assert edge is not None
                    assert edge.source == {"port": "right", "offset": 0.5}
                    assert edge.target == {"port": "left", "offset": 0.5}

                stale_timeline = roadmap_args(
                    board["id"],
                    idempotency_key="roadmap-direct-stale-timeline",
                    board_revision=2,
                    timeline_revision=1,
                )
                stale_timeline["title"] = "This entire transaction must roll back"
                stale_timeline_result = await session.call_tool(
                    "replace_managed_roadmap", stale_timeline,
                )
                assert stale_timeline_result.isError
                assert "timeline revision changed" in stale_timeline_result.content[0].text.lower()

                bounded = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": first_args["roadmap_key"],
                    "max_nodes": 1,
                    "max_edges": 1,
                    "max_tasks": 1,
                    "max_dependencies": 1,
                    "document_char_limit": 10,
                })
                assert not bounded.isError
                view = bounded.structuredContent
                assert len(view["document"]["markdown"]) == 10
                assert view["document"]["truncated"] is True
                assert view["document"]["title"] == "Managed ERP stage progress — refreshed"
                assert view["board"]["revision"] == 2
                assert len(view["diagram"]["nodes"]) == 1
                assert view["diagram"]["totalNodes"] == 2
                assert view["diagram"]["truncated"] is True
                assert len(view["timeline"]["tasks"]) == 1
                assert view["timeline"]["totalTasks"] == 3
                assert view["timeline"]["truncated"] is True

                structural_update = roadmap_args(
                    board["id"],
                    idempotency_key="roadmap-direct-3",
                    board_revision=2,
                    timeline_revision=2,
                )
                structural_update["diagram_nodes"] = structural_update["diagram_nodes"][1:]
                structural_update["diagram_edges"] = []
                structural_update["timeline"]["tasks"] = structural_update["timeline"]["tasks"][:2]
                reconciled = await session.call_tool(
                    "replace_managed_roadmap", structural_update,
                )
                assert not reconciled.isError
                assert reconciled.structuredContent["boardRevision"] == 3
                assert reconciled.structuredContent["timelineRevision"] == 3
                assert reconciled.structuredContent["changes"]["deleted"] == {
                    "diagramNodes": 1,
                    "diagramEdges": 1,
                    "lanes": 0,
                    "tasks": 1,
                    "dependencies": 1,
                }

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        timeline_id = UUID(first.structuredContent["timelineId"])
        assert int(await session.scalar(select(func.count(ProjectDocument.id)).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.deleted_at.is_(None),
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(Timeline.id)).where(
            Timeline.project_id == project_id,
            Timeline.deleted_at.is_(None),
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(TimelinePlacement.id)).where(
            TimelinePlacement.timeline_id == timeline_id,
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(TimelineTask.id)).where(
            TimelineTask.timeline_id == timeline_id,
        )) or 0) == 2
        assert int(await session.scalar(select(func.count(TimelineDependency.id)).where(
            TimelineDependency.timeline_id == timeline_id,
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(CanvasNode.id)).where(
            CanvasNode.board_id == UUID(board["id"]),
            CanvasNode.deleted_at.is_(None),
        )) or 0) == 2
        assert int(await session.scalar(select(func.count(CanvasEdge.id)).where(
            CanvasEdge.board_id == UUID(board["id"]),
            CanvasEdge.deleted_at.is_(None),
        )) or 0) == 0
    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    roadmap_events = [item for item in audit.json() if item["event_type"] == "roadmap.synced"]
    assert len(roadmap_events) == 3


async def test_compact_task_patch_ignores_camera_drift_and_allows_unrelated_etags(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="patch-fast-path-create")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content

                summary = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"],
                })
                assert not summary.isError, summary.content
                assert "syncSpec" not in summary.structuredContent
                assert "tasks" not in summary.structuredContent["timeline"]
                assert len(summary.content[0].text) < 1_000

                task_read = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"],
                    "view": "tasks",
                    "task_keys": ["S00", "S01"],
                })
                assert not task_read.isError, task_read.content
                task_by_key = {
                    item["external_key"]: item
                    for item in task_read.structuredContent["timeline"]["tasks"]
                }
                combined_bytes = len(json.dumps(summary.structuredContent).encode()) + len(
                    json.dumps(task_read.structuredContent).encode()
                )
                assert combined_bytes < 50_000

                camera = await client.patch(
                    f"/api/v1/boards/{board['id']}",
                    headers=auth,
                    json={"camera": {"focusX": 420, "focusY": 180, "zoom": 0.75}},
                )
                assert camera.status_code == 200, camera.text
                camera_revision = camera.json()["revision"]

                first_patch = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-fast-path-s01",
                    "operations": [{
                        "entity": "task",
                        "action": "update",
                        "external_key": "S01",
                        "if_match": task_by_key["S01"]["etag"],
                        "changes": {"progress": 41},
                    }],
                })
                assert not first_patch.isError, first_patch.content
                assert first_patch.structuredContent["boardRevision"] == camera_revision
                assert first_patch.structuredContent["changes"]["updated"]["tasks"] == 1
                assert len(json.dumps(first_patch.structuredContent).encode()) < 20_000

                no_op_args = {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-fast-path-no-op",
                    "operations": [{
                        "entity": "task",
                        "action": "update",
                        "external_key": "S01",
                        "if_match": first_patch.structuredContent["etags"]["entities"]["task"]["S01"],
                        "changes": {"progress": 41},
                    }],
                }
                no_op = await session.call_tool("apply_managed_roadmap_patch", no_op_args)
                assert not no_op.isError, no_op.content
                assert no_op.structuredContent["noOp"] is True
                assert "projectSequence" not in no_op.structuredContent
                no_op_replay = await session.call_tool("apply_managed_roadmap_patch", no_op_args)
                assert no_op_replay.structuredContent == no_op.structuredContent

                unrelated_patch = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-fast-path-s00",
                    "operations": [{
                        "entity": "task",
                        "action": "update",
                        "external_key": "S00",
                        "if_match": task_by_key["S00"]["etag"],
                        "changes": {"description": "Governed baseline, independently refreshed"},
                    }],
                })
                assert not unrelated_patch.isError, unrelated_patch.content
                assert unrelated_patch.structuredContent["boardRevision"] == camera_revision

                conflict = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-fast-path-stale-s01",
                    "operations": [{
                        "entity": "task",
                        "action": "update",
                        "external_key": "S01",
                        "if_match": task_by_key["S01"]["etag"],
                        "changes": {"progress": 42},
                    }],
                })
                assert conflict.isError
                assert conflict.structuredContent["code"] == "etag_conflict"
                assert conflict.structuredContent["conflicts"][0]["externalKey"] == "S01"


async def test_patch_supports_every_managed_roadmap_entity_and_ordering_operation(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="patch-all-create")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content

                async def full_read() -> dict:
                    result = await session.call_tool("read_managed_roadmap", {
                        "roadmap_key": args["roadmap_key"],
                        "view": "full",
                    })
                    assert not result.isError, result.content
                    return result.structuredContent

                first = await full_read()
                first_etags = first["etags"]
                first_spec = first["syncSpec"]
                create_operations = [
                    {
                        "entity": "document", "action": "update",
                        "if_match": first_etags["document"],
                        "changes": {
                            "title": "Managed ERP stage progress — patched",
                            "document_markdown": first_spec["document_markdown"] + "\n- S02 planned",
                        },
                    },
                    {
                        "entity": "timeline", "action": "update",
                        "if_match": first_etags["timeline"],
                        "changes": {"range_end": "2026-11-30"},
                    },
                    {
                        "entity": "diagram_node", "action": "create",
                        "external_key": "S02",
                        "collection_if_match": first_etags["collections"]["diagram_node"],
                        "value": {
                            "node_type": "rect", "label": "S02 Expansion",
                            "x": 640, "y": 60, "width": 240, "height": 100,
                            "status": "not_started", "progress": 0,
                            "style": {"fill": "#fef3c7", "stroke": "#d97706"},
                        },
                    },
                    {
                        "entity": "diagram_edge", "action": "create",
                        "external_key": "S01-to-S02",
                        "collection_if_match": first_etags["collections"]["diagram_edge"],
                        "value": {
                            "source_key": "S01", "target_key": "S02",
                            "label": "unlocks", "directed": True,
                            "routing": "smoothstep", "style": {},
                        },
                    },
                    {
                        "entity": "lane", "action": "create",
                        "external_key": "expansion",
                        "collection_if_match": first_etags["collections"]["lane"],
                        "value": {"label": "Expansion", "collapsed": False, "base_height": 64},
                    },
                    {
                        "entity": "task", "action": "create",
                        "external_key": "S02",
                        "collection_if_match": first_etags["collections"]["task"],
                        "value": {
                            "title": "S02 Expansion", "description": "Extend the platform",
                            "status": "not_started", "progress": 0, "is_milestone": False,
                            "lane_key": "expansion", "parent_key": None,
                            "start_date": "2026-10-01", "finish_date": "2026-11-20",
                            "metadata": {"ownerRole": "Expansion lead"},
                        },
                    },
                    {
                        "entity": "deliverable", "action": "create",
                        "task_key": "S02", "external_key": "s02-plan",
                        "collection_if_match": None,
                        "value": {
                            "kind": "repository_file", "title": "S02 delivery plan",
                            "status": "planned", "sort_order": 0,
                            "repository": "owner/repository", "source_revision": "a" * 40,
                            "repository_path": "plans/s02.md",
                        },
                    },
                    {
                        "entity": "deliverable", "action": "create",
                        "task_key": "S02", "external_key": "s02-review",
                        "collection_if_match": None,
                        "value": {
                            "kind": "external_url", "title": "S02 review",
                            "status": "planned", "sort_order": 1,
                            "external_url": "https://example.test/s02-review",
                        },
                    },
                    {
                        "entity": "dependency", "action": "create",
                        "external_key": "S01-before-S02",
                        "collection_if_match": first_etags["collections"]["dependency"],
                        "value": {
                            "predecessor_key": "S01", "successor_key": "S02",
                            "dependency_type": "finish_to_start", "lag_days": 0,
                        },
                    },
                    {
                        "entity": "diagram_node", "action": "reorder",
                        "collection_if_match": first_etags["collections"]["diagram_node"],
                        "order": ["S02", "S00", "S01"],
                    },
                    {
                        "entity": "diagram_edge", "action": "reorder",
                        "collection_if_match": first_etags["collections"]["diagram_edge"],
                        "order": ["S01-to-S02", "S00-to-S01"],
                    },
                    {
                        "entity": "lane", "action": "reorder",
                        "collection_if_match": first_etags["collections"]["lane"],
                        "order": ["expansion", "foundation", "platform"],
                    },
                    {
                        "entity": "task", "action": "reorder",
                        "collection_if_match": first_etags["collections"]["task"],
                        "order": ["S02", "S00", "S01", "S01-api"],
                    },
                ]
                expanded = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-all-expand",
                    "operations": create_operations,
                })
                assert not expanded.isError, expanded.content

                second = await full_read()
                second_etags = second["etags"]
                second_spec = second["syncSpec"]
                assert [item["external_key"] for item in second_spec["diagram_nodes"]] == [
                    "S02", "S00", "S01",
                ]
                assert [item["external_key"] for item in second_spec["timeline"]["lanes"]] == [
                    "expansion", "foundation", "platform",
                ]
                assert next(
                    item for item in second_spec["timeline"]["tasks"]
                    if item["external_key"] == "S02"
                )["deliverables"][0]["external_key"] == "s02-plan"

                updated = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-all-update-reorder",
                    "operations": [
                        {
                            "entity": "diagram_node", "action": "update", "external_key": "S02",
                            "if_match": second_etags["entities"]["diagram_node"]["S02"],
                            "changes": {"label": "S02 Expansion refreshed", "progress": 10},
                        },
                        {
                            "entity": "diagram_edge", "action": "update", "external_key": "S01-to-S02",
                            "if_match": second_etags["entities"]["diagram_edge"]["S01-to-S02"],
                            "changes": {"label": "enables"},
                        },
                        {
                            "entity": "lane", "action": "update", "external_key": "expansion",
                            "if_match": second_etags["entities"]["lane"]["expansion"],
                            "changes": {"label": "Expansion delivery"},
                        },
                        {
                            "entity": "task", "action": "update", "external_key": "S02",
                            "if_match": second_etags["entities"]["task"]["S02"],
                            "changes": {"status": "in_progress", "progress": 10},
                        },
                        {
                            "entity": "deliverable", "action": "update", "task_key": "S02",
                            "external_key": "s02-plan",
                            "if_match": second_etags["entities"]["deliverable"]["S02"]["s02-plan"],
                            "changes": {"status": "available", "title": "S02 approved delivery plan"},
                        },
                        {
                            "entity": "dependency", "action": "update", "external_key": "S01-before-S02",
                            "if_match": second_etags["entities"]["dependency"]["S01-before-S02"],
                            "changes": {"lag_days": 2},
                        },
                        {
                            "entity": "deliverable", "action": "reorder", "task_key": "S02",
                            "collection_if_match": second_etags["deliverableCollections"]["S02"],
                            "order": ["s02-review", "s02-plan"],
                        },
                    ],
                })
                assert not updated.isError, updated.content

                third = await full_read()
                third_etags = third["etags"]
                deliverable_deleted = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-all-delete-deliverable",
                    "operations": [{
                        "entity": "deliverable", "action": "delete", "task_key": "S02",
                        "external_key": "s02-plan",
                        "if_match": third_etags["entities"]["deliverable"]["S02"]["s02-plan"],
                        "collection_if_match": third_etags["deliverableCollections"]["S02"],
                    }],
                })
                assert not deliverable_deleted.isError, deliverable_deleted.content

                fourth = await full_read()
                fourth_etags = fourth["etags"]
                removed = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-all-remove-structure",
                    "operations": [
                        {
                            "entity": "diagram_edge", "action": "delete", "external_key": "S01-to-S02",
                            "if_match": fourth_etags["entities"]["diagram_edge"]["S01-to-S02"],
                            "collection_if_match": fourth_etags["collections"]["diagram_edge"],
                        },
                        {
                            "entity": "diagram_node", "action": "delete", "external_key": "S02",
                            "if_match": fourth_etags["entities"]["diagram_node"]["S02"],
                            "collection_if_match": fourth_etags["collections"]["diagram_node"],
                        },
                        {
                            "entity": "dependency", "action": "delete", "external_key": "S01-before-S02",
                            "if_match": fourth_etags["entities"]["dependency"]["S01-before-S02"],
                            "collection_if_match": fourth_etags["collections"]["dependency"],
                        },
                        {
                            "entity": "task", "action": "delete", "external_key": "S02",
                            "if_match": fourth_etags["entities"]["task"]["S02"],
                            "collection_if_match": fourth_etags["collections"]["task"],
                        },
                        {
                            "entity": "lane", "action": "delete", "external_key": "expansion",
                            "if_match": fourth_etags["entities"]["lane"]["expansion"],
                            "collection_if_match": fourth_etags["collections"]["lane"],
                        },
                    ],
                })
                assert not removed.isError, removed.content
                final = await full_read()
                assert "S02" not in {
                    item["external_key"] for item in final["syncSpec"]["timeline"]["tasks"]
                }
                assert "S02" not in {
                    item["external_key"] for item in final["syncSpec"]["diagram_nodes"]
                }


async def test_patch_proposals_are_inert_and_recheck_etags_on_approval(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    direct_token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="patch-proposal-create")
    direct_http, direct_transport = await mcp_session(project["id"], direct_token)
    async with direct_http:
        async with direct_transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as direct_session:
                await direct_session.initialize()
                created = await direct_session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content

    proposal_token = await create_token(
        client, auth, project["id"], access_level="propose",
        capabilities=["roadmaps.read", "roadmaps.propose"],
    )
    proposal_http, proposal_transport = await mcp_session(project["id"], proposal_token)
    async with proposal_http:
        async with proposal_transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as proposal_session:
                await proposal_session.initialize()
                tasks = await proposal_session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "view": "tasks",
                    "task_keys": ["S00", "S01"],
                })
                task_by_key = {
                    item["external_key"]: item
                    for item in tasks.structuredContent["timeline"]["tasks"]
                }
                proposed = await proposal_session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-proposal-s00",
                    "operations": [{
                        "entity": "task", "action": "update", "external_key": "S00",
                        "if_match": task_by_key["S00"]["etag"],
                        "changes": {"description": "Approved through review"},
                    }],
                })
                assert not proposed.isError, proposed.content
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]

                before = await proposal_session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "view": "tasks", "task_keys": ["S00"],
                })
                assert before.structuredContent["timeline"]["tasks"][0]["description"] == "Governed baseline"

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Reviewed targeted roadmap patch."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["result"]["mutation"]["changes"]["operations"] == 1

    proposal_http, proposal_transport = await mcp_session(project["id"], proposal_token)
    async with proposal_http:
        async with proposal_transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as proposal_session:
                await proposal_session.initialize()
                fresh = await proposal_session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "view": "tasks", "task_keys": ["S01"],
                })
                stale_etag = fresh.structuredContent["timeline"]["tasks"][0]["etag"]
                proposed = await proposal_session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-proposal-stale-s01",
                    "operations": [{
                        "entity": "task", "action": "update", "external_key": "S01",
                        "if_match": stale_etag, "changes": {"progress": 44},
                    }],
                })
                stale_proposal_id = proposed.structuredContent["proposal"]["id"]

    direct_http, direct_transport = await mcp_session(project["id"], direct_token)
    async with direct_http:
        async with direct_transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as direct_session:
                await direct_session.initialize()
                direct = await direct_session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-proposal-intervening-s01",
                    "operations": [{
                        "entity": "task", "action": "update", "external_key": "S01",
                        "if_match": stale_etag, "changes": {"progress": 43},
                    }],
                })
                assert not direct.isError, direct.content

    stale_approval = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{stale_proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "This must recheck the stale ETag."},
    )
    assert stale_approval.status_code == 422, stale_approval.text
    assert stale_approval.json()["detail"]["code"] == "proposal_apply_failed"
    assert "ETag conflict" in stale_approval.json()["detail"]["message"]


async def test_invalid_mixed_patch_rolls_back_every_operation(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="patch-rollback-create")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content
                full = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "view": "full",
                })
                etags = full.structuredContent["etags"]
                invalid = await session.call_tool("apply_managed_roadmap_patch", {
                    "roadmap_key": args["roadmap_key"],
                    "idempotency_key": "patch-rollback-invalid",
                    "operations": [
                        {
                            "entity": "document", "action": "update",
                            "if_match": etags["document"],
                            "changes": {"document_markdown": "This must roll back"},
                        },
                        {
                            "entity": "task", "action": "update", "external_key": "S01",
                            "if_match": etags["entities"]["task"]["S01"],
                            "changes": {"parent_key": "S00"},
                        },
                    ],
                })
                assert invalid.isError
                assert "parent" in invalid.content[0].text.lower()
                after = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "view": "document",
                })
                assert after.structuredContent["document"]["markdown"] == args["document_markdown"]


async def test_production_sized_routine_patch_meets_two_call_payload_and_latency_budget(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="patch-performance-create")
    args["document_markdown"] = "# Production-sized delivery ledger\n" + ("Status evidence.\n" * 500)
    args["diagram_nodes"] = [{
        "external_key": f"D{index}", "node_type": "rect", "label": f"Stage group {index}",
        "x": index * 260, "y": 60, "width": 220, "height": 100,
        "status": "in_progress", "progress": index,
        "style": {"fill": "#dbeafe", "stroke": "#2563eb"},
    } for index in range(5)]
    args["diagram_edges"] = [{
        "external_key": f"D{index}-D{(index + 1) % 5}",
        "source_key": f"D{index}", "target_key": f"D{(index + 1) % 5}",
        "label": "unlocks", "directed": True,
    } for index in range(5)]
    args["timeline"]["range_start"] = "2026-01-01"
    args["timeline"]["range_end"] = "2026-12-31"
    args["timeline"]["lanes"] = [{
        "external_key": f"lane-{index}", "label": f"Lane {index}",
    } for index in range(10)]
    args["timeline"]["tasks"] = [{
        "external_key": f"T{index:03d}",
        "title": f"Programme task {index:03d}",
        "description": "Bounded task context and evidence.",
        "status": "in_progress", "progress": index % 80,
        "lane_key": f"lane-{index % 10}",
        "start_date": "2026-01-01", "finish_date": "2026-12-31",
        **({
            "deliverables": [{
                "external_key": f"evidence-{index:03d}",
                "kind": "external_url", "title": f"Evidence {index:03d}",
                "status": "available", "sort_order": 0,
                "external_url": f"https://example.test/evidence/{index:03d}",
            }],
        } if index < 156 else {}),
    } for index in range(157)]
    args["timeline"]["dependencies"] = [{
        "external_key": f"dep-{index:03d}",
        "predecessor_key": f"T{index:03d}",
        "successor_key": f"T{index + 1:03d}",
        "dependency_type": "finish_to_start", "lag_days": 0,
    } for index in range(98)]

    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content
                durations: list[float] = []
                for iteration in range(5):
                    task_key = f"T{iteration:03d}"
                    started = perf_counter()
                    read = await session.call_tool("read_managed_roadmap", {
                        "roadmap_key": args["roadmap_key"], "view": "tasks",
                        "task_keys": [task_key], "include_deliverables": True,
                    })
                    durations.append(perf_counter() - started)
                    task = read.structuredContent["timeline"]["tasks"][0]
                    started = perf_counter()
                    patched = await session.call_tool("apply_managed_roadmap_patch", {
                        "roadmap_key": args["roadmap_key"],
                        "idempotency_key": f"patch-performance-{iteration}",
                        "operations": [{
                            "entity": "task", "action": "update", "external_key": task_key,
                            "if_match": task["etag"], "changes": {"progress": 81 + iteration},
                        }],
                    })
                    durations.append(perf_counter() - started)
                    assert not patched.isError, patched.content
                    result_bytes = len(json.dumps(read.structuredContent).encode()) + len(
                        json.dumps(patched.structuredContent).encode()
                    )
                    assert result_bytes < 50_000
                p95 = sorted(durations)[int(len(durations) * 0.95) - 1]
                assert p95 < 2.0, durations


async def test_sync_spec_is_complete_and_lossless_across_task_progress_round_trip(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    create_args = lossless_roadmap_args(
        board["id"], idempotency_key="roadmap-sync-spec-create",
    )
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", create_args)
                assert not created.isError

                first_read = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": create_args["roadmap_key"],
                    "include_sync_spec": True,
                })
                assert not first_read.isError
                first_view = first_read.structuredContent
                first_spec = first_view["syncSpec"]
                expected_first_spec = canonical_sync_spec(
                    create_args,
                    board_revision=created.structuredContent["boardRevision"],
                    timeline_revision=created.structuredContent["timelineRevision"],
                )

                # Equality with the validator's canonical output proves that every
                # accepted field is present, with no read-only fields mixed into a
                # payload intended to be sent directly back to the sync tool.
                assert set(first_spec) == set(expected_first_spec)
                assert set(first_spec["timeline"]) == set(expected_first_spec["timeline"])
                for collection in ("diagram_nodes", "diagram_edges"):
                    assert [set(item) for item in first_spec[collection]] == [
                        set(item) for item in expected_first_spec[collection]
                    ]
                for collection in ("lanes", "tasks", "dependencies"):
                    assert [set(item) for item in first_spec["timeline"][collection]] == [
                        set(item) for item in expected_first_spec["timeline"][collection]
                    ]
                assert first_spec == expected_first_spec

                first_ids = managed_resource_ids(first_view)
                first_placement_node_id = created.structuredContent["timelinePlacementNodeId"]
                first_spec_for_comparison = deepcopy(first_spec)
                update_args = deepcopy(first_spec)
                task = next(
                    item for item in update_args["timeline"]["tasks"]
                    if item["external_key"] == "S01"
                )
                task["status"] = "blocked"
                task["progress"] = 61
                update_args["idempotency_key"] = "roadmap-sync-spec-progress-update"

                updated = await session.call_tool("replace_managed_roadmap", update_args)
                assert not updated.isError
                assert (
                    updated.structuredContent["timelinePlacementNodeId"]
                    == first_placement_node_id
                )
                second_read = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": create_args["roadmap_key"],
                    "include_sync_spec": True,
                })
                assert not second_read.isError
                second_view = second_read.structuredContent
                second_spec = second_view["syncSpec"]

                expected_second_args = deepcopy(update_args)
                expected_second_args.pop("idempotency_key")
                expected_second_args["expected_board_revision"] = (
                    updated.structuredContent["boardRevision"]
                )
                expected_second_args["expected_timeline_revision"] = (
                    updated.structuredContent["timelineRevision"]
                )
                assert second_spec == validate_roadmap_payload(expected_second_args)
                assert managed_resource_ids(second_view) == first_ids

                # Revisions and the deliberately edited task state are the only
                # canonical values allowed to change across this round trip.
                first_spec_for_comparison["expected_board_revision"] = second_spec[
                    "expected_board_revision"
                ]
                first_spec_for_comparison["expected_timeline_revision"] = second_spec[
                    "expected_timeline_revision"
                ]
                original_task = next(
                    item for item in first_spec_for_comparison["timeline"]["tasks"]
                    if item["external_key"] == "S01"
                )
                original_task["status"] = "blocked"
                original_task["progress"] = 61
                assert second_spec == first_spec_for_comparison


async def test_sync_spec_fails_closed_for_every_truncated_requested_bound(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    create_args = lossless_roadmap_args(
        board["id"], idempotency_key="roadmap-sync-spec-bounds-create",
    )
    create_args["diagram_edges"].append({
        "external_key": "S01-to-S00-context",
        "source_key": "S01",
        "target_key": "S00",
        "label": "context",
        "directed": False,
        "routing": "curved",
        "style": {"stroke": "#64748b", "opacity": 0.8},
    })
    create_args["timeline"]["dependencies"].append({
        "external_key": "S01-before-S01-api",
        "predecessor_key": "S01",
        "successor_key": "S01-api",
        "dependency_type": "start_to_start",
        "lag_days": 2,
    })

    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", create_args)
                assert not created.isError

                # The ordinary bounded summary remains usable when callers do not
                # request a replayable specification.
                bounded_summary = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": create_args["roadmap_key"],
                    "max_nodes": 1,
                    "max_edges": 1,
                    "max_tasks": 1,
                    "max_dependencies": 1,
                    "document_char_limit": 10,
                })
                assert not bounded_summary.isError
                assert bounded_summary.structuredContent["document"]["truncated"] is True
                assert bounded_summary.structuredContent["diagram"]["truncated"] is True
                assert bounded_summary.structuredContent["timeline"]["truncated"] is True
                assert "syncSpec" not in bounded_summary.structuredContent

                truncating_bounds = (
                    {"document_char_limit": 10},
                    {"max_nodes": 1},
                    {"max_edges": 1},
                    {"max_tasks": 1},
                    {"max_dependencies": 1},
                )
                for bounds in truncating_bounds:
                    result = await session.call_tool("read_managed_roadmap", {
                        "roadmap_key": create_args["roadmap_key"],
                        "include_sync_spec": True,
                        **bounds,
                    })
                    assert result.isError, bounds
                    assert "truncat" in result.content[0].text.lower(), (
                        bounds,
                        result.content[0].text,
                    )


async def test_roadmap_read_rejects_bounds_above_contract(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="read", capabilities=["roadmaps.read"],
    )
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": "missing-roadmap", "max_tasks": 201,
                })
                assert result.isError
                assert "max_tasks must be between 1 and 200" in result.content[0].text


async def test_managed_document_proposal_is_inert_and_approval_publishes_it(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["documents.propose"],
    )
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "upsert_project_document",
                }
                proposed = await session.call_tool("upsert_project_document", {
                    "external_key": "s01-architecture",
                    "title": "S01 architecture",
                    "markdown": "# Architecture\n\nTenant isolation and outbox boundaries.",
                    "expected_content_sha256": None,
                    "idempotency_key": "document-proposal-1",
                })
                assert not proposed.isError
                proposal_id = proposed.structuredContent["proposal"]["id"]

    async with SessionLocal() as session:
        assert int(await session.scalar(select(func.count(ProjectDocument.id)).where(
            ProjectDocument.project_id == UUID(project["id"]),
        )) or 0) == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Architecture content reviewed."},
    )
    assert approved.status_code == 200, approved.text
    mutation = approved.json()["result"]["mutation"]
    assert mutation["externalKey"] == "s01-architecture"
    assert mutation["created"] is True
    assert len(mutation["contentSha256"]) == 64


async def test_managed_document_direct_upsert_requires_current_content_hash(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["documents.read", "documents.write"],
    )
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                create_args = {
                    "external_key": "s01-onboarding",
                    "title": "S01 onboarding",
                    "markdown": "Initial migration design.",
                    "expected_content_sha256": None,
                    "idempotency_key": "document-direct-1",
                }
                created = await session.call_tool("upsert_project_document", create_args)
                assert not created.isError
                replay = await session.call_tool("upsert_project_document", create_args)
                assert replay.structuredContent == created.structuredContent
                first_hash = created.structuredContent["contentSha256"]

                updated = await session.call_tool("upsert_project_document", {
                    **create_args,
                    "markdown": "Reviewed migration and remediation design.",
                    "expected_content_sha256": first_hash,
                    "idempotency_key": "document-direct-2",
                })
                assert not updated.isError
                assert updated.structuredContent["created"] is False
                assert updated.structuredContent["contentSha256"] != first_hash

                found = await session.call_tool("search_project_documents", {
                    "query": "S01 onboarding",
                })
                assert not found.isError
                assert found.structuredContent["result"][0]["managedExternalKey"] == "s01-onboarding"
                assert found.structuredContent["result"][0]["contentSha256"] == updated.structuredContent["contentSha256"]

                stale = await session.call_tool("upsert_project_document", {
                    **create_args,
                    "markdown": "This must not overwrite the reviewed copy.",
                    "expected_content_sha256": first_hash,
                    "idempotency_key": "document-direct-stale",
                })
                assert stale.isError
                assert "content changed" in stale.content[0].text

    async with SessionLocal() as session:
        documents = list(await session.scalars(select(ProjectDocument).where(
            ProjectDocument.project_id == UUID(project["id"]),
            ProjectDocument.deleted_at.is_(None),
        )))
        assert len(documents) == 1
        assert "Reviewed migration" in documents[0].content
        assert "must not overwrite" not in documents[0].content


async def test_managed_roadmap_deliverables_round_trip_preserve_and_explicit_remove(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    token = await create_token(
        client, auth, project["id"], access_level="write",
        capabilities=["roadmaps.read", "roadmaps.write"],
    )
    args = roadmap_args(board["id"], idempotency_key="deliverables-create")
    args["timeline"]["tasks"][0]["deliverables"] = [{
        "external_key": "signed-manifest",
        "kind": "repository_file",
        "title": "Signed release manifest",
        "status": "verified",
        "sort_order": 0,
        "repository": "owner/repository",
        "source_revision": "a" * 40,
        "repository_path": "evidence/release.json",
        "sha256": "b" * 64,
        "external_url": "https://example.test/releases/manifest",
        "notes": "Verified by CI.",
    }]
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("replace_managed_roadmap", args)
                assert not created.isError, created.content
                assert created.structuredContent["counts"]["deliverables"] == 1

                read = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "include_sync_spec": True,
                })
                assert not read.isError, read.content
                timeline_task = next(
                    item for item in read.structuredContent["timeline"]["tasks"]
                    if item["externalKey"] == args["timeline"]["tasks"][0]["external_key"]
                )
                deliverable_id = timeline_task["deliverables"][0]["id"]
                first_spec = read.structuredContent["syncSpec"]
                first_deliverable = first_spec["timeline"]["tasks"][0]["deliverables"][0]
                assert first_deliverable["repository_path"] == "evidence/release.json"
                assert first_deliverable["sha256"] == "b" * 64

                first_spec["timeline"]["tasks"][0].pop("deliverables")
                preserved = await session.call_tool("replace_managed_roadmap", {
                    **first_spec, "idempotency_key": "deliverables-preserve",
                })
                assert not preserved.isError, preserved.content
                after_preserve = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"], "include_sync_spec": True,
                })
                preserved_task = after_preserve.structuredContent["timeline"]["tasks"][0]
                assert preserved_task["deliverables"][0]["id"] == deliverable_id

                remove_spec = after_preserve.structuredContent["syncSpec"]
                remove_spec["timeline"]["tasks"][0]["deliverables"] = []
                removed = await session.call_tool("replace_managed_roadmap", {
                    **remove_spec, "idempotency_key": "deliverables-remove",
                })
                assert not removed.isError, removed.content
                final = await session.call_tool("read_managed_roadmap", {
                    "roadmap_key": args["roadmap_key"],
                    "view": "tasks",
                    "task_keys": [args["timeline"]["tasks"][0]["external_key"]],
                    "include_deliverables": True,
                })
                assert final.structuredContent["timeline"]["tasks"][0]["deliverables"] == []
