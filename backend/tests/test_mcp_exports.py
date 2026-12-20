from __future__ import annotations

import asyncio
import base64
import json
import re
import zipfile
from io import BytesIO
from uuid import UUID

import pytest_asyncio
import pytest
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pypdf import PdfReader
from sqlalchemy import select
from sse_starlette.sse import AppStatus

from app.database import SessionLocal
from app.main import app
from app.mcp_exports import (
    build_scene,
    export_requires_async,
    inspect_layout,
    normalize_settings,
    render_export,
    render_preview,
)
from app.models import (
    Board,
    CanvasNode,
    Organization,
    Project,
    ProjectAuditEvent,
)


@pytest_asyncio.fixture(autouse=True)
async def stop_sse_shutdown_watcher():
    yield
    AppStatus.should_exit = True
    await asyncio.sleep(0.55)
    AppStatus.should_exit = False


def sample_snapshot() -> dict:
    return {
        "board": {"id": "11111111-1111-1111-1111-111111111111", "name": "Architecture", "revision": 7, "camera": {}, "layers": []},
        "nodes": [
            {
                "id": "node-a", "node_type": "rect", "x": 0, "y": 0,
                "width": 180, "height": 90, "style": {"fill": "#ffffff", "textColor": "#111111"},
                "label": {"text": "Canonical system"}, "payload": {}, "layer_index": 0,
                "lift": 0, "sort_order": 0, "model_object_id": "object-a", "parent_node_id": None,
            },
            {
                "id": "node-b", "node_type": "rect", "x": 320, "y": 180,
                "width": 160, "height": 80, "style": {}, "label": {"text": "Consumer"},
                "payload": {}, "layer_index": 0, "lift": 0, "sort_order": 1,
                "model_object_id": None, "parent_node_id": None,
            },
        ],
        "edges": [{
            "id": "edge-a", "source_node_id": "node-a", "target_node_id": "node-b",
            "source": {"port": "right", "offset": .5}, "target": {"port": "left", "offset": .5},
            "waypoints": [], "style": {}, "label": "calls", "directed": True, "sort_order": 0,
        }],
        "modelObjects": [{"id": "object-a", "name": "Canonical system"}],
    }


def test_server_renderer_supports_every_format_and_is_deterministic():
    snapshot = sample_snapshot()
    signatures = {
        "png": b"\x89PNG\r\n\x1a\n", "pdf": b"%PDF-1.7", "svg": b"<svg", "json": b"{",
    }
    for format in ("png", "pdf", "svg", "vsdx", "json"):
        settings = normalize_settings(format=format, scope="full_canvas", max_dimension_px=1024, resolution=1)
        first = render_export(snapshot, settings)
        second = render_export(snapshot, settings)
        assert first.data == second.data
        assert first.sha256 == second.sha256
        if format == "vsdx":
            with zipfile.ZipFile(BytesIO(first.data)) as archive:
                assert "visio/pages/page1.xml" in archive.namelist()
        elif format == "pdf":
            reader = PdfReader(BytesIO(first.data))
            assert len(reader.pages) == 1
            assert "/XObject" not in reader.pages[0]["/Resources"]
        else:
            assert first.data.startswith(signatures[format])

    preview = render_preview(snapshot, normalize_settings(max_dimension_px=320, resolution=1))
    assert preview.mime_type == "image/png"
    assert max(preview.width or 0, preview.height or 0) <= 320


def test_current_view_export_preserves_the_two_percent_camera_extent():
    snapshot = sample_snapshot()
    snapshot["board"]["camera"] = {
        "focusX": 0, "focusY": 0, "panX": 0, "panY": 0,
        "viewportWidth": 1000, "viewportHeight": 600, "zoom": 0.02,
    }
    scene = build_scene(snapshot, normalize_settings(scope="current_view"))
    assert scene.bounds.as_dict() == {"x": -25000.0, "y": -15000.0, "width": 50000.0, "height": 30000.0}


