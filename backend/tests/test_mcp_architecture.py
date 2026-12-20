from __future__ import annotations

import asyncio
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.mcp_architecture import MANAGED_MARKER_KEY, validate_architecture_payload
from app.models import (
    Board,
    CanvasEdge,
    CanvasNode,
    Organization,
    Project,
    ProjectDocument,
    ProjectMembership,
    ProjectVersion,
)


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def create_project(client: AsyncClient, auth: dict[str, str]) -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Architecture MCP project", "description": "Governed architecture"},
    )
    assert response.status_code == 201, response.text
    return response.json()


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
            "name": f"Architecture {access_level}",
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


def architecture_args(
    *,
    idempotency_key: str,
    board_revision: int | None = None,
    spec_sha256: str | None = None,
) -> dict:
    return {
        "architecture_key": "s02.supply-chain-trust-flow",
        "board_name": "S02 — CI/CD and Supply-Chain Trust Flow",
        "expected_board_revision": board_revision,
        "expected_spec_sha256": spec_sha256,
        "document_title": "S02 supply-chain trust architecture",
        "document_markdown": (
            "# Trust flow\n\nEvery release is built twice, signed, verified, and promoted by digest."
        ),
        "idempotency_key": idempotency_key,
        "nodes": [
            {
                "external_key": "trust-boundary",
                "semantic_intent": "canvas_annotation",
                "node_type": "container",
                "label": "Trusted release boundary",
                "label_config": {"anchor": "header", "fontSize": 16},
                "x": 40,
                "y": 40,
                "width": 760,
                "height": 300,
                "style": {"fill": "#f8fafc", "stroke": "#334155", "strokeWidth": 2},
                "payload": {"classification": "metadata-only", "visualGroup": False},
                "layer_index": 2,
                "lift": -1,
                "locked": False,
                "hidden": False,
                "sort_order": 10,
            },
            {
                "external_key": "build",
                "semantic_intent": "canvas_annotation",
                "node_type": "rect",
                "label": "Reproducible build",
                "label_config": {"anchor": "inside", "fontSize": 14},
                "x": 90,
                "y": 130,
                "width": 240,
                "height": 100,
                "style": {"fill": "#dbeafe", "stroke": "#2563eb"},
                "payload": {
                    "controlIds": ["S02.2-BUILD"],
                    "presentationStatus": {
                        "label": "DRAFT MAP LINKED",
                        "fill": "#315fba",
                        "stroke": "#5c82c7",
                        "textColor": "#ffffff",
                        "fontSize": 14,
                        "placement": "bottom-left",
                        "source": "derived",
                        "managedAppearance": {
                            "fill": "#315fba",
                            "stroke": "#5c82c7",
                            "textColor": "#ffffff",
                            "fontSize": 14,
                            "placement": "bottom-left",
                        },
                    },
                },
                "layer_index": 2,
                "lift": 0,
                "parent_key": "trust-boundary",
                "locked": False,
                "hidden": False,
                "sort_order": 20,
            },
            {
                "external_key": "verify",
                "semantic_intent": "canvas_annotation",
                "node_type": "rect",
                "label": "Independent verification",
                "label_config": {"anchor": "inside", "fontSize": 14},
                "x": 450,
                "y": 130,
                "width": 260,
                "height": 100,
                "style": {"fill": "#dcfce7", "stroke": "#16a34a"},
                "payload": {"controlIds": ["S02.2-VERIFY"]},
                "layer_index": 2,
                "lift": 0,
                "parent_key": "trust-boundary",
                "locked": True,
                "hidden": False,
                "sort_order": 30,
            },
        ],
        "edges": [
            {
                "external_key": "build-to-verify",
                "source_key": "build",
                "target_key": "verify",
                "source": {"port": "right", "offset": 0.5},
                "target": {"port": "left", "offset": 0.5},
                "waypoints": [{"x": 390, "y": 180}],
                "routing": "smoothstep",
                "style": {"stroke": "#475569", "strokeWidth": 2, "manualRoute": True},
                "label": "attested inputs",
                "directed": True,
                "rewirable": False,
                "sort_order": 40,
            },
        ],
    }


def canonical_args(args: dict) -> dict:
    value = deepcopy(args)
    value.pop("idempotency_key")
    return validate_architecture_payload(value)


