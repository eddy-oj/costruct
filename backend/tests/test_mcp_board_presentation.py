from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.mcp_board_presentation import validate_board_presentation_patch
from app.mcp_policy import default_capabilities, validate_capabilities
from app.models import Board, CanvasEdge, CanvasNode, ModelObject, Project


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def _project_board(client: AsyncClient, auth: dict[str, str]):
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Board review", "description": ""})).json()
    board = (await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "ERP Data Model"})).json()
    return project, board


async def _token(client: AsyncClient, auth: dict[str, str], project_id: str, capabilities: list[str]):
    response = await client.post(f"/api/v1/projects/{project_id}/mcp-tokens", headers=auth, json={
        "name": "Board presentation test", "access_level": "write", "capabilities": capabilities,
    })
    assert response.status_code == 201, response.text
    return response.json()["raw_token"]


async def _session(project_id: str, token: str):
    http = AsyncClient(transport=ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"})
    return http, streamable_http_client(f"http://localhost:8000/mcp/{project_id}/mcp", http_client=http)


def test_presentation_patch_validation_is_closed_and_bounded():
    assert "boards.presentation.write" not in default_capabilities("write")
    assert validate_capabilities("write", ["boards.presentation.write"]) == ["boards.presentation.write"]
    with pytest.raises(ValueError, match="exceed"):
        validate_capabilities("propose", ["boards.presentation.write"])
    with pytest.raises(ValueError, match="Unsupported"):
        validate_board_presentation_patch([{"kind": "replace_board", "nodes": []}])
    with pytest.raises(ValueError, match="allowed range"):
        validate_board_presentation_patch([{"kind": "set_camera", "focusX": 0, "focusY": 0, "zoom": float("nan")}])
    assert validate_board_presentation_patch([{"kind": "set_camera", "focusX": 0, "focusY": 0, "zoom": 0.02}])[0]["zoom"] == 0.02
    with pytest.raises(ValueError, match="allowed range"):
        validate_board_presentation_patch([{"kind": "set_camera", "focusX": 0, "focusY": 0, "zoom": 0.019}])
    with pytest.raises(ValueError, match="only geometry"):
        validate_board_presentation_patch([{"kind": "edit_annotation", "node_id": str(UUID(int=1)), "expected_node_revision": 0, "payload": {"modelObjectReference": True}}])
    with pytest.raises(ValueError, match="Board name"):
        validate_board_presentation_patch([{"kind": "set_board_name", "name": " "}])
    with pytest.raises(ValueError, match="allowed range"):
        validate_board_presentation_patch([{"kind": "edit_annotation", "node_id": str(UUID(int=1)), "expected_node_revision": 0, "font_size": 100}])
    with pytest.raises(ValueError, match="text_align"):
        validate_board_presentation_patch([{"kind": "edit_annotation", "node_id": str(UUID(int=1)), "expected_node_revision": 0, "text_align": "justify"}])
    assert validate_board_presentation_patch([{
        "kind": "edit_model_object_placement", "node_id": str(UUID(int=1)),
        "expected_node_revision": 0, "text": "Who can act here?", "font_size": 16,
    }])[0]["text"] == "Who can act here?"
    assert validate_board_presentation_patch([{
        "kind": "delete_connector", "edge_id": str(UUID(int=2)), "expected_edge_revision": 0,
    }])[0]["edge_id"] == str(UUID(int=2))


async def test_text_annotation_font_size_can_be_set_without_enlarging_other_content(client: AsyncClient, auth: dict[str, str]):
    project, board = await _project_board(client, auth)
    async with SessionLocal() as database:
        note = CanvasNode(
            board_id=UUID(board["id"]), node_type="text", x=0, y=0,
            width=600, height=200, label={"text": "Review", "fontSize": 14},
            payload={}, layer_index=0,
        )
        database.add(note)
        await database.commit()
        note_id = str(note.id)

    token = await _token(client, auth, project["id"], ["boards.presentation.write", "boards.read"])
    http, transport = await _session(project["id"], token)
    async with http:
        async with transport as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                changed = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": board["revision"],
                    "operations": [{"kind": "edit_annotation", "node_id": note_id,
                                    "expected_node_revision": 0, "font_size": 16, "text_align": "left"}],
                    "idempotency_key": "readable-review-text",
                })
                assert not changed.isError, changed.content
                snapshot = await session.call_tool("get_board_snapshot", {"board_id": board["id"]})
                text = next(item for item in snapshot.structuredContent["nodes"] if item["id"] == note_id)
                assert text["label"]["fontSize"] == 16
                assert text["label"]["textAlign"] == "left"