def test_server_renderer_preserves_theme_stroke_and_line_patterns():
    snapshot = sample_snapshot()
    snapshot["edges"][0]["style"] = {
        "stroke": "#334155",
        "strokeLightTheme": "#1f5670",
        "strokeDarkTheme": "#9ad5eb",
        "strokeWidth": 3,
        "lineStyle": "dotted",
    }

    dark_svg = render_export(
        snapshot,
        normalize_settings(format="svg", scope="full_canvas", theme="dark"),
    ).data.decode()
    light_svg = render_export(
        snapshot,
        normalize_settings(format="svg", scope="full_canvas", theme="light"),
    ).data.decode()

    assert 'stroke="#9ad5eb"' in dark_svg
    assert 'stroke="#1f5670"' in light_svg
    assert 'stroke-width="3.000"' in dark_svg
    assert 'stroke-dasharray="1 5" stroke-linecap="round"' in dark_svg
    assert render_preview(
        snapshot,
        normalize_settings(scope="full_canvas", theme="dark", max_dimension_px=320),
    ).data.startswith(b"\x89PNG\r\n\x1a\n")


def test_server_renderer_includes_presentation_status_badges():
    snapshot = sample_snapshot()
    snapshot["nodes"][0]["label"]["verticalAlign"] = "top"
    snapshot["nodes"][0]["payload"]["presentationStatus"] = {
        "label": "MAP NOT STARTED",
        "fill": "#52606d",
        "stroke": "#66717f",
        "textColor": "#ffffff",
    }

    svg = render_export(
        snapshot,
        normalize_settings(format="svg", scope="full_canvas", theme="dark"),
    ).data.decode()

    assert "MAP NOT STARTED" in svg
    assert 'fill="#52606d"' in svg
    assert render_preview(
        snapshot,
        normalize_settings(scope="full_canvas", theme="dark", max_dimension_px=320),
    ).data.startswith(b"\x89PNG\r\n\x1a\n")
    pdf = render_export(snapshot, normalize_settings(format="pdf", scope="full_canvas"))
    pdf_text = " ".join(
        " ".join((page.extract_text() or "").split())
        for page in PdfReader(BytesIO(pdf.data)).pages
    )
    assert "Status: MAP NOT STARTED" in pdf_text
    vsdx = render_export(snapshot, normalize_settings(format="vsdx", scope="full_canvas"))
    with zipfile.ZipFile(BytesIO(vsdx.data)) as archive:
        assert b"Status: MAP NOT STARTED" in archive.read("visio/pages/page1.xml")


def test_generic_container_headers_and_edges_have_export_layering():
    snapshot = sample_snapshot()
    snapshot["nodes"].insert(0, {
        "id": "group", "node_type": "container", "x": -30, "y": -40,
        "width": 560, "height": 340,
        "style": {
            "fill": "#eef3f6", "stroke": "#6e7f89", "headerFill": "#d6e0e6",
            "textColor": "#e2e8f0", "textColorExplicit": False,
        },
        "label": {"text": "Manager grouping", "anchor": "header", "fontSize": 16},
        "payload": {"hierarchyContainer": True}, "layer_index": 0,
        "lift": -1, "sort_order": -1, "model_object_id": None, "parent_node_id": None,
    })
    for node in snapshot["nodes"]:
        if node["id"] in {"node-a", "node-b"}:
            node["parent_node_id"] = "group"
    settings = normalize_settings(format="svg", scope="full_canvas", max_dimension_px=1024)
    svg = render_export(snapshot, settings).data.decode()
    group_at = svg.index('data-node-id="group"')
    edge_at = svg.index('data-edge-id="edge-a"')
    child_at = svg.index('data-node-id="node-a"')
    assert group_at < edge_at < child_at
    assert "Manager grouping" in svg
    assert 'fill="#172033"' in svg


def test_scene_scopes_hidden_layers_and_large_job_threshold_are_bounded():
    snapshot = sample_snapshot()
    snapshot["board"]["layers"] = [{"name": "Visible"}, {"name": "Hidden", "hidden": True}]
    snapshot["nodes"][1]["layer_index"] = 1
    full = build_scene(snapshot, normalize_settings(scope="full_canvas"))
    assert [node["id"] for node in full.nodes] == ["node-a"]
    with_hidden = build_scene(snapshot, normalize_settings(scope="full_canvas", include_hidden_layers=True))
    assert {node["id"] for node in with_hidden.nodes} == {"node-a"}
    selection = build_scene(snapshot, normalize_settings(
        scope="selection", selection_node_ids=["node-a"], include_hidden_layers=True,
    ))
    assert len(selection.nodes) == 1 and len(selection.edges) == 0
    large = {"nodes": [{"id": str(index)} for index in range(751)], "edges": []}
    assert export_requires_async(large)