async def test_architecture_capability_is_narrow_and_proposal_first(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Invalid architecture elevation",
            "access_level": "read",
            "capabilities": ["architecture.propose"],
        },
    )
    assert invalid.status_code == 422

    default_write = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={"name": "Broad write defaults", "access_level": "write"},
    )
    assert default_write.status_code == 201, default_write.text
    assert "architecture.propose" in default_write.json()["capabilities"]
    assert "architecture.write" not in default_write.json()["capabilities"]

    read_token = await create_token(
        client,
        auth,
        project["id"],
        access_level="read",
        capabilities=["architecture.read"],
    )
    http_client, transport = await mcp_session(project["id"], read_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "read_managed_architecture_board",
                }

    proposal_token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["architecture.read", "architecture.propose"],
    )
    args = architecture_args(idempotency_key="architecture-proposal-1")
    http_client, transport = await mcp_session(project["id"], proposal_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                proposed = await session.call_tool("sync_managed_architecture_board", args)
                assert not proposed.isError
                assert proposed.structuredContent["requiresApproval"] is True
                proposal_id = proposed.structuredContent["proposal"]["id"]
                replay = await session.call_tool("sync_managed_architecture_board", args)
                assert replay.structuredContent["proposal"]["id"] == proposal_id
                conflict_args = deepcopy(args)
                conflict_args["document_title"] = "Different payload"
                conflict = await session.call_tool(
                    "sync_managed_architecture_board", conflict_args,
                )
                assert conflict.isError
                assert "different input" in conflict.content[0].text
                missing = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"]},
                )
                assert missing.structuredContent == {
                    "architectureKey": args["architecture_key"],
                    "found": False,
                }

    async with SessionLocal() as session:
        assert int(await session.scalar(select(func.count(Board.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(ProjectDocument.id))) or 0) == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Trust boundary reviewed."},
    )
    assert approved.status_code == 200, approved.text
    proposal = approved.json()
    mutation = proposal["result"]["mutation"]
    assert mutation["boardCreated"] is True
    assert mutation["boardRevision"] == 1
    assert mutation["projectSequence"] == 1
    assert mutation["counts"] == {"nodes": 3, "edges": 1}
    assert proposal["result"]["before_version_id"]
    assert proposal["result"]["applied_version_id"]
    assert proposal["result"]["before_version_id"] != proposal["result"]["applied_version_id"]

    async with SessionLocal() as session:
        marker = await session.get(CanvasNode, UUID(mutation["ownershipNodeId"]))
        assert marker is not None and marker.hidden and marker.locked
        assert marker.payload[MANAGED_MARKER_KEY]["boardId"] == mutation["boardId"]
        assert int(await session.scalar(select(func.count(ProjectVersion.id))) or 0) >= 2
    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    assert {item["event_type"] for item in audit.json()} >= {
        "change_proposal.created",
        "architecture.synced",
        "change_proposal.applied",
    }


