from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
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
    ProjectAuditEvent,
    ProjectVersion,
    ProjectVersionReview,
)


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


async def create_project(
    client: AsyncClient,
    auth: dict[str, str],
    *,
    name: str = "Version candidate MCP project",
) -> dict:
    response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": name, "description": "Governed immutable version candidate tests"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_token(
    client: AsyncClient,
    auth: dict[str, str],
    project_id: str,
    *,
    access_level: str,
    capabilities: list[str] | None,
) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/mcp-tokens",
        headers=auth,
        json={
            "name": f"Version candidate {access_level}",
            "access_level": access_level,
            "capabilities": capabilities,
            "expires_in_days": 30,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def mcp_session(project_id: str, token: str):
    http_client = AsyncClient(
        transport=ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"},
    )
    return http_client, streamable_http_client(
        f"http://localhost:8000/mcp/{project_id}/mcp",
        http_client=http_client,
    )


def object_keys(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        for key, nested in value.items():
            yield str(key)
            yield from object_keys(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from object_keys(nested)


def assert_bounded_candidate_response(value: dict) -> None:
    encoded = json.dumps(value, sort_keys=True)
    assert len(encoded.encode()) < 5_000
    assert {"snapshot", "sections", "state", "payload", "content"}.isdisjoint(
        object_keys(value)
    )


async def test_version_candidate_capability_ceiling_and_tool_discovery(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens",
        headers=auth,
        json={
            "name": "Invalid version candidate elevation",
            "access_level": "read",
            "capabilities": ["versions.propose"],
        },
    )
    assert invalid.status_code == 422

    default_write = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=None,
    )
    assert "versions.read" in default_write["capabilities"]
    assert "versions.propose" in default_write["capabilities"]
    assert "versions.write" not in default_write["capabilities"]

    cases = (
        ("read", ["versions.read"], {"read_project_version_candidate"}),
        ("propose", ["versions.propose"], {"create_project_version_candidate"}),
        ("write", ["versions.write"], {"create_project_version_candidate"}),
    )
    for access_level, capabilities, expected_names in cases:
        token = await create_token(
            client,
            auth,
            project["id"],
            access_level=access_level,
            capabilities=capabilities,
        )
        http_client, transport = await mcp_session(project["id"], token["raw_token"])
        async with http_client:
            async with transport as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    assert names == expected_names
                    assert not any(
                        verb in name
                        for name in names
                        for verb in ("approve", "release", "review")
                    )


async def test_version_candidate_read_missing_is_bounded_and_read_only(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="read",
        capabilities=["versions.read"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(
                    "read_project_version_candidate",
                    {"label": "S01 review candidate"},
                )
                assert not result.isError, result.content
                body = result.structuredContent
                assert body["label"] == "S01 review candidate"
                assert body["found"] is False
                assert len(body["currentProjectChecksum"]) == 64
                assert body["currentTotalEntities"] == sum(
                    body["currentEntityCounts"].values()
                )
                assert_bounded_candidate_response(body)

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(ProjectVersionReview.id)).where(
            ProjectVersionReview.project_id == project_id,
        )) or 0) == 0


async def test_direct_version_candidate_create_replay_reuse_and_bounded_read(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth)
    document = await client.post(
        f"/api/v1/projects/{project['id']}/documents",
        headers=auth,
        json={
            "title": "S01 architecture evidence",
            "content": "Tenant isolation and transactional outbox evidence.",
        },
    )
    assert document.status_code == 201, document.text
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["versions.read", "versions.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                args = {
                    "label": "S01 governed review candidate",
                    "idempotency_key": "version-candidate-direct-1",
                }
                first = await session.call_tool("create_project_version_candidate", args)
                assert not first.isError, first.content
                replay = await session.call_tool("create_project_version_candidate", args)
                assert not replay.isError, replay.content
                assert replay.structuredContent == first.structuredContent

                created = first.structuredContent
                assert created["created"] is True
                assert created["reused"] is False
                candidate = created["versionCandidate"]
                assert candidate["sequence"] == 1
                assert candidate["label"] == args["label"]
                assert len(candidate["checksum"]) == 64
                assert candidate["matchesCurrentProject"] is True
                assert candidate["releaseStatus"] == "unreleased"
                assert candidate["reviewStatus"] == "not_requested"
                assert candidate["reviewCount"] == 0
                assert candidate["entityCounts"]["project_documents"] == 1
                assert candidate["totalEntities"] == sum(candidate["entityCounts"].values())
                assert_bounded_candidate_response(created)

                safe_reuse = await session.call_tool(
                    "create_project_version_candidate",
                    {
                        "label": args["label"],
                        "idempotency_key": "version-candidate-direct-reuse",
                    },
                )
                assert not safe_reuse.isError, safe_reuse.content
                reused = safe_reuse.structuredContent
                assert reused["created"] is False
                assert reused["reused"] is True
                assert reused["versionCandidate"]["versionId"] == candidate["versionId"]
                assert reused["versionCandidate"]["checksum"] == candidate["checksum"]
                assert reused["projectSequence"] > created["projectSequence"]
                assert_bounded_candidate_response(reused)

                read = await session.call_tool(
                    "read_project_version_candidate",
                    {"label": args["label"]},
                )
                assert not read.isError, read.content
                current = read.structuredContent
                assert current["found"] is True
                assert current["versionCandidate"]["versionId"] == candidate["versionId"]
                assert current["versionCandidate"]["matchesCurrentProject"] is True
                assert_bounded_candidate_response(current)

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        versions = list(await session.scalars(select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
        )))
        assert len(versions) == 1
        assert versions[0].release_status == "unreleased"
        assert int(await session.scalar(select(func.count(ProjectVersionReview.id)).where(
            ProjectVersionReview.project_id == project_id,
        )) or 0) == 0
        event_types = list(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == project_id,
        )))
        assert event_types.count("project_version.mcp_candidate_created") == 1
        assert event_types.count("project_version.mcp_candidate_reused") == 1