async def test_model_object_placement_and_ordinary_connector_can_be_repaired(client: AsyncClient, auth: dict[str, str]):
    project, board = await _project_board(client, auth)
    async with SessionLocal() as database:
        item = ModelObject(
            project_id=UUID(project["id"]), object_type="architecturecomponent",
            name="Platform identity", metadata_values={"boundary": "platform"},
        )
        database.add(item)
        await database.flush()
        placement = CanvasNode(
            board_id=UUID(board["id"]), node_type="icon", model_object_id=item.id,
            x=0, y=0, width=250, height=135, label={"text": "Identity"},
            payload={"modelObjectReference": True, "modelObjectType": "architecturecomponent"},
            layer_index=0,
        )
        other = CanvasNode(
            board_id=UUID(board["id"]), node_type="text", x=500, y=0, width=250, height=135,
            label={"text": "Other"}, payload={}, layer_index=0,
        )
        database.add_all([placement, other])
        await database.flush()
        connector = CanvasEdge(
            board_id=UUID(board["id"]), source_node_id=placement.id, target_node_id=other.id,
            source={"x": 250, "y": 68}, target={"x": 500, "y": 68}, waypoints=[],
            routing="straight", style={"stroke": "#334155"}, label="Old route", directed=True,
            rewirable=True, sort_order=0,
        )
        database.add(connector)
        await database.commit()
        placement_id, connector_id = str(placement.id), str(connector.id)

    token = await _token(client, auth, project["id"], ["boards.presentation.write", "boards.read"])
    http, transport = await _session(project["id"], token)
    async with http:
        async with transport as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                changed = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": board["revision"],
                    "operations": [
                        {"kind": "edit_model_object_placement", "node_id": placement_id,
                         "expected_node_revision": 0, "text": "Who can administer the Platform?",
                         "font_size": 16, "x": 40},
                        {"kind": "delete_connector", "edge_id": connector_id, "expected_edge_revision": 0},
                    ],
                    "idempotency_key": "repair-architecture-card",
                })
                assert not changed.isError, changed.content
                assert changed.structuredContent["deletedEdgeIds"] == [connector_id]
                snapshot = await session.call_tool("get_board_snapshot", {"board_id": board["id"]})
                node = next(item for item in snapshot.structuredContent["nodes"] if item["id"] == placement_id)
                assert node["label"]["text"] == "Who can administer the Platform?"
                assert node["label"]["fontSize"] == 16
                assert node["x"] == 40
                assert all(item["id"] != connector_id for item in snapshot.structuredContent["edges"])