async def test_direct_architecture_round_trip_preserves_ids_camera_and_unmanaged_content(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.read", "architecture.write"],
    )
    args = architecture_args(idempotency_key="architecture-direct-1")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "read_managed_architecture_board",
                    "sync_managed_architecture_board",
                }
                created = await session.call_tool("sync_managed_architecture_board", args)
                assert not created.isError, created.content
                assert created.structuredContent["projectSequence"] == 1
                replay = await session.call_tool("sync_managed_architecture_board", args)
                assert replay.structuredContent == created.structuredContent

                reused = deepcopy(args)
                reused["board_name"] = "Reused idempotency key"
                conflict = await session.call_tool("sync_managed_architecture_board", reused)
                assert conflict.isError
                assert "different input" in conflict.content[0].text

                first_read = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"], "include_sync_spec": True},
                )
                assert not first_read.isError, first_read.content
                first_view = first_read.structuredContent
                first_spec = first_view["syncSpec"]
                expected = canonical_args(args)
                expected["expected_board_revision"] = created.structuredContent["boardRevision"]
                expected["expected_spec_sha256"] = created.structuredContent["specSha256"]
                assert first_spec == expected
                first_ids = {
                    "ownership": first_view["board"]["ownershipNodeId"],
                    "document": first_view["document"]["id"],
                    "nodes": {
                        item["externalKey"]: item["id"] for item in first_view["diagram"]["nodes"]
                    },
                    "edges": {
                        item["externalKey"]: item["id"] for item in first_view["diagram"]["edges"]
                    },
                }

                camera = await client.patch(
                    f"/api/v1/boards/{created.structuredContent['boardId']}",
                    headers=auth,
                    json={"camera": {"x": 420, "y": 180, "zoom": 0.75, "pitch": 0.1}},
                )
                assert camera.status_code == 200, camera.text
                assert camera.json()["camera"] == {
                    "x": 420,
                    "y": 180,
                    "zoom": 0.75,
                    "pitch": 0.1,
                }

                before_override = await client.get(
                    f"/api/v1/boards/{created.structuredContent['boardId']}/snapshot",
                    headers=auth,
                )
                assert before_override.status_code == 200, before_override.text
                build_node = next(
                    item for item in before_override.json()["nodes"]
                    if item["id"] == first_ids["nodes"]["build"]
                )
                overridden_payload = {
                    **build_node["payload"],
                    "presentationLabelManaged": {"fontSize": 14},
                    "presentationLabelOverride": {"fontSize": 54},
                    "presentationStatusOverride": {
                        "fill": "#123456",
                        "fontSize": 16,
                        "placement": "top-right",
                    },
                }
                overridden_status = {
                    **overridden_payload["presentationStatus"],
                    **overridden_payload["presentationStatusOverride"],
                }
                overridden_payload["presentationStatus"] = overridden_status
                override = await client.post(
                    f"/api/v1/boards/{created.structuredContent['boardId']}/operations",
                    headers=auth,
                    json={
                        "clientRequestId": str(uuid4()),
                        "baseRevision": camera.json()["revision"],
                        "operations": [{
                            "entity": "node",
                            "action": "update",
                            "id": first_ids["nodes"]["build"],
                            "data": {
                                "label": {**build_node["label"], "fontSize": 54},
                                "payload": overridden_payload,
                            },
                        }],
                    },
                )
                assert override.status_code == 200, override.text

                unmanaged_id = str(uuid4())
                unmanaged = await client.post(
                    f"/api/v1/boards/{created.structuredContent['boardId']}/operations",
                    headers=auth,
                    json={
                        "clientRequestId": str(uuid4()),
                        "baseRevision": override.json()["revision"],
                        "operations": [{
                            "entity": "node",
                            "action": "create",
                            "id": unmanaged_id,
                            "data": {
                                "node_type": "text",
                                "x": 900,
                                "y": 100,
                                "width": 220,
                                "height": 60,
                                "style": {"fill": "#fff7ed"},
                                "label": {"text": "Human note", "anchor": "inside"},
                                "payload": {"owner": "human"},
                                "sort_order": 99,
                            },
                        }],
                    },
                )
                assert unmanaged.status_code == 200, unmanaged.text

                after_human = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"], "include_sync_spec": True},
                )
                assert not after_human.isError, after_human.content
                assert after_human.structuredContent["specSha256"] == first_view["specSha256"]
                update = deepcopy(after_human.structuredContent["syncSpec"])
                update["document_markdown"] += "\n\nVerification receipts are signed only after online checks."
                next(item for item in update["nodes"] if item["external_key"] == "verify")[
                    "label"
                ] = "Online policy verification"
                update["idempotency_key"] = "architecture-direct-2"
                updated = await session.call_tool("sync_managed_architecture_board", update)
                assert not updated.isError, updated.content

                second_read = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"], "include_sync_spec": True},
                )
                assert not second_read.isError, second_read.content
                second_view = second_read.structuredContent
                assert second_view["board"]["ownershipNodeId"] == first_ids["ownership"]
                assert second_view["document"]["id"] == first_ids["document"]
                assert {
                    item["externalKey"]: item["id"] for item in second_view["diagram"]["nodes"]
                } == first_ids["nodes"]
                assert {
                    item["externalKey"]: item["id"] for item in second_view["diagram"]["edges"]
                } == first_ids["edges"]
                expected_round_trip = canonical_args(update)
                expected_round_trip["expected_board_revision"] = updated.structuredContent[
                    "boardRevision"
                ]
                expected_round_trip["expected_spec_sha256"] = updated.structuredContent[
                    "specSha256"
                ]
                assert second_view["syncSpec"] == expected_round_trip

    snapshot = await client.get(
        f"/api/v1/boards/{created.structuredContent['boardId']}/snapshot",
        headers=auth,
    )
    assert snapshot.status_code == 200, snapshot.text
    human = next(item for item in snapshot.json()["nodes"] if item["id"] == unmanaged_id)
    assert human["label"] == {"text": "Human note", "anchor": "inside"}
    assert human["payload"] == {"owner": "human"}
    assert snapshot.json()["board"]["camera"] == {
        "x": 420,
        "y": 180,
        "zoom": 0.75,
        "pitch": 0.1,
    }
    managed_build = next(
        item for item in snapshot.json()["nodes"]
        if item["id"] == first_ids["nodes"]["build"]
    )
    assert managed_build["label"]["fontSize"] == 54
    assert managed_build["payload"]["presentationLabelOverride"] == {"fontSize": 54}
    assert managed_build["payload"]["presentationLabelManaged"] == {"fontSize": 14}
    assert managed_build["payload"]["presentationStatus"] == {
        "label": "DRAFT MAP LINKED",
        "fill": "#123456",
        "stroke": "#5c82c7",
        "textColor": "#ffffff",
        "fontSize": 16,
        "placement": "top-right",
        "source": "derived",
        "managedAppearance": {
            "fill": "#315fba",
            "stroke": "#5c82c7",
            "textColor": "#ffffff",
            "fontSize": 14,
            "placement": "bottom-left",
        },
    }
    assert managed_build["payload"]["presentationStatusOverride"] == {
        "fill": "#123456",
        "fontSize": 16,
        "placement": "top-right",
    }


