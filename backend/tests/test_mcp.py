from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.models import (
    Board,
    CanvasEdge,
    CanvasNode,
    DbmlVersion,
    ModelObject,
    ModelObjectFolder,
    Organization,
    Project,
    ProjectChangeOperation,
    ProjectChangeProposal,
    ProjectVersion,
)
from app.websocket_manager import connections


class RealtimeProbe:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def accept(self, *, subprotocol=None) -> None:
        pass

    async def send_json(self, event: dict) -> None:
        self.events.append(event)


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def create_project_board(client: AsyncClient, auth: dict[str, str]):
    project_response = await client.post(
        "/api/v1/projects", headers=auth, json={"name": "MCP project", "description": "Agent-authored"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Architecture"},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def mcp_session(project_id: str, token: str):
    http_client = AsyncClient(
        transport=ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"},
    )
    return http_client, streamable_http_client(
        f"http://localhost:8000/mcp/{project_id}/mcp", http_client=http_client,
    )


async def test_mcp_token_lifecycle_and_project_bound_auth(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    created = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Claude Code", "access_level": "write", "expires_in_days": 30,
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["raw_token"].startswith("opmcp_")

    listed = await client.get(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth)
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "Claude Code"
    assert "raw_token" not in listed.json()[0]

    async with SessionLocal() as session:
        local_project = await session.get(Project, UUID(project["id"]))
        assert local_project is not None
        organization = await session.get(Organization, local_project.organization_id)
        assert organization is not None
        organization.plan_key = "pro"
        organization.plan_source = "manual"
        await session.commit()

    wrong_project = (await client.post(
        "/api/v1/projects", headers=auth, json={"name": "Wrong", "description": ""},
    )).json()
    denied = await client.post(
        f"/mcp/{wrong_project['id']}/mcp",
        headers={
            "Authorization": f"Bearer {body['raw_token']}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        }},
    )
    assert denied.status_code == 403

    revoked = await client.delete(
        f"/api/v1/projects/{project['id']}/mcp-tokens/{body['id']}", headers=auth,
    )
    assert revoked.status_code == 204
    rejected = await client.post(
        f"/mcp/{project['id']}/mcp",
        headers={"Authorization": f"Bearer {body['raw_token']}"}, json={},
    )
    assert rejected.status_code == 403


async def test_mcp_token_expiry_accepts_hours_and_keeps_day_default(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)

    hourly = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Short session", "access_level": "read", "expires_in_hours": 12},
    )
    assert hourly.status_code == 201, hourly.text
    hourly_body = hourly.json()
    hourly_created = datetime.fromisoformat(hourly_body["created_at"])
    hourly_expires = datetime.fromisoformat(hourly_body["expires_at"])
    assert timedelta(hours=11, minutes=59) < hourly_expires - hourly_created < timedelta(hours=12, minutes=1)

    defaulted = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Compatible default", "access_level": "read"},
    )
    assert defaulted.status_code == 201, defaulted.text
    default_body = defaulted.json()
    default_created = datetime.fromisoformat(default_body["created_at"])
    default_expires = datetime.fromisoformat(default_body["expires_at"])
    assert timedelta(days=89, hours=23) < default_expires - default_created < timedelta(days=90, hours=1)

    ambiguous = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Ambiguous",
            "access_level": "read",
            "expires_in_hours": 12,
            "expires_in_days": 1,
        },
    )
    assert ambiguous.status_code == 422