def test_layout_inspection_reports_required_defect_classes_and_counts():
    snapshot = sample_snapshot()
    snapshot["nodes"].extend([
        {
            "id": "container", "node_type": "container", "x": 600, "y": 0, "width": 240, "height": 180,
            "style": {}, "label": {"text": "Container"}, "payload": {}, "layer_index": 0, "lift": 0,
            "sort_order": 2, "model_object_id": None, "parent_node_id": None,
        },
        {
            "id": "overflow", "node_type": "rect", "x": 610, "y": 5, "width": 80, "height": 20,
            "style": {"fill": "#777777", "textColor": "#777777"},
            "label": {"text": "This label is much too long to fit in this tiny node", "fontSize": 8},
            "payload": {}, "layer_index": 0, "lift": 0, "sort_order": 3,
            "model_object_id": None, "parent_node_id": "container",
        },
        {
            "id": "overlap", "node_type": "rect", "x": 650, "y": 10, "width": 100, "height": 70,
            "style": {}, "label": {}, "payload": {}, "layer_index": 0, "lift": 0,
            "sort_order": 4, "model_object_id": None, "parent_node_id": None,
        },
    ])
    snapshot["edges"].append({
        "id": "orphan", "source_node_id": "missing", "target_node_id": "node-a",
        "source": {"x": -100, "y": 200}, "target": {}, "waypoints": [], "style": {}, "label": "", "directed": False,
    })
    report = inspect_layout(snapshot, normalize_settings(), "info")
    codes = {finding["findingCode"] for finding in report["findings"]}
    assert {
        "text_overflow", "cropped_text_or_shape", "low_text_contrast",
        "minimum_readable_font_size", "container_heading_collision",
        "node_to_node_overlap", "orphaned_connector", "missing_or_ambiguous_label",
    } <= codes
    assert report["counts"]["modelObjectPlacements"] == 1
    assert report["counts"]["decorativeNodes"] == 4
    assert all("boundingRect" in finding and "suggestedRemediation" in finding for finding in report["findings"])


def test_layout_inspection_understands_native_hierarchy_auto_text_and_decorations():
    snapshot = sample_snapshot()
    snapshot["nodes"] = [
        {
            "id": "area", "node_type": "container", "x": 0, "y": 0,
            "width": 500, "height": 400,
            "style": {"fill": "#dcecf3", "textColor": "#e2e8f0", "textColorExplicit": False},
            "label": {"text": "Operating area"}, "payload": {}, "layer_index": 0,
            "lift": 0, "sort_order": 0, "model_object_id": None, "parent_node_id": None,
        },
        {
            "id": "manager", "node_type": "container", "x": 20, "y": 50,
            "width": 460, "height": 320,
            "style": {"fill": "#eef3f6", "textColor": "#e2e8f0", "textColorExplicit": False},
            "label": {"text": "Manager"}, "payload": {}, "layer_index": 0,
            "lift": 0, "sort_order": 1, "model_object_id": None, "parent_node_id": "area",
        },
        {
            "id": "service", "node_type": "rect", "x": 40, "y": 100,
            "width": 420, "height": 80,
            "style": {"fill": "#fffaf0", "textColor": "#2a2114", "textColorExplicit": True},
            "label": {"text": "Catalogue service"}, "payload": {"modelObjectReference": True},
            "layer_index": 0, "lift": 0, "sort_order": 2,
            "model_object_id": "object-service", "parent_node_id": "manager",
        },
        {
            "id": "endpoint", "node_type": "ellipse", "x": 50, "y": 220,
            "width": 2, "height": 2, "style": {}, "label": {"text": ""},
            "payload": {"canvasAnnotation": True, "decorative": True}, "layer_index": 0,
            "lift": 0, "sort_order": 3, "model_object_id": None, "parent_node_id": "manager",
        },
    ]
    snapshot["edges"] = [{
        "id": "legend-line", "source_node_id": "service", "target_node_id": "endpoint",
        "source": {}, "target": {}, "waypoints": [], "style": {}, "label": "",
        "directed": False, "sort_order": 0,
    }]
    snapshot["modelObjects"] = [{"id": "object-service", "name": "Catalogue service"}]

    report = inspect_layout(snapshot, normalize_settings(theme="dark"), "info")
    codes = {finding["findingCode"] for finding in report["findings"]}
    assert "low_text_contrast" not in codes
    assert "node_to_node_overlap" not in codes
    assert "missing_or_ambiguous_label" not in codes
    assert "connector_hidden_behind_object" not in codes