async def test_board_presentation_is_opt_in_atomic_and_revision_guarded(client: AsyncClient, auth: dict[str, str]):
    project, board = await _project_board(client, auth)
    existing = await client.post("/api/v1/boards", headers=auth, json={
        "project_id": project["id"], "name": "Already in use",
    })
    assert existing.status_code == 201
    layer_ids = [str(UUID(int=101)), str(UUID(int=102))]
    patched = await client.patch(f"/api/v1/boards/{board['id']}", headers=auth, json={
        "layers": [
            {"id": layer_ids[0], "name": "Client Cell", "isDefault": True},
            {"id": layer_ids[1], "name": "Overview", "hidden": True},
        ],
        "camera": {"focusX": 0, "focusY": 10000, "zoom": 0.2, "panX": 400, "panY": -200, "pitch": 0.7, "yaw": 1},
    })
    assert patched.status_code == 200, patched.text
    starting_revision = patched.json()["revision"]
    async with SessionLocal() as database:
        owner_project = await database.get(Project, UUID(project["id"]))
        other_project = Project(name="Other project", owner_id=owner_project.owner_id, organization_id=owner_project.organization_id)
        database.add(other_project)
        await database.flush()
        unrelated_board = Board(project_id=other_project.id, name="Other board", camera={}, layers=[])
        database.add(unrelated_board)
        image = CanvasNode(
            board_id=UUID(board["id"]), node_type="image", x=0, y=0, width=900,
            height=560, label={"text": "Review"}, payload={"src": "data:image/png;base64,AA=="},
            layer_index=0,
        )
        protected = CanvasNode(
            board_id=UUID(board["id"]), node_type="dbmlTable", x=300, y=300,
            label={"text": "party.parties"}, payload={}, layer_index=0,
        )
        database.add_all([image, protected])
        await database.commit()
        image_id, protected_id = str(image.id), str(protected.id)
        other_board = {"id": str(unrelated_board.id), "revision": unrelated_board.revision}

    ordinary_token = await _token(client, auth, project["id"], ["boards.read", "canvas.write"])
    http, transport = await _session(project["id"], ordinary_token)
    async with http:
        async with transport as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert "apply_board_presentation_patch" not in {tool.name for tool in (await session.list_tools()).tools}

    token = await _token(client, auth, project["id"], ["boards.read", "boards.presentation.write"])
    http, transport = await _session(project["id"], token)
    async with http:
        async with transport as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert "apply_board_presentation_patch" in {tool.name for tool in (await session.list_tools()).tools}
                cross_project = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": other_board["id"], "expected_board_revision": other_board["revision"],
                    "operations": [{"kind": "set_camera", "focusX": 1, "focusY": 2, "zoom": 1}],
                    "idempotency_key": "cross-project-rejected",
                })
                assert cross_project.isError
                request = {
                    "board_id": board["id"], "expected_board_revision": starting_revision,
                    "operations": [
                        {"kind": "edit_annotation", "node_id": image_id, "expected_node_revision": 0, "layer_index": 1, "x": 80, "y": 90, "decorative": True},
                        {"kind": "set_layer", "layer_id": layer_ids[1], "hidden": False, "default": True},
                        {"kind": "set_layer", "layer_id": layer_ids[0], "hidden": True},
                        {"kind": "set_camera", "focusX": 530, "focusY": 370, "zoom": 1},
                        {"kind": "set_board_name", "name": "Target Platform & Data Architecture"},
                    ],
                    "idempotency_key": "show-review-overview",
                }
                saved = await session.call_tool("apply_board_presentation_patch", request)
                assert not saved.isError, saved.content
                revision = saved.structuredContent["boardRevision"]
                assert revision == starting_revision + 1
                assert saved.structuredContent["changedNodeIds"] == [image_id]
                replay = await session.call_tool("apply_board_presentation_patch", request)
                assert replay.structuredContent["boardRevision"] == revision
                stale = await session.call_tool("apply_board_presentation_patch", {**request, "idempotency_key": "stale"})
                assert stale.isError

                failed = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "operations": [
                        {"kind": "edit_annotation", "node_id": image_id, "expected_node_revision": 1, "x": 999},
                        {"kind": "edit_annotation", "node_id": protected_id, "expected_node_revision": 0, "x": 999},
                    ],
                    "idempotency_key": "protected-rollback",
                })
                assert failed.isError
                snapshot = await session.call_tool("get_board_snapshot", {"board_id": board["id"]})
                assert snapshot.structuredContent["board"]["revision"] == revision
                image_after = next(node for node in snapshot.structuredContent["nodes"] if node["id"] == image_id)
                protected_after = next(node for node in snapshot.structuredContent["nodes"] if node["id"] == protected_id)
                assert (image_after["x"], image_after["layer_index"]) == (80, 1)
                assert image_after["payload"]["decorative"] is True
                assert protected_after["x"] == 300
                assert snapshot.structuredContent["board"]["layers"][1]["isDefault"] is True
                assert snapshot.structuredContent["board"]["name"] == "Target Platform & Data Architecture"
                assert snapshot.structuredContent["board"]["camera"]["focusY"] == 370
                assert snapshot.structuredContent["board"]["camera"]["panX"] == 0
                assert snapshot.structuredContent["board"]["camera"]["panY"] == 0
                assert snapshot.structuredContent["board"]["camera"]["pitch"] == pytest.approx(3.141592653589793 / 2)
                assert snapshot.structuredContent["board"]["camera"]["yaw"] == 0

                no_op = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "operations": [{"kind": "set_camera", "focusX": 530, "focusY": 370, "zoom": 1}],
                    "idempotency_key": "no-op-camera",
                })
                assert not no_op.isError
                assert no_op.structuredContent["boardRevision"] == revision

                duplicate_name = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "operations": [{"kind": "set_board_name", "name": "Already in use"}],
                    "idempotency_key": "reject-duplicate-name",
                })
                assert duplicate_name.isError

                deleted = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "operations": [{"kind": "delete_annotation", "node_id": image_id, "expected_node_revision": 1}],
                    "idempotency_key": "remove-duplicate",
                })
                assert not deleted.isError
                assert deleted.structuredContent["deletedNodeIds"] == [image_id]
                assert deleted.structuredContent["boardRevision"] == revision + 1

    async with SessionLocal() as database:
        saved_board = await database.get(Board, UUID(board["id"]))
        assert saved_board.revision == starting_revision + 2
        saved_image = await database.scalar(select(CanvasNode).where(CanvasNode.id == UUID(image_id)))
        assert saved_image.deleted_at is not None