async def test_architecture_stale_preconditions_truncation_and_delete_conflict_fail_closed(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.read", "architecture.write"],
    )
    args = architecture_args(idempotency_key="architecture-conflicts-create")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("sync_managed_architecture_board", args)
                assert not created.isError
                view = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"], "include_sync_spec": True},
                )
                spec = deepcopy(view.structuredContent["syncSpec"])

                stale_hash = deepcopy(spec)
                stale_hash["expected_spec_sha256"] = "0" * 64
                stale_hash["document_title"] = "Must roll back"
                stale_hash["idempotency_key"] = "architecture-stale-hash"
                rejected_hash = await session.call_tool(
                    "sync_managed_architecture_board", stale_hash,
                )
                assert rejected_hash.isError
                assert "content changed" in rejected_hash.content[0].text.lower()

                stale_revision = deepcopy(spec)
                stale_revision["expected_board_revision"] = 0
                stale_revision["idempotency_key"] = "architecture-stale-revision"
                rejected_revision = await session.call_tool(
                    "sync_managed_architecture_board", stale_revision,
                )
                assert rejected_revision.isError
                assert "board revision changed" in rejected_revision.content[0].text.lower()

                for bounds in (
                    {"document_char_limit": 8},
                    {"max_nodes": 1},
                ):
                    truncated = await session.call_tool(
                        "read_managed_architecture_board",
                        {
                            "architecture_key": args["architecture_key"],
                            "include_sync_spec": True,
                            **bounds,
                        },
                    )
                    assert truncated.isError
                    assert "untruncated" in truncated.content[0].text

                bounded = await session.call_tool(
                    "read_managed_architecture_board",
                    {
                        "architecture_key": args["architecture_key"],
                        "document_char_limit": 8,
                        "max_nodes": 1,
                    },
                )
                assert not bounded.isError
                assert bounded.structuredContent["document"]["truncated"] is True
                assert bounded.structuredContent["diagram"]["truncated"] is True

                unmanaged_edge_id = str(uuid4())
                unmanaged_edge = await client.post(
                    f"/api/v1/boards/{created.structuredContent['boardId']}/operations",
                    headers=auth,
                    json={
                        "clientRequestId": str(uuid4()),
                        "baseRevision": created.structuredContent["boardRevision"],
                        "operations": [{
                            "entity": "edge",
                            "action": "create",
                            "id": unmanaged_edge_id,
                            "data": {
                                "source_node_id": created.structuredContent["managedIds"]["nodes"]["build"],
                                "target_node_id": created.structuredContent["managedIds"]["nodes"]["verify"],
                                "source": {},
                                "target": {},
                                "waypoints": [],
                                "routing": "curved",
                                "style": {"stroke": "#f97316"},
                                "label": "human dependency",
                                "directed": False,
                            },
                        }],
                    },
                )
                assert unmanaged_edge.status_code == 200, unmanaged_edge.text
                current = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"], "include_sync_spec": True},
                )
                remove = deepcopy(current.structuredContent["syncSpec"])
                remove["nodes"] = [
                    item for item in remove["nodes"] if item["external_key"] != "build"
                ]
                remove["edges"] = []
                remove["idempotency_key"] = "architecture-remove-referenced"
                rejected_remove = await session.call_tool(
                    "sync_managed_architecture_board", remove,
                )
                assert rejected_remove.isError
                assert "unmanaged live connector" in rejected_remove.content[0].text

                unchanged = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"]},
                )
                assert unchanged.structuredContent["document"]["title"] == args["document_title"]
                assert unchanged.structuredContent["diagram"]["totalNodes"] == 3