async def test_mcp_tools_create_reusable_model_references_and_visual_content(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    token_response = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Local agent", "access_level": "write", "expires_in_days": 30,
    })
    token = token_response.json()["raw_token"]
    user_id = UUID((await client.get("/api/v1/auth/me", headers=auth)).json()["id"])
    realtime_probe = RealtimeProbe()
    await connections.connect(
        UUID(project["id"]), realtime_probe, user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                tool_names = {tool.name for tool in tools.tools}
                assert {
                    "get_project_context", "create_model_object", "update_model_object", "place_model_object",
                    "create_canvas_annotation", "promote_canvas_node_to_model_object",
                    "connect_model_objects", "create_canvas_node", "connect_nodes",
                    "list_content_links", "upsert_content_link", "delete_content_link",
                } <= tool_names
                resources = await session.list_resources()
                assert str(resources.resources[0].uri) == "project-canvas://project/context"
                templates = await session.list_resource_templates()
                assert str(templates.resourceTemplates[0].uriTemplate) == "project-canvas://boards/{board_id}"

                created = await session.call_tool("create_model_object", {
                    "name": "System 1", "object_type": "system",
                    "metadata": {"owner": "Architecture"}, "idempotency_key": "system-1",
                })
                assert not created.isError
                model_object_id = created.structuredContent["modelObject"]["id"]

                first_args = {
                    "board_id": board["id"], "model_object_id": model_object_id,
                    "x": 100, "y": 120, "idempotency_key": "place-system-1-a",
                }
                first = await session.call_tool("place_model_object", first_args)
                repeated = await session.call_tool("place_model_object", first_args)
                second = await session.call_tool("place_model_object", {
                    **first_args, "x": 420, "idempotency_key": "place-system-1-b",
                })
                assert first.structuredContent["node"]["id"] == repeated.structuredContent["node"]["id"]
                assert first.structuredContent["node"]["model_object_id"] == second.structuredContent["node"]["model_object_id"]

                text_node = await session.call_tool("create_canvas_annotation", {
                    "board_id": board["id"], "node_type": "text", "label": "Context only",
                    "x": 250, "y": 30, "width": 220, "height": 50,
                    "idempotency_key": "context-note",
                })
                for tool_name in ("create_canvas_annotation", "create_canvas_node"):
                    rejected_group = await session.call_tool(tool_name, {
                        "board_id": board["id"], "node_type": "container", "label": "New group",
                        "x": 0, "y": 0, "payload": {"visualGroup": True},
                        "idempotency_key": f"{tool_name}-visual-group",
                    })
                    assert rejected_group.isError
                    assert "visual_group_creation_disabled" in str(rejected_group.content)
                rejected_relationship = await session.call_tool("connect_model_objects", {
                    "board_id": board["id"],
                    "source_node_id": first.structuredContent["node"]["id"],
                    "target_node_id": text_node.structuredContent["node"]["id"],
                    "label": "must fail", "idempotency_key": "relationship-invalid",
                })
                assert rejected_relationship.isError
                edge = await session.call_tool("connect_model_objects", {
                    "board_id": board["id"],
                    "source_node_id": first.structuredContent["node"]["id"],
                    "target_node_id": second.structuredContent["node"]["id"],
                    "label": "depends on", "directed": True,
                    "idempotency_key": "relationship-1",
                })
                assert text_node.structuredContent["node"]["node_type"] == "text"
                assert text_node.structuredContent["node"]["node_semantics"] == "canvas_annotation"
                assert edge.structuredContent["edge"]["label"] == "depends on"
                assert edge.structuredContent["edge"]["routing"] == "smoothstep"
                assert edge.structuredContent["edge"]["source"] == {"port": "right", "offset": 0.5}
                assert edge.structuredContent["edge"]["target"] == {"port": "left", "offset": 0.5}

                catalogue = await session.call_tool("list_model_objects", {})
                assert [item["name"] for item in catalogue.structuredContent["items"]] == ["System 1"]
                assert catalogue.structuredContent["nextCursor"] is None
                board_snapshot = await session.call_tool("get_board_snapshot", {"board_id": board["id"]})
                assert len(board_snapshot.structuredContent["modelObjectPlacements"]) == 2
                assert len(board_snapshot.structuredContent["canvasAnnotations"]) == 1
                assert board_snapshot.structuredContent["invalidHybridNodes"] == []
                assert board_snapshot.structuredContent["relationships"] == [{
                    "id": edge.structuredContent["edge"]["id"],
                    "boardId": board["id"],
                    "boardName": "Architecture",
                    "source": first.structuredContent["node"]["id"],
                    "target": second.structuredContent["node"]["id"],
                    "sourceModelObjectId": model_object_id,
                    "targetModelObjectId": model_object_id,
                    "direction": "source-to-target",
                    "label": "depends on",
                    "hierarchical": False,
                    "kind": "ordinary",
                    "bpmnType": None,
                }]
                neighborhood = await session.call_tool("get_model_object_relationships", {
                    "model_object_id": model_object_id, "scope": "project", "depth": 1,
                })
                assert neighborhood.structuredContent["relationships"][0]["label"] == "depends on"
                assert neighborhood.structuredContent["relationships"][0]["direction"] == "source-to-target"

    committed_events = [event for event in realtime_probe.events if event["type"] == "mcp.content.committed"]
    assert committed_events
    assert all(event["source"] == "mcp" for event in committed_events)
    assert [event["projectSequence"] for event in committed_events] == sorted(
        event["projectSequence"] for event in committed_events
    )
    connections.disconnect(UUID(project["id"]), realtime_probe)

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    references = [item for item in snapshot["nodes"] if item["payload"].get("modelObjectReference")]
    assert len(references) == 2
    assert len({item["model_object_id"] for item in references}) == 1
    assert snapshot["edges"][0]["source"] == {"port": "right", "offset": 0.5}
    assert snapshot["edges"][0]["target"] == {"port": "left", "offset": 0.5}
    assert snapshot["relationships"][0]["label"] == "depends on"
    assert snapshot["relationships"][0]["direction"] == "source-to-target"
    assert snapshot["relationships"][0]["hierarchical"] is False
    explorer = (await client.get(f"/api/v1/projects/{project['id']}/model-objects", headers=auth)).json()
    assert [item["name"] for item in explorer] == ["System 1"]


async def test_approved_connect_nodes_proposal_persists_border_snap_endpoints(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, board = await create_project_board(client, auth)
    async with SessionLocal() as session:
        source = CanvasNode(
            board_id=UUID(board["id"]), node_type="rect", x=0, y=100,
            width=100, height=100, style={}, label={}, payload={}, sort_order=0,
        )
        target = CanvasNode(
            board_id=UUID(board["id"]), node_type="rect", x=300, y=0,
            width=100, height=100, style={}, label={}, payload={}, sort_order=1,
        )
        session.add_all([source, target])
        await session.flush()
        source_id, target_id = str(source.id), str(target.id)
        await session.commit()

    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Edge proposal", "access_level": "propose", "expires_in_days": 30},
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await mcp_session(project["id"], token_response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool("connect_nodes", {
                    "board_id": board["id"],
                    "source_node_id": source_id,
                    "target_node_id": target_id,
                    "label": "branches to",
                    "directed": True,
                    "idempotency_key": "edge-proposal-1",
                })
                assert not proposed.isError
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Relationship reviewed."},
    )
    assert approved.status_code == 200, approved.text
    snapshot = (await client.get(
        f"/api/v1/boards/{board['id']}/snapshot", headers=auth,
    )).json()
    assert len(snapshot["edges"]) == 1
    assert snapshot["edges"][0]["source"] == {"port": "right", "offset": 0.25}
    assert snapshot["edges"][0]["target"] == {"port": "left", "offset": 0.75}


async def test_read_token_does_not_expose_write_tools(client: AsyncClient, auth: dict[str, str]):
    project, _ = await create_project_board(client, auth)
    documented = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Integration guidance", "content": "Use asynchronous events for settlement."},
    )
    assert documented.status_code == 201, documented.text
    response = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Read only", "access_level": "read", "expires_in_days": 30,
    })
    http_client, transport = await mcp_session(project["id"], response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert tools == {
                    "get_project_context", "get_definition_role_catalogue",
                    "list_model_objects", "get_board_snapshot", "get_board_guide",
                    "list_content_links",
                    "get_model_object_relationships", "list_change_proposals",
                    "get_board_export_capabilities", "render_board_preview", "export_board",
                    "get_board_export_status", "inspect_board_layout",
                    "search_project_documents", "read_managed_roadmap",
                    "read_managed_architecture_board", "preview_canonical_bpmn_import",
                    "preview_canonical_bpmn_relocation",
                    "preview_canonical_dbml_schema", "read_canonical_dbml_database",
                    "list_dbml_table_governance",
                    "audit_shared_table_structures",
                    "read_project_version_candidate",
                    "read_project_folders",
                }
                documents = await session.call_tool("search_project_documents", {"query": "settlement"})
                assert documents.structuredContent["result"][0]["title"] == "Integration guidance"
                context = await session.call_tool("get_project_context", {})
                assert context.structuredContent["counts"]["documents"] == 1
                assert "documents" not in context.structuredContent
                assert "modelObjects" not in context.structuredContent
                role_catalogue = await session.call_tool("get_definition_role_catalogue", {})
                assert role_catalogue.structuredContent == {"items": [], "count": 0}


async def test_compact_project_context_stays_bounded_for_large_catalogues(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    project_id = UUID(project["id"])
    async with SessionLocal() as session:
        session.add_all([
            Board(project_id=project_id, name=f"Board {index:02d}", camera={}, layers=[])
            for index in range(72)
        ])
        session.add_all([
            ModelObject(
                project_id=project_id,
                object_type="activity",
                name=f"Programme item {index:04d}",
                metadata_values={"large": "x" * 1_000},
            )
            for index in range(1_307)
        ])
        await session.commit()
    response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Large compact read", "access_level": "read", "expires_in_days": 30},
    )
    http_client, transport = await mcp_session(project["id"], response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                context = await session.call_tool("get_project_context", {})
                assert not context.isError, context.content
                assert context.structuredContent["counts"]["boards"] == 73
                assert context.structuredContent["counts"]["modelObjects"] == 1_307
                assert len(json.dumps(context.structuredContent).encode()) < 50_000
                assert len(context.content[0].text) < 1_000

                page = await session.call_tool("list_model_objects", {
                    "query": "Programme item", "limit": 50,
                })
                assert not page.isError, page.content
                assert len(page.structuredContent["items"]) == 50
                assert page.structuredContent["total"] == 1_307
                assert page.structuredContent["nextCursor"] == 50
                assert len(json.dumps(page.structuredContent).encode()) < 50_000


async def test_mcp_capabilities_narrow_discovery_and_cannot_exceed_access_ceiling(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={"name": "Invalid", "access_level": "read", "capabilities": ["canvas.write"]},
    )
    assert invalid.status_code == 422

    response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={
            "name": "Canvas proposals only", "access_level": "write", "expires_in_days": 30,
            "capabilities": ["canvas.propose", "boards.read"],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["capabilities"] == ["boards.read", "canvas.propose"]
    http_client, transport = await mcp_session(project["id"], response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert tools == {
                    "get_board_snapshot", "get_board_guide", "list_content_links",
                    "get_model_object_relationships",
                    "get_board_export_capabilities", "render_board_preview", "export_board",
                    "get_board_export_status", "inspect_board_layout",
                    "create_canvas_annotation", "create_canvas_node", "connect_nodes",
                    "connect_model_objects",
                    "read_project_folders",
                }
                proposed = await session.call_tool("create_canvas_node", {
                    "board_id": board["id"], "node_type": "text", "label": "Narrow proposal",
                    "x": 10, "y": 20, "idempotency_key": "narrow-proposal-1",
                })
                assert proposed.structuredContent["requiresApproval"] is True

    snapshot = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert snapshot["nodes"] == []


async def test_proposal_token_requires_admin_approval_before_content_changes(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Governed agent", "access_level": "propose", "expires_in_days": 30,
    })
    assert response.status_code == 201, response.text
    http_client, transport = await mcp_session(project["id"], response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool("create_canvas_node", {
                    "board_id": board["id"], "node_type": "text", "label": "Review me",
                    "x": 120, "y": 80, "width": 220, "height": 60,
                    "idempotency_key": "governed-note-1",
                })
                assert not proposed.isError
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]

    before = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert before["nodes"] == []
    pending = await client.get(
        f"/api/v1/projects/{project['id']}/change-proposals?proposal_status=pending",
        headers=auth,
    )
    assert pending.status_code == 200, pending.text
    assert pending.json()[0]["id"] == proposal_id
    assert pending.json()[0]["operation"] == "create_canvas_node"

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Scope checked."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applied"
    assert approved.json()["result"]["before_version_id"]
    assert approved.json()["result"]["applied_version_id"]
    after = (await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)).json()
    assert [node["label"]["text"] for node in after["nodes"]] == ["Review me"]

    replay = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Repeated delivery."},
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["detail"] == {"code": "proposal_already_decided", "status": "applied"}
    replayed_snapshot = (
        await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    ).json()
    assert [node["label"]["text"] for node in replayed_snapshot["nodes"]] == ["Review me"]

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    event_types = [event["event_type"] for event in audit.json()]
    assert "change_proposal.created" in event_types
    assert "change_proposal.applied" in event_types


async def test_failed_proposal_apply_rolls_back_content_and_versions(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    from app.routers import mcp_tokens as mcp_tokens_router

    project, board = await create_project_board(client, auth)
    response = await client.post(f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth, json={
        "name": "Atomic proposal", "access_level": "propose", "expires_in_days": 30,
    })
    assert response.status_code == 201, response.text
    http_client, transport = await mcp_session(project["id"], response.json()["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool("create_canvas_node", {
                    "board_id": board["id"], "node_type": "text", "label": "Must roll back",
                    "x": 10, "y": 20, "idempotency_key": "atomic-failure-proposal",
                })
                assert not proposed.isError
                proposal_id = proposed.structuredContent["proposal"]["id"]

    async with SessionLocal() as session:
        versions_before = int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0)
        boards_before = int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == UUID(project["id"]),
            Board.deleted_at.is_(None),
        )) or 0)

    async def mutate_then_fail(session, proposal, *, project_sequence):
        session.add(Board(
            project_id=proposal.project_id,
            name="Partial content that must not survive",
            camera={},
            layers=[],
        ))
        await session.flush()
        raise ValueError("simulated mid-apply failure")

    monkeypatch.setattr(
        mcp_tokens_router,
        "apply_change_proposal_in_session",
        mutate_then_fail,
    )
    failed = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Exercise atomic failure."},
    )
    assert failed.status_code == 422, failed.text
    assert failed.json()["detail"]["code"] == "proposal_apply_failed"

    async with SessionLocal() as session:
        versions_after = int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0)
        boards_after = int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == UUID(project["id"]),
            Board.deleted_at.is_(None),
        )) or 0)
        proposal = await session.get(ProjectChangeProposal, UUID(proposal_id))
        child = await session.scalar(select(ProjectChangeOperation).where(
            ProjectChangeOperation.proposal_id == UUID(proposal_id),
        ))
        assert proposal is not None and proposal.status == "failed"
        assert child is not None and child.status == "failed"
        assert versions_after == versions_before
        assert boards_after == boards_before


