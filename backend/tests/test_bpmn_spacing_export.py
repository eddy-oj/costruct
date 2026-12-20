from io import BytesIO

import pytest
from app.bpmn.export_drawing import build_drawing
from app.bpmn.lane_header import (
    MAX_LINES,
    MAX_WIDTH,
    MIN_FONT_SIZE,
    MIN_WIDTH,
    lane_header_band,
    lane_header_layout,
)
from app.bpmn.spacing import LANE_CONTENT_LEFT_INSET, content_bounds, spacing_findings
from app.mcp_exports import (
    build_scene,
    inspect_layout,
    normalize_settings,
    render_export,
)
from PIL import Image
from pypdf import PdfReader


def migration_snapshot():
    def node(key, kind, label, x, y, width, height, parent=None, **payload):
        return {
            "id": key,
            "node_type": kind,
            "label": {"text": label},
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "parent_node_id": parent,
            "payload": payload,
            "style": {},
            "layer_index": 0,
            "sort_order": 0,
        }

    nodes = [
        node("process", "bpmnContainer", "Data Template Preparation", 0, 0, 1360, 450),
        node(
            "pool",
            "bpmnPool",
            "Data Templates - Standard for Forming a Template for Client to Complete",
            16,
            48,
            1328,
            386,
            "process",
        ),
        node("lane-a", "bpmnLane", "Delivery centre", 32, 96, 1296, 165, "pool"),
        node("lane-b", "bpmnLane", "Transition lead", 32, 261, 1296, 157, "pool"),
        node(
            "start",
            "bpmnStartEvent",
            "Template preparation required",
            200,
            124,
            36,
            36,
            "lane-a",
        ),
        node(
            "download",
            "bpmnTask",
            "Download SAP Activate template",
            280,
            116,
            148,
            70,
            "lane-a",
            bpmn_task_type="user",
        ),
        node(
            "filter",
            "bpmnTask",
            "Filter to system-mandatory fields",
            480,
            116,
            148,
            70,
            "lane-a",
        ),
        node(
            "mandate",
            "bpmnTask",
            "Create and categorise Mandate field",
            680,
            116,
            154,
            70,
            "lane-a",
        ),
        node(
            "client",
            "bpmnTask",
            "Create and categorise Supply to Client field",
            900,
            285,
            160,
            72,
            "lane-b",
        ),
        node(
            "gateway",
            "bpmnGateway",
            "Integrity check approach?",
            1140,
            290,
            48,
            48,
            "lane-b",
            bpmn_gateway_type="exclusive",
        ),
        node("end", "bpmnEndEvent", "Template ready", 1250, 296, 36, 36, "lane-b"),
    ]
    edges = []
    for i, (source, target) in enumerate(
        zip(
            ["start", "download", "filter", "mandate", "client", "gateway"],
            ["download", "filter", "mandate", "client", "gateway", "end"],
        )
    ):
        edges.append(
            {
                "id": f"flow-{i}",
                "source_node_id": source,
                "target_node_id": target,
                "source": {"port": "right"},
                "target": {"port": "left"},
                "waypoints": [{"x": 860, "y": 151}, {"x": 860, "y": 321}]
                if source == "mandate"
                else [],
                "style": {"bpmnFlow": True, "bpmnFlowKind": "sequence"},
                "directed": True,
                "label": "",
                "sort_order": i,
            }
        )
    return {
        "board": {
            "id": "migration",
            "name": "Data Migration",
            "revision": 5,
            "camera": {},
            "layers": [],
        },
        "nodes": nodes,
        "edges": edges,
    }


def test_lane_header_layout_wraps_before_it_ellipsizes():
    concise = lane_header_layout("Matching Service", 180)
    assert concise.width == MIN_WIDTH
    assert concise.lines == ("Matching Service",)
    assert not concise.truncated

    long = lane_header_layout(
        "An exceptionally long external participant responsibility name that cannot fit safely",
        64,
    )
    assert long.width == MAX_WIDTH
    assert long.font_size == MIN_FONT_SIZE
    assert len(long.lines) == MAX_LINES
    assert long.lines[-1].endswith("…")
    assert long.truncated


def test_nested_lane_header_bands_do_not_overlap():
    family = {
        "id": "family",
        "node_type": "bpmnLane",
        "parent_node_id": "pool",
        "x": 20,
        "y": 120,
        "width": 3136,
        "height": 1080,
        "label": {"text": "Client roles"},
    }
    child = {
        "id": "child",
        "node_type": "bpmnLane",
        "parent_node_id": "family",
        "x": 44,
        "y": 120,
        "width": 3088,
        "height": 180,
        "label": {"text": "Procurement and Receiving"},
    }
    by_id = {"family": family, "child": child}

    family_band = lane_header_band(family, by_id)
    child_band = lane_header_band(child, by_id)
    assert family_band.x == 20
    assert family_band.width == MIN_WIDTH
    assert child_band.x == family_band.right
    assert child_band.width >= MIN_WIDTH


def test_spacing_findings_include_external_label_and_ignore_camera():
    snapshot = migration_snapshot()
    start = next(n for n in snapshot["nodes"] if n["id"] == "start")
    start["x"] = 132
    assert start["x"] > 32 + 74
    assert content_bounds(start)[0] < 32 + LANE_CONTENT_LEFT_INSET
    first = spacing_findings(snapshot["nodes"])
    assert any(f["node_id"] == "start" for f in first)
    snapshot["board"]["camera"] = {"panX": -5000, "zoom": 0.2}
    assert spacing_findings(snapshot["nodes"]) == first
    report = inspect_layout(snapshot, normalize_settings())
    assert any(f["findingCode"] == "lane_header_collision" for f in report["findings"])