async def test_architecture_transaction_rolls_back_when_audit_boundary_fails(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    from app import mcp_architecture

    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.write"],
    )

    def fail_audit(*_args, **_kwargs):
        raise ValueError("forced audit failure")

    monkeypatch.setattr(mcp_architecture, "record_project_event", fail_audit)
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(
                    "sync_managed_architecture_board",
                    architecture_args(idempotency_key="architecture-rollback"),
                )
                assert result.isError
                assert "forced audit failure" in result.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(ProjectDocument.id)).where(
            ProjectDocument.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(CanvasNode.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(CanvasEdge.id))) or 0) == 0


async def test_architecture_creation_refuses_unmanaged_board_adoption(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    args = architecture_args(idempotency_key="architecture-no-adoption")
    existing = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": args["board_name"]},
    )
    assert existing.status_code == 201, existing.text
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.write"],
    )
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                rejected = await session.call_tool(
                    "sync_managed_architecture_board", args,
                )
                assert rejected.isError
                assert "never adopts an unmanaged board" in rejected.content[0].text

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(Board.id)).where(
            Board.project_id == project_id,
        )) or 0) == 1
        assert int(await session.scalar(select(func.count(ProjectDocument.id)).where(
            ProjectDocument.project_id == project_id,
        )) or 0) == 0


async def test_malformed_managed_marker_fails_closed(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.read", "architecture.write"],
    )
    args = architecture_args(idempotency_key="architecture-malformed-create")
    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("sync_managed_architecture_board", args)
                assert not created.isError

    async with SessionLocal() as session:
        node = await session.get(
            CanvasNode,
            UUID(created.structuredContent["managedIds"]["nodes"]["build"]),
        )
        assert node is not None
        marker = deepcopy(node.payload[MANAGED_MARKER_KEY])
        marker["unexpectedAuthority"] = True
        node.payload = {**node.payload, MANAGED_MARKER_KEY: marker}
        await session.commit()

    http_client, transport = await mcp_session(project["id"], token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                rejected = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"]},
                )
                assert rejected.isError
                assert "marker is malformed or stale" in rejected.content[0].text


async def test_duplicate_ownership_marker_and_role_demotion_fail_closed(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    direct_token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["architecture.read", "architecture.write"],
    )
    args = architecture_args(idempotency_key="architecture-duplicate-create")
    http_client, transport = await mcp_session(project["id"], direct_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool("sync_managed_architecture_board", args)
                assert not created.isError

    async with SessionLocal() as session:
        ownership = await session.get(
            CanvasNode,
            UUID(created.structuredContent["ownershipNodeId"]),
        )
        assert ownership is not None
        duplicate = CanvasNode(
            board_id=ownership.board_id,
            node_type="text",
            x=ownership.x,
            y=ownership.y,
            width=ownership.width,
            height=ownership.height,
            style={},
            label={"text": ""},
            locked=True,
            hidden=True,
            payload=deepcopy(ownership.payload),
            sort_order=ownership.sort_order,
        )
        session.add(duplicate)
        await session.commit()

    http_client, transport = await mcp_session(project["id"], direct_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                ambiguous = await session.call_tool(
                    "read_managed_architecture_board",
                    {"architecture_key": args["architecture_key"]},
                )
                assert ambiguous.isError
                assert "multiple managed architecture boards" in ambiguous.content[0].text.lower()

    second = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "architecture-editor@example.com",
            "password": "strong-test-password",
            "display_name": "Architecture Editor",
        },
    )
    assert second.status_code == 201, second.text
    editor_auth = {"Authorization": f"Bearer {second.json()['access_token']}"}
    async with SessionLocal() as session:
        stored_project = await session.get(Project, UUID(project["id"]))
        assert stored_project is not None
        organization = await session.get(Organization, stored_project.organization_id)
        assert organization is not None
        organization.plan_key = "enterprise"
        organization.plan_source = "manual"
        membership = ProjectMembership(
            project_id=UUID(project["id"]),
            user_id=UUID(second.json()["user"]["id"]),
            role="editor",
        )
        session.add(membership)
        await session.commit()
        membership_id = str(membership.id)
    proposal_token = await create_token(
        client,
        editor_auth,
        project["id"],
        access_level="propose",
        capabilities=["architecture.read", "architecture.propose"],
    )
    demoted = await client.patch(
        f"/api/v1/projects/{project['id']}/memberships/{membership_id}",
        headers=auth,
        json={"role": "viewer"},
    )
    assert demoted.status_code == 200, demoted.text
    http_client, transport = await mcp_session(project["id"], proposal_token)
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {
                    "read_managed_architecture_board",
                }