async def test_mcp_creates_reads_and_updates_canonical_dbml(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "DBML modeller",
            "access_level": "write",
            "expires_in_days": 30,
            "capabilities": ["dbml.read", "dbml.write"],
        },
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await mcp_session(
        project["id"], token_response.json()["raw_token"]
    )
    schema = {
        "name": "Foundation data",
        "dialect": "postgres",
        "description": "Shared supplier and item foundations.",
        "tables": [
            {
                "schema_name": "party",
                "name": "parties",
                "columns": [
                    {"name": "id", "data_type": "uuid", "primary_key": True, "not_null": True},
                    {"name": "legal_name", "data_type": "varchar(200)", "not_null": True},
                ],
            },
            {
                "schema_name": "procurement",
                "name": "supplier_roles",
                "columns": [
                    {"name": "id", "data_type": "uuid", "primary_key": True, "not_null": True},
                    {"name": "party_id", "data_type": "uuid", "not_null": True},
                ],
            },
        ],
        "relationships": [
            {
                "key": "supplier-party",
                "from_table": "procurement.supplier_roles",
                "from_columns": ["party_id"],
                "to_table": "party.parties",
                "to_columns": ["id"],
                "cardinality": "many_to_one",
            }
        ],
        "table_groups": [{
            "schema_name": "public",
            "name": "01 Party identity",
            "note": "People and organisations with supplier roles kept separate.",
            "table_names": ["party.parties"],
        }],
    }
    schema["enums"] = list(
        {"schema_name": "public", "name": f"synthetic_enum_{index}",
         "note": "Synthetic detail. " * 500, "values": [{"name": "value"}]}
        for index in range(70)
    )
    examples = {
        "party.parties": [{
            "key": "aster-synthetic-party",
            "values": {
                "id": "0195f4b0-7c00-7000-8000-000000006810",
                "legal_name": "Aster Synthetic Supplies Ltd",
            },
        }],
        "procurement.supplier_roles": [{
            "key": "aster-synthetic-supplier-role",
            "values": {
                "id": "0195f4b0-7c00-7000-8000-000000006811",
                "party_id": "0195f4b0-7c00-7000-8000-000000006810",
            },
        }],
    }
    version = {
        "title": "Initial supplier foundation",
        "description": "Synthetic supplier and party records for a governed example.",
        "change_reason": "Establish the first documented database baseline.",
    }
    default_write = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Default DBML governance", "access_level": "write"},
    )
    assert default_write.status_code == 201, default_write.text
    assert "dbml.read" in default_write.json()["capabilities"]
    assert "dbml.propose" in default_write.json()["capabilities"]
    assert "dbml.write" not in default_write.json()["capabilities"]
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tool_names = {tool.name for tool in (await session.list_tools()).tools}
                assert {
                    "preview_canonical_dbml_schema",
                    "read_canonical_dbml_database",
                    "list_dbml_table_governance",
                    "create_canonical_dbml_database",
                    "update_canonical_dbml_database",
                } <= tool_names
                preview = await session.call_tool(
                    "preview_canonical_dbml_schema",
                    {"schema": schema, "examples": examples, "version": version},
                )
                assert preview.structuredContent["tableCount"] == 2
                assert preview.structuredContent["sourceByteCount"] > 512_000
                assert preview.structuredContent["exampleCount"] == 2
                assert preview.structuredContent["governance"]["unclassifiedTableCount"] == 2
                assert preview.structuredContent["examplesSha256"].startswith("sha256:")
                assert "Table procurement.supplier_roles" in preview.structuredContent["canonicalDbml"]
                invalid_reference = await session.call_tool(
                    "preview_canonical_dbml_schema",
                    {
                        "schema": schema,
                        "examples": {"procurement.supplier_roles": examples["procurement.supplier_roles"]},
                    },
                )
                assert invalid_reference.isError
                assert "references a missing" in invalid_reference.content[0].text
                duplicate_key = await session.call_tool(
                    "preview_canonical_dbml_schema",
                    {
                        "schema": schema,
                        "examples": {
                            "party.parties": [
                                examples["party.parties"][0],
                                {
                                    "key": "duplicate-party-id",
                                    "values": examples["party.parties"][0]["values"],
                                },
                            ],
                        },
                    },
                )
                assert duplicate_key.isError
                assert "duplicates unique value" in duplicate_key.content[0].text

                create_args = {
                    "board_id": board["id"],
                    "expected_board_revision": 0,
                    "schema": schema,
                    "examples": examples,
                    "version": version,
                    "idempotency_key": "foundation-dbml-create-v1",
                }
                created = await session.call_tool("create_canonical_dbml_database", create_args)
                assert not created.isError
                repeated = await session.call_tool("create_canonical_dbml_database", create_args)
                assert not repeated.isError
                assert repeated.structuredContent["entity"]["id"] == created.structuredContent["entity"]["id"]
                database_id = created.structuredContent["data"]["database_model_object_id"]
                database_node_id = created.structuredContent["entity"]["id"]
                current = await session.call_tool(
                    "read_canonical_dbml_database",
                    {"database_model_object_id": database_id},
                )
                assert current.structuredContent["versionSequence"] == 1
                assert current.structuredContent["versionTitle"] == version["title"]
                assert current.structuredContent["exampleCount"] == 2
                assert current.structuredContent["examples"] == examples
                original_group = current.structuredContent["tableGroups"][0]
                assert original_group["name"] == "01 Party identity"
                assert original_group["model_object_id"]
                async with SessionLocal() as inspection:
                    original_group_node_id = await inspection.scalar(
                        select(CanvasNode.id).where(
                            CanvasNode.model_object_id == UUID(original_group["model_object_id"]),
                            CanvasNode.deleted_at.is_(None),
                        )
                    )
                    original_edge_id = await inspection.scalar(
                        select(CanvasEdge.id).where(
                            CanvasEdge.board_id == UUID(board["id"]),
                            CanvasEdge.deleted_at.is_(None),
                        )
                    )
                assert original_group_node_id is not None
                assert original_edge_id is not None
                governance_page = await session.call_tool(
                    "list_dbml_table_governance",
                    {"database_model_object_id": database_id, "classification": "unclassified", "limit": 1},
                )
                assert not governance_page.isError
                assert governance_page.structuredContent["page"]["returned"] == 1
                assert governance_page.structuredContent["page"]["total"] == 2
                assert governance_page.structuredContent["page"]["nextCursor"] == 1
                updated = await session.call_tool(
                    "update_canonical_dbml_database",
                    {
                        "database_node_id": database_node_id,
                        "expected_database_revision": current.structuredContent["databaseRevision"],
                        "board_revision": current.structuredContent["boardRevision"],
                        "patch": {
                            "description": "Accepted shared supplier and item foundations.",
                            "table_groups": [{**original_group, "name": "Party identity"}],
                        },
                        "version": {
                            "title": "Accepted supplier foundation",
                            "description": "The same examples are retained.",
                            "change_reason": "Record acceptance without replacing example data.",
                        },
                        "idempotency_key": "foundation-dbml-update-v2",
                    },
                )
                assert not updated.isError
                preserved = await session.call_tool(
                    "read_canonical_dbml_database",
                    {"database_model_object_id": database_id},
                )
                assert preserved.structuredContent["versionSequence"] == 2
                assert preserved.structuredContent["exampleCount"] == 2
                assert preserved.structuredContent["examples"] == examples
                assert preserved.structuredContent["tableGroups"] == [
                    {**original_group, "name": "Party identity"}
                ]
                assert preserved.structuredContent["schema"]["tables"] == current.structuredContent["schema"]["tables"]
                assert [
                    (item["fromTable"], item["fromColumns"], item["toTable"], item["toColumns"])
                    for item in preserved.structuredContent["schema"]["relationships"]
                ] == [
                    (item["fromTable"], item["fromColumns"], item["toTable"], item["toColumns"])
                    for item in current.structuredContent["schema"]["relationships"]
                ]
                async with SessionLocal() as inspection:
                    renamed_group_node_id = await inspection.scalar(
                        select(CanvasNode.id).where(
                            CanvasNode.model_object_id == UUID(original_group["model_object_id"]),
                            CanvasNode.deleted_at.is_(None),
                        )
                    )
                    renamed_edge_id = await inspection.scalar(
                        select(CanvasEdge.id).where(
                            CanvasEdge.board_id == UUID(board["id"]),
                            CanvasEdge.deleted_at.is_(None),
                        )
                    )
                assert renamed_group_node_id == original_group_node_id
                assert renamed_edge_id == original_edge_id
                stale = await session.call_tool(
                    "update_canonical_dbml_database",
                    {
                        "database_node_id": database_node_id,
                        "expected_database_revision": current.structuredContent["databaseRevision"],
                        "board_revision": current.structuredContent["boardRevision"],
                        "patch": {"table_groups": [{**original_group, "name": "Stale name"}]},
                        "idempotency_key": "foundation-dbml-stale-group-rename",
                    },
                )
                assert stale.isError

                replacement_examples = {
                    **examples,
                    "party.parties": [{
                        "key": "replacement-synthetic-party",
                        "values": {
                            "id": "0195f4b0-7c00-7000-8000-000000006812",
                            "legal_name": "Replacement Synthetic Supplier Ltd",
                        },
                    }],
                    "procurement.supplier_roles": [{
                        "key": "replacement-synthetic-supplier-role",
                        "values": {
                            "id": "0195f4b0-7c00-7000-8000-000000006813",
                            "party_id": "0195f4b0-7c00-7000-8000-000000006812",
                        },
                    }],
                }
                replaced = await session.call_tool(
                    "update_canonical_dbml_database",
                    {
                        "database_node_id": database_node_id,
                        "expected_database_revision": preserved.structuredContent["databaseRevision"],
                        "board_revision": preserved.structuredContent["boardRevision"],
                        "patch": {},
                        "examples": replacement_examples,
                        "version": {
                            "title": "Replacement example snapshot",
                            "description": "A complete replacement of the synthetic rows.",
                            "change_reason": "Prove deliberate snapshot replacement.",
                        },
                        "idempotency_key": "foundation-dbml-update-v3",
                    },
                )
                assert not replaced.isError
                final = await session.call_tool(
                    "read_canonical_dbml_database",
                    {"database_model_object_id": database_id},
                )
                assert final.structuredContent["versionSequence"] == 3
                assert final.structuredContent["versionTitle"] == "Replacement example snapshot"
                assert final.structuredContent["examples"] == replacement_examples

    async with SessionLocal() as session:
        versions = int(
            await session.scalar(
                select(func.count(DbmlVersion.id)).where(
                    DbmlVersion.database_model_object_id == UUID(database_id)
                )
            )
            or 0
        )
        assert versions == 3
        table_nodes = list(await session.scalars(
            select(CanvasNode).join(Board, Board.id == CanvasNode.board_id).where(
                Board.project_id == UUID(project["id"]),
                CanvasNode.node_type == "dbmlTable",
                CanvasNode.deleted_at.is_(None),
            )
        ))
        example_counts = {
            str(node.payload.get("dbmlQualifiedName")): len(node.payload.get("dbmlExampleRows") or [])
            for node in table_nodes
        }
        assert example_counts == {"party.parties": 1, "procurement.supplier_roles": 1}