async def test_version_candidate_label_drift_and_ambiguity_fail_closed(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, name="Version candidate drift")
    document = await client.post(
        f"/api/v1/projects/{project['id']}/documents",
        headers=auth,
        json={"title": "Evidence", "content": "Original evidence"},
    )
    assert document.status_code == 201, document.text
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["versions.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                first = await session.call_tool(
                    "create_project_version_candidate",
                    {
                        "label": "Exact immutable label",
                        "idempotency_key": "version-candidate-before-drift",
                    },
                )
                assert not first.isError, first.content

                changed = await client.patch(
                    f"/api/v1/projects/{project['id']}/documents/{document.json()['id']}",
                    headers=auth,
                    json={"content": "Changed evidence"},
                )
                assert changed.status_code == 200, changed.text
                stable_replay = await session.call_tool(
                    "create_project_version_candidate",
                    {
                        "label": "Exact immutable label",
                        "idempotency_key": "version-candidate-before-drift",
                    },
                )
                assert not stable_replay.isError, stable_replay.content
                assert stable_replay.structuredContent == first.structuredContent
                drift = await session.call_tool(
                    "create_project_version_candidate",
                    {
                        "label": "Exact immutable label",
                        "idempotency_key": "version-candidate-after-drift",
                    },
                )
                assert drift.isError
                assert "drift" in drift.content[0].text.casefold()

    async with SessionLocal() as session:
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == UUID(project["id"]),
        )) or 0) == 1