def test_layout_inspection_detects_crossings_and_view_clipping():
    snapshot = sample_snapshot()
    snapshot["board"]["camera"] = {
        "focusX": 160, "focusY": 120, "viewportWidth": 320, "viewportHeight": 240, "zoom": 1,
    }
    snapshot["nodes"] = [
        {
            "id": node_id, "node_type": "rect", "x": x, "y": y, "width": 40, "height": 40,
            "style": {}, "label": {"text": node_id}, "payload": {}, "layer_index": 0,
            "lift": 0, "sort_order": index, "model_object_id": None, "parent_node_id": None,
        }
        for index, (node_id, x, y) in enumerate((
            ("top-left", -10, 10), ("top-right", 270, 10),
            ("bottom-left", 10, 190), ("bottom-right", 270, 190),
            ("centre", 140, 100),
        ))
    ]
    snapshot["edges"] = [
        {
            "id": "diagonal-a", "source_node_id": "top-left", "target_node_id": "bottom-right",
            "source": {}, "target": {}, "waypoints": [], "style": {}, "label": "crossing label",
            "directed": True, "sort_order": 0,
        },
        {
            "id": "diagonal-b", "source_node_id": "top-right", "target_node_id": "bottom-left",
            "source": {}, "target": {}, "waypoints": [], "style": {}, "label": "",
            "directed": True, "sort_order": 1,
        },
    ]
    report = inspect_layout(snapshot, normalize_settings(scope="current_view"), "info")
    codes = {finding["findingCode"] for finding in report["findings"]}
    assert {
        "excessive_connector_crossings", "object_outside_export_bounds", "cropped_text_or_shape",
    } <= codes
    # The label finds clear space beside its diagonal, as it does on the canvas.
    assert "connector_label_overlap" not in codes


def _label_snapshot(nodes: list[tuple[str, float, float, float, float]], label: str) -> dict:
    snapshot = sample_snapshot()
    snapshot["nodes"] = [
        {
            "id": node_id, "node_type": "rect", "x": x, "y": y, "width": width, "height": height,
            "style": {}, "label": {"text": ""}, "payload": {}, "layer_index": 0,
            "lift": 0, "sort_order": index, "model_object_id": None, "parent_node_id": None,
        }
        for index, (node_id, x, y, width, height) in enumerate(nodes)
    ]
    snapshot["edges"] = [{
        "id": "flow", "source_node_id": "source", "target_node_id": "target",
        "source": {"port": "right"}, "target": {"port": "left"}, "waypoints": [], "style": {}, "label": label,
        "directed": True, "sort_order": 0,
    }]
    return snapshot


def test_layout_inspection_reports_labels_where_the_canvas_draws_them():
    clear = _label_snapshot([("source", 0, 0, 60, 40), ("target", 400, 0, 60, 40)], "Retain correlation and completed receipts")
    report = inspect_layout(clear, normalize_settings(), "info")
    codes = {finding["findingCode"] for finding in report["findings"]}
    assert not {"connector_label_overlap", "connector_label_collapsed"} & codes

    # Shapes hug both sides of a short connector, so no full label fits.
    crowded = _label_snapshot([
        ("source", 0, 0, 60, 40), ("target", 160, 0, 60, 40),
        ("above", 40, -150, 140, 148), ("below", 40, 42, 140, 148),
    ], "Retain correlation and completed receipts")
    report = inspect_layout(crowded, normalize_settings(), "info")
    collapsed = [finding for finding in report["findings"] if finding["findingCode"] == "connector_label_collapsed"]
    assert collapsed and collapsed[0]["severity"] == "info"