async def test_multi_annotation_changes_are_revisioned_and_managed_content_is_protected(client: AsyncClient, auth: dict[str, str]):
    project, board = await _project_board(client, auth)
    async with SessionLocal() as database:
        images = [CanvasNode(
            board_id=UUID(board["id"]), node_type="image", x=index * 100, y=0,
            width=800, height=500, label={"text": f"Image {index}"}, payload={"src": "data:image/png;base64,AA=="},
            layer_index=0,
        ) for index in range(3)]
        managed = CanvasNode(
            board_id=UUID(board["id"]), node_type="text", x=0, y=600,
            width=400, height=100, label={"text": "Managed"},
            payload={"_costruct_mcp_architecture": {"architectureKey": "core"}}, layer_index=0,
        )
        database.add_all([*images, managed])
        await database.commit()
        image_ids = [str(item.id) for item in images]
        managed_id = str(managed.id)

    token = await _token(client, auth, project["id"], ["boards.presentation.write", "boards.read"])
    http, transport = await _session(project["id"], token)
    async with http:
        async with transport as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                two_changes = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": board["revision"],
                    "operations": [
                        {"kind": "edit_annotation", "node_id": image_ids[0], "expected_node_revision": 0, "x": 25},
                        {"kind": "edit_annotation", "node_id": image_ids[1], "expected_node_revision": 0, "x": 125},
                    ],
                    "idempotency_key": "two-annotation-edits",
                })
                assert not two_changes.isError, two_changes.content
                assert two_changes.structuredContent["changedNodeIds"] == image_ids[:2]
                assert two_changes.structuredContent["boardRevision"] == board["revision"] + 1

                one_change = await session.call_tool("apply_board_presentation_patch", {
                    "board_id": board["id"], "expected_board_revision": board["revision"] + 1,
                    "operations": [
                        {"kind": "edit_annotation", "node_id": image_ids[0], "expected_node_revision": 1, "x": 50},
                        {"kind": "edit_annotation", "node_id": image_ids[2], "expected_node_revision": 0, "x": 200},
                    ],
                    "idempotency_key": "change-followed-by-noop",
                })
                assert not one_change.isError, one_change.content
                assert one_change.structuredContent["changedNodeIds"] == image_ids[:1]
                assert one_change.structuredContent["boardRevision"] == board["revision"] + 2

                for kind in ("edit_annotation", "delete_annotation"):
                    protected = await session.call_tool("apply_board_presentation_patch", {
                        "board_id": board["id"], "expected_board_revision": board["revision"] + 2,
                        "operations": [{
                            "kind": kind, "node_id": managed_id, "expected_node_revision": 0,
                            **({"text": "Changed"} if kind == "edit_annotation" else {}),
                        }],
                        "idempotency_key": f"reject-managed-{kind}",
                    })
                    assert protected.isError

                snapshot = await session.call_tool("get_board_snapshot", {"board_id": board["id"]})
                assert snapshot.structuredContent["board"]["revision"] == board["revision"] + 2
                nodes = {node["id"]: node for node in snapshot.structuredContent["nodes"]}
                assert [nodes[item]["revision"] for item in image_ids] == [2, 1, 0]
                assert [nodes[item]["x"] for item in image_ids] == [50, 125, 200]
                assert nodes[managed_id]["label"]["text"] == "Managed"