async def test_mcp_dbml_proposal_is_inert_until_approved(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Governed DBML modeller",
            "access_level": "propose",
            "expires_in_days": 30,
            "capabilities": ["dbml.propose"],
        },
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await mcp_session(
        project["id"], token_response.json()["raw_token"]
    )
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool(
                    "create_canonical_dbml_database",
                    {
                        "board_id": board["id"],
                        "expected_board_revision": 0,
                        "schema": {
                            "name": "Reviewed foundation data",
                            "dialect": "postgres",
                            "tables": [{
                                "schema_name": "party",
                                "name": "parties",
                                "columns": [{
                                    "name": "id",
                                    "data_type": "uuid",
                                    "primary_key": True,
                                    "not_null": True,
                                }],
                            }],
                        },
                        "examples": {
                            "party.parties": [{
                                "key": "reviewed-party",
                                "values": {"id": "0195f4b0-7c00-7000-8000-000000006814"},
                            }],
                        },
                        "version": {
                            "title": "Reviewed foundation baseline",
                            "description": "One synthetic reviewed party.",
                            "change_reason": "Submit the documented baseline for approval.",
                        },
                        "idempotency_key": "reviewed-foundation-dbml-v1",
                    },
                )
                assert not proposed.isError
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]

    async with SessionLocal() as session:
        before = int(await session.scalar(select(func.count(DbmlVersion.id)).where(
            DbmlVersion.project_id == UUID(project["id"]),
        )) or 0)
    assert before == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Canonical schema reviewed."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applied"
    async with SessionLocal() as session:
        after = int(await session.scalar(select(func.count(DbmlVersion.id)).where(
            DbmlVersion.project_id == UUID(project["id"]),
        )) or 0)
        assert after == 1
        version = await session.scalar(select(DbmlVersion).where(
            DbmlVersion.project_id == UUID(project["id"]),
        ))
        assert version is not None
        assert version.title == "Reviewed foundation baseline"
        assert version.examples["party.parties"][0]["id"] == "reviewed-party"