async def _create_project_board(client: AsyncClient, auth: dict[str, str]) -> tuple[dict, dict]:
    project = (await client.post("/api/v1/projects", headers=auth, json={"name": "Export project", "description": ""})).json()
    board_response = await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Export board"})
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def _enable_pro(project_id: str) -> None:
    async with SessionLocal() as session:
        project = await session.get(Project, UUID(project_id))
        assert project is not None
        organization = await session.get(Organization, project.organization_id)
        assert organization is not None
        organization.plan_key = "pro"
        organization.plan_source = "manual"
        await session.commit()


async def _mcp_session(project_id: str, token: str):
    http_client = AsyncClient(transport=ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"})
    return http_client, streamable_http_client(f"http://localhost:8000/mcp/{project_id}/mcp", http_client=http_client)


async def test_mcp_preview_export_status_resource_revision_and_registry_parity(client: AsyncClient, auth: dict[str, str]):
    project, board = await _create_project_board(client, auth)
    await _enable_pro(project["id"])
    async with SessionLocal() as session:
        session.add_all([
            CanvasNode(
                board_id=UUID(board["id"]), node_type="rect", x=20, y=30, width=200, height=100,
                style={"fill": "#ffffff", "textColor": "#111111"}, label={"text": "Server rendered"},
                payload={}, layer_index=0, lift=0, sort_order=0,
            ),
            CanvasNode(
                board_id=UUID(board["id"]), node_type="rect", x=320, y=160, width=160, height=80,
                style={}, label={"text": "Destination"}, payload={}, layer_index=0, lift=0, sort_order=1,
            ),
        ])
        await session.commit()
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={"name": "Read export", "access_level": "read", "expires_in_days": 30},
    )
    assert token_response.status_code == 201, token_response.text
    http_client, transport = await _mcp_session(project["id"], token_response.json()["raw_token"])
    async with http_client, transport as (read_stream, write_stream, _), ClientSession(read_stream, write_stream) as session:
                initialized = await session.initialize()
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                assert {
                    "get_board_export_capabilities", "render_board_preview", "export_board",
                    "get_board_export_status", "inspect_board_layout",
                } <= names
                assert "create_model_object" not in names
                assert "create_model_object" not in (initialized.instructions or "")
                assert "create_canvas_node" not in (initialized.instructions or "")
                known_tool_names = {
                    "get_project_context", "list_model_objects", "get_board_snapshot",
                    "get_model_object_relationships", "get_board_export_capabilities",
                    "render_board_preview", "inspect_board_layout", "export_board",
                    "get_board_export_status", "list_change_proposals", "search_project_documents",
                    "read_managed_roadmap", "apply_managed_roadmap_patch", "replace_managed_roadmap",
                    "read_managed_architecture_board", "sync_managed_architecture_board",
                    "preview_canonical_bpmn_import", "preview_canonical_bpmn_relocation",
                    "import_canonical_bpmn", "relocate_canonical_bpmn",
                    "read_project_version_candidate", "create_project_version_candidate",
                    "create_model_object", "update_model_object", "place_model_object",
                    "create_canvas_annotation", "create_canvas_node", "connect_nodes",
                    "connect_model_objects", "promote_canvas_node_to_model_object",
                    "list_content_links", "upsert_content_link", "delete_content_link",
                    "create_board", "upsert_project_document",
                }
                documentation = " ".join([
                    initialized.instructions or "",
                    *(tool.description or "" for tool in tools.tools),
                ])
                referenced = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", documentation)) & known_tool_names
                assert referenced <= names

                capabilities = await session.call_tool("get_board_export_capabilities", {"board_id": board["id"]})
                assert capabilities.structuredContent["formats"] == ["png", "pdf", "svg", "vsdx", "json"]
                revision = capabilities.structuredContent["boardRevision"]
                preview = await session.call_tool("render_board_preview", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "scope": "full_canvas", "max_dimension_px": 640,
                })
                assert not preview.isError
                assert any(getattr(content, "type", None) == "image" for content in preview.content)
                assert preview.structuredContent["renderedBoardRevision"] == revision

                report = await session.call_tool("inspect_board_layout", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "scope": "full_canvas", "theme": "light",
                })
                assert not report.isError
                exported = await session.call_tool("export_board", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "format": "json", "scope": "full_canvas", "idempotency_key": "export-json-1",
                })
                assert not exported.isError
                assert exported.structuredContent["status"] == "complete"
                assert exported.structuredContent["renderedBoardRevision"] == revision
                assert any(getattr(content, "type", None) == "resource_link" for content in exported.content)
                repeated = await session.call_tool("export_board", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "format": "json", "scope": "full_canvas", "idempotency_key": "export-json-1",
                })
                assert repeated.structuredContent["exportId"] == exported.structuredContent["exportId"]
                conflicting_retry = await session.call_tool("export_board", {
                    "board_id": board["id"], "expected_board_revision": revision,
                    "format": "json", "scope": "full_canvas", "theme": "dark",
                    "idempotency_key": "export-json-1",
                })
                assert conflicting_retry.isError
                assert conflicting_retry.structuredContent["code"] == "idempotency_conflict"
                status = await session.call_tool("get_board_export_status", {"export_id": exported.structuredContent["exportId"]})
                assert status.structuredContent["sha256"] == exported.structuredContent["sha256"]
                resource = await session.read_resource(exported.structuredContent["resourceUri"])
                assert json.loads(base64.b64decode(resource.contents[0].blob))["boardRevision"] == revision

                stale = await session.call_tool("render_board_preview", {
                    "board_id": board["id"], "expected_board_revision": revision + 1,
                })
                assert stale.isError
                assert stale.structuredContent["code"] == "board_revision_conflict"

    async with SessionLocal() as session:
        persisted_board = await session.get(Board, UUID(board["id"]))
        assert persisted_board is not None and persisted_board.revision == revision
        audits = list(await session.scalars(select(ProjectAuditEvent).where(ProjectAuditEvent.event_type == "mcp.board.export")))
        assert len(audits) == 1
        assert audits[0].data["format"] == "json"

    second_token = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={"name": "Different reader", "access_level": "read", "expires_in_days": 30},
    )
    second_http, second_transport = await _mcp_session(project["id"], second_token.json()["raw_token"])
    async with second_http, second_transport as (read_stream, write_stream, _), ClientSession(read_stream, write_stream) as second_session:
        await second_session.initialize()
        isolated = await second_session.call_tool("get_board_export_status", {
            "export_id": exported.structuredContent["exportId"],
        })
        assert isolated.isError
        assert isolated.structuredContent["code"] == "export_not_found"