async def test_version_candidate_ignores_camera_only_drift_but_detects_canvas_content(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, name="Version candidate viewport state")
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Governed roadmap"},
    )
    assert board_response.status_code == 201, board_response.text
    board = board_response.json()
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="write",
        capabilities=["versions.read", "versions.write"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                created = await session.call_tool(
                    "create_project_version_candidate",
                    {
                        "label": "Viewport-independent candidate",
                        "idempotency_key": "version-candidate-camera-independent",
                    },
                )
                assert not created.isError, created.content

                camera = await client.patch(
                    f"/api/v1/boards/{board['id']}",
                    headers=auth,
                    json={"camera": {"x": 420, "y": 180, "zoom": 0.75, "pitch": 0.1}},
                )
                assert camera.status_code == 200, camera.text
                camera_read = await session.call_tool(
                    "read_project_version_candidate",
                    {"label": "Viewport-independent candidate"},
                )
                assert not camera_read.isError, camera_read.content
                assert camera_read.structuredContent["versionCandidate"][
                    "matchesCurrentProject"
                ] is True

                changed = await client.post(
                    f"/api/v1/boards/{board['id']}/operations",
                    headers=auth,
                    json={
                        "clientRequestId": str(uuid4()),
                        "baseRevision": camera.json()["revision"],
                        "operations": [{
                            "entity": "node",
                            "action": "create",
                            "id": str(uuid4()),
                            "data": {
                                "node_type": "text",
                                "x": 20,
                                "y": 30,
                                "width": 180,
                                "height": 60,
                                "style": {},
                                "label": {"text": "Governed change"},
                                "payload": {},
                            },
                        }],
                    },
                )
                assert changed.status_code == 200, changed.text
                changed_read = await session.call_tool(
                    "read_project_version_candidate",
                    {"label": "Viewport-independent candidate"},
                )
                assert not changed_read.isError, changed_read.content
                assert changed_read.structuredContent["versionCandidate"][
                    "matchesCurrentProject"
                ] is False


async def test_version_candidate_duplicate_exact_labels_are_ambiguous(
    client: AsyncClient,
    auth: dict[str, str],
):
    ambiguous_project = await create_project(client, auth, name="Ambiguous version labels")
    for _ in range(2):
        saved = await client.post(
            f"/api/v1/projects/{ambiguous_project['id']}/versions",
            headers=auth,
            json={"label": "Repeated exact label"},
        )
        assert saved.status_code == 201, saved.text
    read_token = await create_token(
        client,
        auth,
        ambiguous_project["id"],
        access_level="read",
        capabilities=["versions.read"],
    )
    http_client, transport = await mcp_session(
        ambiguous_project["id"], read_token["raw_token"],
    )
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                ambiguous = await session.call_tool(
                    "read_project_version_candidate",
                    {"label": "Repeated exact label"},
                )
                assert ambiguous.isError
                assert "ambiguous" in ambiguous.content[0].text.casefold()


async def test_version_candidate_proposal_is_inert_until_approval_and_creates_one_version(
    client: AsyncClient,
    auth: dict[str, str],
):
    project = await create_project(client, auth, name="Version candidate approval")
    token = await create_token(
        client,
        auth,
        project["id"],
        access_level="propose",
        capabilities=["versions.read", "versions.propose"],
    )
    http_client, transport = await mcp_session(project["id"], token["raw_token"])
    async with http_client:
        async with transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert names == {
                    "create_project_version_candidate",
                    "read_project_version_candidate",
                }
                assert not any(
                    verb in name
                    for name in names
                    for verb in ("approve", "release", "review")
                )
                args = {
                    "label": "S01 external review candidate",
                    "idempotency_key": "version-candidate-proposal-1",
                }
                proposed = await session.call_tool("create_project_version_candidate", args)
                assert not proposed.isError, proposed.content
                assert proposed.structuredContent["requiresApproval"] is True
                proposal = proposed.structuredContent["proposal"]
                proposal_id = proposal["id"]
                assert proposal["operation"] == "create_project_version_candidate"
                assert proposal["payload"]["label"] == args["label"]
                assert len(proposal["payload"]["expected_project_checksum"]) == 64
                assert_bounded_candidate_response({
                    "label": proposal["payload"]["label"],
                    "checksum": proposal["payload"]["expected_project_checksum"],
                })
                replay = await session.call_tool("create_project_version_candidate", args)
                assert not replay.isError, replay.content
                assert replay.structuredContent["proposal"]["id"] == proposal_id

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        assert int(await session.scalar(select(func.count(ProjectVersion.id)).where(
            ProjectVersion.project_id == project_id,
        )) or 0) == 0
        assert int(await session.scalar(select(func.count(ProjectVersionReview.id)).where(
            ProjectVersionReview.project_id == project_id,
        )) or 0) == 0

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "approve", "comment": "Candidate checksum and counts reviewed."},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "applied"
    mutation = body["result"]["mutation"]
    assert mutation["created"] is True
    assert mutation["reused"] is False
    candidate = mutation["versionCandidate"]
    assert body["result"]["before_version_id"] is None
    assert body["result"]["applied_version_id"] == candidate["versionId"]
    assert candidate["releaseStatus"] == "unreleased"
    assert candidate["reviewStatus"] == "not_requested"
    assert candidate["reviewCount"] == 0
    assert_bounded_candidate_response(mutation)

    async with SessionLocal() as session:
        project_id = UUID(project["id"])
        versions = list(await session.scalars(select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
        )))
        assert len(versions) == 1
        assert str(versions[0].id) == candidate["versionId"]
        assert versions[0].release_status == "unreleased"
        assert int(await session.scalar(select(func.count(ProjectVersionReview.id)).where(
            ProjectVersionReview.project_id == project_id,
        )) or 0) == 0
        event_types = set(await session.scalars(select(ProjectAuditEvent.event_type).where(
            ProjectAuditEvent.project_id == project_id,
        )))
        assert {
            "change_proposal.created",
            "project_version.mcp_candidate_created",
            "change_proposal.applied",
        } <= event_types