def test_architecture_validator_rejects_bpmn_imitation_and_unknown_fields():
    args = architecture_args(idempotency_key="validation")
    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"][0]["payload"]["visualGroup"] = True
    with pytest.raises(ValueError, match="visual_group_creation_disabled"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"][1]["node_type"] = "bpmnTask"
    with pytest.raises(ValueError, match="not BPMN"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"][1]["payload"]["bpmn_semantic_key"] = "Task_1"
    with pytest.raises(ValueError, match="canonical BPMN tools"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["edges"][0]["silently_ignored"] = True
    with pytest.raises(ValueError, match="unsupported fields"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"].append(deepcopy(payload["nodes"][0]))
    with pytest.raises(ValueError, match="must be unique"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"] = [
        {**deepcopy(payload["nodes"][1]), "external_key": f"node-{index}"}
        for index in range(1001)
    ]
    payload["edges"] = []
    with pytest.raises(ValueError, match="at most 1000"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["edges"] = [
        {
            **deepcopy(payload["edges"][0]),
            "external_key": f"edge-{index}",
        }
        for index in range(2001)
    ]
    with pytest.raises(ValueError, match="at most 2000"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["document_markdown"] = "x" * 30_001
    with pytest.raises(ValueError, match="at most 30000"):
        validate_architecture_payload(payload)

    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"][1]["style"] = {"oversized": "x" * 8_001}
    with pytest.raises(ValueError, match="at most 8000 bytes"):
        validate_architecture_payload(payload)


def test_architecture_validator_canonicalizes_content_links():
    args = architecture_args(idempotency_key="content-links")
    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"][0]["payload"]["contentLinks"] = [{
        "id": "d6c3c43b-10ae-45de-99e8-f1c542f111bd",
        "kind": "url",
        "label": "  Service catalogue  ",
        "url": "http://localhost:5180/service-catalogue",
    }]

    result = validate_architecture_payload(payload)

    assert result["nodes"][0]["payload"]["contentLinks"] == [{
        "id": "d6c3c43b-10ae-45de-99e8-f1c542f111bd",
        "kind": "url",
        "label": "Service catalogue",
        "url": "http://localhost:5180/service-catalogue",
    }]


def test_architecture_validator_allows_a_managed_badge_on_a_regular_node():
    args = architecture_args(idempotency_key="managed-badge")
    payload = deepcopy(args)
    payload.pop("idempotency_key")
    payload["nodes"].append({
        "external_key": "build-status",
        "semantic_intent": "canvas_annotation",
        "node_type": "rect",
        "label": "MAPPED AND BOUND",
        "label_config": {"anchor": "inside", "fontSize": 9},
        "x": 98,
        "y": 198,
        "width": 132,
        "height": 24,
        "style": {"fill": "#315fba", "stroke": "#5c82c7", "textColor": "#ffffff"},
        "payload": {
            "parentRelation": "visual_attachment",
            "attachmentRole": "badge",
            "badge": {"version": 1, "source": "managed", "anchor": "bottom-left"},
        },
        "layer_index": 2,
        "lift": 1,
        "parent_key": "build",
        "locked": False,
        "hidden": False,
        "sort_order": 25,
    })

    result = validate_architecture_payload(payload)

    badge = next(item for item in result["nodes"] if item["external_key"] == "build-status")
    assert badge["parent_key"] == "build"
    assert badge["payload"]["badge"]["source"] == "managed"