async def test_export_cannot_read_board_outside_token_project(client: AsyncClient, auth: dict[str, str]):
    project, _ = await _create_project_board(client, auth)
    await _enable_pro(project["id"])
    _, foreign_board = await _create_project_board(client, auth)
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={"name": "Scoped reader", "access_level": "read", "expires_in_days": 30},
    )
    http_client, transport = await _mcp_session(project["id"], token_response.json()["raw_token"])
    async with http_client, transport as (read_stream, write_stream, _), ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            denied = await session.call_tool("render_board_preview", {
                "board_id": foreign_board["id"], "expected_board_revision": 0,
            })
            assert denied.isError


@pytest.mark.parametrize('format', ['svg', 'vsdx'])
async def test_website_export_uses_shared_server_renderer_and_fails_closed_on_stale_revision(client: AsyncClient, auth: dict[str, str], format: str):
    _project, board = await _create_project_board(client, auth)
    response = await client.post(
        f"/api/v1/boards/{board['id']}/export", headers=auth,
        json={
            "expected_board_revision": board["revision"], "format": format, "scope": "full_canvas",
            "theme": "dark", "max_dimension_px": 800, "resolution": 1,
            "include_hidden_layers": False, "document_title": "Shared renderer",
        },
    )
    assert response.status_code == 200, response.text
    if format == 'vsdx':
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            pages = ET.fromstring(archive.read('visio/pages/pages.xml'))
            assert pages.find('.//{http://schemas.microsoft.com/office/visio/2012/main}Rel') is not None
            assert archive.read('visio/pages/page1.xml').count(b'<Shape ') > 0
        assert response.headers['content-type'] == 'application/vnd.ms-visio.drawing'
    else:
        assert response.content.startswith(b"<svg")
    assert response.headers["x-costruct-board-revision"] == str(board["revision"])
    assert len(response.headers["x-content-sha256"]) == 64
    stale = await client.post(
        f"/api/v1/boards/{board['id']}/export", headers=auth,
        json={"expected_board_revision": board["revision"] + 1, "format": "png", "scope": "full_canvas"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "board_revision_conflict"
    async with SessionLocal() as session:
        persisted = await session.get(Board, UUID(board["id"]))
        assert persisted is not None and persisted.revision == board["revision"]
        audit = await session.scalar(select(ProjectAuditEvent).where(ProjectAuditEvent.event_type == "board.export"))
        assert audit is not None and audit.data["format"] == format


async def test_large_mcp_export_is_queued_then_completed_through_status(client: AsyncClient, auth: dict[str, str]):
    project, board = await _create_project_board(client, auth)
    await _enable_pro(project["id"])
    async with SessionLocal() as session:
        session.add_all([
            CanvasNode(
                board_id=UUID(board["id"]), node_type="rect",
                x=(index % 30) * 90, y=(index // 30) * 60, width=70, height=40,
                style={}, label={"text": f"Node {index}"}, payload={},
                layer_index=0, lift=0, sort_order=index,
            )
            for index in range(751)
        ])
        await session.commit()
    token_response = await client.post(
        f"/api/v1/projects/{project['id']}/mcp-tokens", headers=auth,
        json={"name": "Large export", "access_level": "read", "expires_in_days": 30},
    )
    http_client, transport = await _mcp_session(project["id"], token_response.json()["raw_token"])
    async with http_client, transport as (read_stream, write_stream, _), ClientSession(read_stream, write_stream) as session:
        await session.initialize()
        queued = await session.call_tool("export_board", {
            "board_id": board["id"], "expected_board_revision": board["revision"],
            "format": "json", "scope": "full_canvas", "idempotency_key": "large-export-1",
        })
        assert queued.structuredContent["status"] == "queued"
        status = await session.call_tool("get_board_export_status", {"export_id": queued.structuredContent["exportId"]})
        if status.structuredContent["status"] == "rendering":
            await asyncio.sleep(.1)
            status = await session.call_tool("get_board_export_status", {"export_id": queued.structuredContent["exportId"]})
        assert status.structuredContent["status"] == "complete"
        assert status.structuredContent["byteSize"] > 0


def test_visual_exports_ignore_legacy_hidden_and_document_decoration_settings():
    snapshot = {
        "board": {"id": "export-regression", "name": "SYNTHETIC BOARD TITLE", "revision": 7, "layers": [{}, {"hidden": True}]},
        "nodes": [
            {"id": "visible", "node_type": "rect", "x": 0, "y": 0, "width": 200, "height": 100, "label": {"text": "Visible artwork"}, "style": {}, "payload": {}, "layer_index": 0},
            {"id": "hidden", "node_type": "rect", "x": 240, "y": 0, "width": 200, "height": 100, "label": {"text": "Hidden artwork"}, "style": {}, "payload": {}, "layer_index": 1},
            {"id": "hidden-object", "node_type": "rect", "x": 480, "y": 0, "width": 200, "height": 100, "label": {"text": "Hidden object"}, "style": {}, "payload": {}, "layer_index": 0, "hidden": True},
        ], "edges": [],
    }
    for kind in ("svg", "pdf"):
        settings = normalize_settings(format=kind, include_hidden_layers=True, document_title="SYNTHETIC DOCUMENT TITLE", author="SYNTHETIC AUTHOR", header_left="SYNTHETIC HEADER", footer_right="SYNTHETIC FOOTER", include_date=True, include_time=True, include_version=True)
        settings["includeHiddenLayers"] = True  # Direct legacy caller bypassing normalization.
        scene = build_scene(snapshot, settings)
        assert [node["id"] for node in scene.nodes] == ["visible"]
        artifact = render_export(snapshot, settings)
        if kind == "svg":
            from xml.etree import ElementTree
            text = " ".join("".join(node.itertext()) for node in ElementTree.fromstring(artifact.data).iter() if node.tag.endswith("}text"))
        else:
            text = PdfReader(BytesIO(artifact.data)).pages[0].extract_text()
        assert "Visible artwork" in text
        for excluded in ("SYNTHETIC BOARD TITLE", "SYNTHETIC DOCUMENT TITLE", "SYNTHETIC AUTHOR", "SYNTHETIC HEADER", "SYNTHETIC FOOTER", "Hidden artwork", "Hidden object"):
            assert excluded not in text