def test_spacing_findings_do_not_warn_inside_clearance_outside_header():
    snapshot = migration_snapshot()
    start = next(n for n in snapshot["nodes"] if n["id"] == "start")
    start["x"] += 32 + LANE_CONTENT_LEFT_INSET + 2 - content_bounds(start)[0]
    assert spacing_findings(snapshot["nodes"]) == []


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(
    "page_size,layout", [("full", "fit"), ("a4", "fit"), ("a4", "tiled")]
)
def test_pdf_preserves_bpmn_text_without_synthetic_page_furniture(theme, page_size, layout):
    settings = normalize_settings(
        format="pdf",
        theme=theme,
        page_size=page_size,
        pdf_layout=layout,
        document_title="Migration overview",
        author="Demo project team",
        header_left="Review copy",
        footer_right="Version {version}",
        document_version="V5",
        include_version=True,
    )
    first = render_export(migration_snapshot(), settings)
    assert first.data == render_export(migration_snapshot(), settings).data
    reader = PdfReader(BytesIO(first.data))
    assert len(reader.pages) == first.page_count
    text = " ".join(" ".join(page.extract_text().split()) for page in reader.pages)
    for label in [
        "Download SAP Activate template",
        "Template preparation required",
        "Transition lead",
    ]:
        assert label in text
    for label in ("Migration overview", "Demo project team", "Review copy", "Version V5"):
        assert label not in text


def test_preview_connector_is_visible_above_lane_background():
    settings = normalize_settings(format="png", max_dimension_px=1600, resolution=1)
    snapshot = migration_snapshot()
    scene = build_scene(snapshot, settings)
    artifact = render_export(snapshot, settings)
    image = Image.open(BytesIO(artifact.data)).convert("RGB")
    # Midpoint of the horizontal task connector, formerly covered by lane fill.
    x, y = round(450 - scene.bounds.x), round(151 - scene.bounds.y)
    assert image.getpixel((x, y)) != image.getpixel((x, y + 10))
    svg = render_export(snapshot, normalize_settings(format="svg")).data.decode()
    assert "<ellipse" in svg and "<polygon" in svg and "rotate(-90" not in svg
    assert "Download SAP" in svg


def test_pdf_bounds_include_external_labels():
    snapshot = migration_snapshot()
    snapshot["nodes"] = [node for node in snapshot["nodes"] if node["id"] == "end"]
    snapshot["edges"] = []
    scene = build_scene(snapshot, normalize_settings(scope="full_canvas"))
    end = snapshot["nodes"][0]
    assert scene.bounds.bottom > end["y"] + end["height"] + 20
    drawing = build_drawing(scene, normalize_settings())
    assert any(item["kind"] == "ellipse" for item in drawing.items)


def test_static_exports_keep_visible_lane_heading_without_synthetic_legend():
    snapshot = migration_snapshot()
    lane = next(node for node in snapshot["nodes"] if node["id"] == "lane-a")
    lane["payload"]["bpmn_actor_binding"] = {
        "schema_version": 1,
        "actor_kind": "human",
        "mapping_state": "verified",
        "role_release": {
            "release_key": "platform-roles",
            "version": 4,
            "content_digest": "sha256:" + "a" * 64,
        },
        "primary_business_role": {
            "role_key": "data-owner",
            "role_version": 2,
            "name": "Client data owner",
        },
        "application_roles": [
            {
                "application_key": "migration",
                "application_version_reference": "5",
                "role_key": "template-editor",
                "name": "Template editor",
                "usage_kind": "required",
                "mapping_state": "verified",
                "display_order": 0,
            }
        ],
        "secondary_responsibilities": [],
    }

    svg = render_export(snapshot, normalize_settings(format="svg")).data.decode()
    assert "Lane responsibilities" not in svg
    assert "Client data owner: Delivery centre [verified]" not in svg
    assert "Template editor [verified]" not in svg

    pdf = render_export(snapshot, normalize_settings(format="pdf"))
    text = " ".join(PdfReader(BytesIO(pdf.data)).pages[0].extract_text().split())
    assert "Lane responsibilities" not in text
    assert "Client data owner: Delivery centre [verified]" not in text
    assert "Application role (Required): Template editor [verified]" not in text
    assert "migration / Template editor" not in text

    plain_png = render_export(migration_snapshot(), normalize_settings(format="png", resolution=1))
    legend_png = render_export(snapshot, normalize_settings(format="png", resolution=1))
    assert (legend_png.height or 0) == (plain_png.height or 0)


@pytest.mark.parametrize(
    "marker",
    ["message", "signal", "error", "escalation", "compensation", "link", "multiple"],
)
def test_export_event_markers_preserve_catch_and_throw_fill(marker):
    snapshot = migration_snapshot()
    node = next(node for node in snapshot["nodes"] if node["id"] == "start")
    node["label"] = {"text": ""}
    snapshot["nodes"], snapshot["edges"] = [node], []
    node["payload"]["bpmn_event_definition"] = marker
    settings = normalize_settings()
    catching = build_drawing(build_scene(snapshot, settings), settings).items
    node["node_type"] = "bpmnEndEvent"
    throwing = build_drawing(build_scene(snapshot, settings), settings).items
    # Markers remain vectors, and thrown markers have a filled interior.
    assert not any(item.get("text") for item in catching + throwing)
    catch_marker = next(
        item for item in catching[1:] if item["kind"] in {"polygon", "rect"}
    )
    throw_marker = next(
        item for item in throwing[1:] if item["kind"] in {"polygon", "rect"}
    )
    assert catch_marker["fill"] != catch_marker["stroke"]
    assert throw_marker["fill"] == throw_marker["stroke"]