async def test_mcp_organizes_boards_and_items_in_native_folders_with_stale_state_protection(
    client: AsyncClient, auth: dict[str, str]
):
    project, board = await create_project_board(client, auth)
    second_board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Operations"},
    )
    assert second_board_response.status_code == 201, second_board_response.text
    second_board = second_board_response.json()
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Folder organiser",
            "access_level": "write",
            "capabilities": [
                "boards.read", "boards.write", "objects.read", "objects.write",
            ],
        },
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await mcp_session(
        project["id"], token_response.json()["raw_token"]
    )
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert {
                    "read_project_folders", "organize_board_folders",
                    "organize_item_folders",
                } <= tools
                created_item = await session.call_tool("create_model_object", {
                    "name": "Supplier master", "object_type": "data_object",
                    "idempotency_key": "folder-item-create",
                })
                assert not created_item.isError, created_item.content
                item_id = created_item.structuredContent["modelObject"]["id"]

                board_state = await session.call_tool(
                    "read_project_folders", {"surface": "boards"}
                )
                initial_board_sha = board_state.structuredContent["stateSha256"]
                organized_boards = await session.call_tool("organize_board_folders", {
                    "folders": [
                        {"key": "delivery", "name": "Delivery", "sort_order": 0},
                        {
                            "key": "p2p", "name": "Procure to Pay",
                            "parent_key": "delivery", "sort_order": 0,
                        },
                    ],
                    "assignments": [
                        {"board_id": board["id"], "folder_key": "p2p"},
                        {"board_id": second_board["id"], "folder_key": None},
                    ],
                    "expected_state_sha256": initial_board_sha,
                    "idempotency_key": "organize-board-folders-v1",
                })
                assert not organized_boards.isError, organized_boards.content
                next_board_state = await session.call_tool(
                    "read_project_folders", {"surface": "boards"}
                )
                board_folders = {
                    folder["name"]: folder
                    for folder in next_board_state.structuredContent["folders"]
                }
                board_assignments = {
                    assignment["id"]: assignment
                    for assignment in next_board_state.structuredContent["assignments"]
                }
                assert board_folders["Procure to Pay"]["parentFolderId"] == board_folders["Delivery"]["id"]
                assert board_assignments[board["id"]]["folderId"] == board_folders["Procure to Pay"]["id"]
                assert board_assignments[second_board["id"]]["folderId"] is None

                stale = await session.call_tool("organize_board_folders", {
                    "folders": [{"key": "delivery", "name": "Delivery"}],
                    "assignments": [{"board_id": board["id"], "folder_key": "delivery"}],
                    "expected_state_sha256": initial_board_sha,
                    "idempotency_key": "organize-board-folders-stale",
                })
                assert stale.isError
                assert "stale board-folder state" in stale.content[0].text

                item_state = await session.call_tool(
                    "read_project_folders", {"surface": "items"}
                )
                organized_items = await session.call_tool("organize_item_folders", {
                    "folders": [
                        {"key": "masters", "name": "Master data", "sort_order": 0},
                        {
                            "key": "suppliers", "name": "Suppliers",
                            "parent_key": "masters", "sort_order": 0,
                        },
                    ],
                    "assignments": [{"item_id": item_id, "folder_key": "suppliers"}],
                    "expected_state_sha256": item_state.structuredContent["stateSha256"],
                    "idempotency_key": "organize-item-folders-v1",
                })
                assert not organized_items.isError, organized_items.content
                next_item_state = await session.call_tool(
                    "read_project_folders", {"surface": "items"}
                )
                item_folders = {
                    folder["name"]: folder
                    for folder in next_item_state.structuredContent["folders"]
                }
                item_assignments = {
                    assignment["id"]: assignment
                    for assignment in next_item_state.structuredContent["assignments"]
                }
                assert item_folders["Suppliers"]["parentFolderId"] == item_folders["Master data"]["id"]
                assert item_assignments[item_id]["folderId"] == item_folders["Suppliers"]["id"]

                stale_items = await session.call_tool("organize_item_folders", {
                    "folders": [{"key": "masters", "name": "Master data"}],
                    "assignments": [{"item_id": item_id, "folder_key": "masters"}],
                    "expected_state_sha256": item_state.structuredContent["stateSha256"],
                    "idempotency_key": "organize-item-folders-stale",
                })
                assert stale_items.isError
                assert "stale item-folder state" in stale_items.content[0].text


