"""Camera-independent header clearance shared by layout and validation."""

import math

LANE_CONTENT_LEFT_INSET = 224.0
HEADING_HEIGHT = 48.0
EVENT_TYPES = {
    "bpmnStartEvent",
    "bpmnEndEvent",
    "bpmnIntermediateEvent",
    "bpmnBoundaryEvent",
}
EXTERNAL_LABEL_TYPES = EVENT_TYPES | {
    "bpmnGateway",
    "bpmnDataObject",
    "bpmnDataInput",
    "bpmnDataOutput",
}
STRUCTURAL_TYPES = {"bpmnContainer", "bpmnPool", "bpmnLane"}


def content_bounds(node):
    x, y, width, height = (
        float(node.get(key, 0)) for key in ("x", "y", "width", "height")
    )
    label = node.get("label") or {}
    text = str(label.get("text") or "")
    font = float(label.get("fontSize") or 16)
    if text and node.get("node_type") in EXTERNAL_LABEL_TYPES:
        wrap = 180
        text_width = min(
            wrap, max(len(line) * font * 0.62 for line in text.split("\n"))
        )
        full_width = max(width, text_width)
        x -= (full_width - width) / 2
        width = full_width
        height += (
            8
            + sum(
                max(1, math.ceil(len(line) * font * 0.62 / wrap))
                for line in text.split("\n")
            )
            * font
            * 1.2
        )
    return x, y, width, height


def spacing_findings(nodes):
    by_id = {str(node["id"]): node for node in nodes}
    result = []
    for node in nodes:
        parent = by_id.get(str(node.get("parent_node_id")))
        if (
            not parent
            # A Group frames work across lanes and may span container headers.
            or node.get("node_type") == "bpmnGroup"
            or parent.get("node_type") not in STRUCTURAL_TYPES
            or (
                parent.get("node_type") == "bpmnLane"
                and node.get("node_type") in STRUCTURAL_TYPES
            )
        ):
            continue
        x, y, _, _ = content_bounds(node)
        lane = parent["node_type"] == "bpmnLane"
        dx = (
            max(0, parent["x"] + LANE_CONTENT_LEFT_INSET - x)
            if lane and x < parent["x"] + LANE_CONTENT_LEFT_INSET - 0.01
            else 0
        )
        dy = 0 if lane else max(0, parent["y"] + HEADING_HEIGHT - y)
        if dx < 0.01 and dy < 0.01:
            continue
        result.append(
            {
                "code": "lane_header_collision"
                if lane
                else "container_heading_collision",
                "node_id": str(node["id"]),
                "container_id": str(parent["id"]),
                "dx": dx,
                "dy": dy,
            }
        )
    return result


def document_geometry_rows(document, geometries):
    specs = {
        item.key: item for item in [*document.nodes, *document.lanes, *document.pools]
    }
    lanes = {lane.key for lane in document.lanes}
    pools = {pool.key for pool in document.pools}
    return [
        {
            "id": key,
            "parent_node_id": item.parent_key,
            "x": item.x,
            "y": item.y,
            "width": item.width,
            "height": item.height,
            "node_type": "bpmnContainer"
            if key == document.process.key
            else "bpmnLane"
            if key in lanes
            else "bpmnPool"
            if key in pools
            else getattr(specs.get(key), "node_type", ""),
            "label": {"text": getattr(specs.get(key), "name", "")},
        }
        for key, item in geometries.items()
    ]