async def test_item_folder_proposal_is_inert_until_approved(
    client: AsyncClient, auth: dict[str, str]
):
    project, _board = await create_project_board(client, auth)
    async with SessionLocal() as session:
        item = ModelObject(
            project_id=UUID(project["id"]),
            object_type="data_object",
            name="Material master",
            metadata_values={},
        )
        session.add(item)
        await session.commit()
        item_id = item.id

    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Governed folder organiser",
            "access_level": "propose",
            "capabilities": ["objects.read", "objects.propose"],
        },
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await mcp_session(
        project["id"], token_response.json()["raw_token"]
    )
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                state = await session.call_tool(
                    "read_project_folders", {"surface": "items"}
                )
                proposed = await session.call_tool("organize_item_folders", {
                    "folders": [{"key": "materials", "name": "Materials"}],
                    "assignments": [{"item_id": str(item_id), "folder_key": "materials"}],
                    "expected_state_sha256": state.structuredContent["stateSha256"],
                    "idempotency_key": "propose-item-folder-v1",
                })
                assert not proposed.isError, proposed.content
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]

    async with SessionLocal() as session:
        before_folder = await session.scalar(select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == UUID(project["id"]),
            ModelObjectFolder.name == "Materials",
        ))
        before_item = await session.get(ModelObject, item_id)
        assert before_folder is None
        assert before_item is not None and before_item.folder_id is None

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Folder structure reviewed."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applied"
    async with SessionLocal() as session:
        folder = await session.scalar(select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == UUID(project["id"]),
            ModelObjectFolder.name == "Materials",
        ))
        moved_item = await session.get(ModelObject, item_id)
        assert folder is not None
        assert moved_item is not None and moved_item.folder_id == folder.id
