"""BPMN drawing primitives shared by PDF, SVG and raster previews.

All positions are in diagram coordinates. Page furniture belongs to the PDF
adapter, not to this scene, and never inherits the diagram's zoom or clipping.
"""

from __future__ import annotations

import io
import math
import re
from html import escape
from itertools import pairwise
from pathlib import Path

import reportlab
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .spacing import EVENT_TYPES, EXTERNAL_LABEL_TYPES, STRUCTURAL_TYPES
from .lane_header import lane_header_band, lane_header_layout

FONT_PATH = str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf")
BOLD_PATH = str(Path(reportlab.__file__).parent / "fonts" / "VeraBd.ttf")
pdfmetrics.registerFont(TTFont("Bpmn", FONT_PATH))
pdfmetrics.registerFont(TTFont("BpmnBold", BOLD_PATH))
LEGEND_LINE_HEIGHT = 15
LANE_LABEL_WIDTH = 196
LANE_LABEL_MAX_HEIGHT = 64
LANE_LABEL_INSET = 8
LANE_LABEL_FONT_SIZE = 14
LANE_LABEL_MIN_FONT_SIZE = 12
STANDALONE_NAMEPLATE_ANCHORS = {"bottom", "top", "left", "right", "free"}


def text_width(text, size, bold=False):
    return pdfmetrics.stringWidth(text, "BpmnBold" if bold else "Bpmn", size)


def wrap_text(text, width, size, bold=False):
    lines = []
    for paragraph in str(text).split("\n"):
        line = ""
        for word in re.sub(r"-(?=\S)", "- ", paragraph).split():
            separator = "" if line.endswith("-") else " "
            candidate = f"{line}{separator}{word}".strip()
            if line and text_width(candidate, size, bold) > width:
                lines.append(line)
                line = ""
            for char in (separator if line else "") + word:
                if line and text_width(line + char, size, bold) > width:
                    lines.append(line.rstrip())
                    line = ""
                line += char
        lines.append(line)
    return lines


class Drawing:
    def __init__(self):
        self.items = []

    def shape(self, kind, **kwargs):
        self.items.append({"kind": kind, **kwargs})

    def line(self, points, stroke, width=1.5, dash=()):
        self.shape("polyline", points=points, stroke=stroke, width=width, dash=dash)

    def text(self, text, x, y, size, fill, anchor="middle", bold=False, rotation=0):
        self.shape(
            "text",
            text=text,
            x=x,
            y=y,
            size=size,
            fill=fill,
            anchor=anchor,
            bold=bold,
            rotation=rotation,
        )

    def label(
        self,
        text,
        x,
        y,
        width,
        height,
        size,
        fill,
        *,
        external=False,
        bold=False,
        left=False,
        horizontal=None,
        vertical="middle",
    ):
        horizontal = horizontal or ("left" if left else "center")
        lines = wrap_text(text, max(10, width - 16), size, bold)
        if not external:
            while len(lines) * size * 1.2 > height - 8 and size > 7:
                size -= 0.5
                lines = wrap_text(text, max(10, width - 16), size, bold)
        if external or vertical == "top":
            top = y + 4
        elif vertical == "bottom":
            top = y + height - 8 - size - max(0, len(lines) - 1) * size * 1.2
        else:
            top = y + (height - len(lines) * size * 1.2) / 2
        for index, line in enumerate(lines):
            self.text(
                line,
                x + 8 if horizontal == "left" else x + width - 8 if horizontal == "right" else x + width / 2,
                top + size + index * size * 1.2,
                size,
                fill,
                "start" if horizontal == "left" else "end" if horizontal == "right" else "middle",
                bold,
            )


def _finite(value, fallback=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def _uses_standalone_nameplate(node):
    label = node.get("label") if isinstance(node.get("label"), dict) else {}
    anchor = str(label.get("anchor") or "")
    if node.get("node_type") == "rect" and anchor in {"center", "top-left", "top-right"}:
        return True
    return anchor in STANDALONE_NAMEPLATE_ANCHORS


def _standalone_nameplate_layout(node, rect, text, size):
    label = node.get("label") if isinstance(node.get("label"), dict) else {}
    anchor = str(label.get("anchor") or "bottom")
    width = max(size * 2, text_width(text, size, True)) + 22
    height = size * 1.2 + 10
    center_x = rect.x + rect.width / 2
    center_y = rect.y + rect.height / 2
    rotation = _finite(
        label.get("rotation"),
        -math.pi / 2 if anchor == "left" else math.pi / 2 if anchor == "right" else 0,
    )

    if node.get("node_type") == "rect":
        padding = 9
        if anchor == "free":
            x = center_x + _finite(label.get("offsetX"))
            y = center_y + _finite(label.get("offsetY"))
        elif anchor == "top-left":
            x = rect.x + min(rect.width / 2, padding + width / 2)
            y = rect.y + min(rect.height / 2, padding + height / 2)
            rotation = 0
        elif anchor == "top-right":
            x = rect.x + max(rect.width / 2, rect.width - padding - width / 2)
            y = rect.y + min(rect.height / 2, padding + height / 2)
            rotation = 0
        elif anchor == "top":
            x = center_x
            y = rect.y + min(rect.height / 2, padding + height / 2)
            rotation = 0
        elif anchor == "bottom":
            x = center_x
            y = rect.y + max(rect.height / 2, rect.height - padding - height / 2)
            rotation = 0
        elif anchor == "left":
            x = rect.x + min(rect.width / 2, padding + height / 2)
            y = center_y
            rotation = -math.pi / 2
        elif anchor == "right":
            x = rect.x + max(rect.width / 2, rect.width - padding - height / 2)
            y = center_y
            rotation = math.pi / 2
        else:
            x, y, rotation = center_x, center_y, 0
    else:
        margin = 14
        x, y = center_x, rect.bottom + margin + height / 2 - 4
        if anchor == "top":
            y = rect.y - margin - height / 2
        elif anchor == "top-left":
            x, y = rect.x + width / 2, rect.y - margin - height / 2
        elif anchor == "top-right":
            x, y = rect.right - width / 2, rect.y - margin - height / 2
        elif anchor == "center":
            x, y = center_x, center_y
        elif anchor == "left":
            x, y = rect.x - margin - height / 2, center_y
        elif anchor == "right":
            x, y = rect.right + margin + height / 2, center_y
        elif anchor == "free":
            x = center_x + _finite(label.get("offsetX"))
            y = center_y + _finite(label.get("offsetY"))
    return x, y, width, height, math.degrees(rotation)


def lane_responsibility_legend(scene):
    """Return portable actor details for every typed BPMN lane in the scene."""

    entries = []
    for node in sorted(
        (item for item in scene.nodes if item.get("node_type") == "bpmnLane"),
        key=lambda item: (float(item.get("y") or 0), str(item.get("id") or "")),
    ):
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        binding = payload.get("bpmn_actor_binding")
        if not isinstance(binding, dict):
            continue
        purpose = str((node.get("label") or {}).get("text") or "BPMN lane")
        mapping_state = str(binding.get("mapping_state") or "unresolved")
        if binding.get("actor_kind") == "human":
            primary = binding.get("primary_business_role") or {}
            actor_name = str(primary.get("name") or "Unnamed business role")
        else:
            actor = binding.get("non_human_actor") or {}
            actor_name = str(actor.get("name") or "Unnamed actor")
        lines = [f"{actor_name}: {purpose} [{mapping_state}]"]
        for role in sorted(
            (item for item in (binding.get("application_roles") or []) if isinstance(item, dict)),
            key=lambda item: (
                int(item.get("display_order") or 0),
                str(item.get("name") or "").casefold(),
            ),
        ):
            usage = str(role.get("usage_kind") or "supporting").replace("_", " ").title()
            name = str(role.get("name") or "").strip() or "Application role name unavailable"
            lines.append(
                f"Application role ({usage}): {name} "
                f"[{role.get('mapping_state', 'unresolved')}]"
            )
        for responsibility in sorted(
            (item for item in (binding.get("secondary_responsibilities") or []) if isinstance(item, dict)),
            key=lambda item: (
                int(item.get("display_order") or 0),
                str(item.get("role_key") or ""),
            ),
        ):
            lines.append(
                f"{str(responsibility.get('responsibility_kind') or 'secondary').title()}: "
                f"{responsibility.get('name') or 'Responsibility name unavailable'}"
            )
        entries.append(lines)
    return entries


def process_view_legend(scene):
    for node in scene.nodes:
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        binding = payload.get("bpmn_process_view_binding")
        if not isinstance(binding, dict):
            continue
        if binding.get("lane_basis") == "business_responsibility":
            return "Lanes show business responsibility. AI classification is shown on each task."
        if binding.get("lane_basis") == "execution_actor":
            return "Lanes show execution actors. AI classification is shown on each task or subprocess."
    return None


def ai_participation_legend(scene):
    entries = []
    for node in scene.nodes:
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        binding = payload.get("bpmn_agent_activity_binding")
        if not isinstance(binding, dict):
            continue
        classification = binding.get("agent_classification")
        label = "Deterministic" if classification == "deterministic" else "Non-deterministic AI"
        entries.append([f"{label}: {(node.get('label') or {}).get('text') or 'activity'}"])
    return entries


def lane_actor_heading(node):
    payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
    binding = payload.get("bpmn_actor_binding")
    if isinstance(binding, dict):
        if binding.get("actor_kind") == "human":
            actor = binding.get("primary_business_role") or {}
        else:
            actor = binding.get("non_human_actor") or {}
        name = str(actor.get("name") or "").strip()
        if name:
            return name
    return str((node.get("label") or {}).get("text") or "Lane")


def drawing_bounds(scene):
    return scene.bounds


def build_drawing(scene, settings):
    from ..mcp_exports import _colour, _edge_label_layouts, _edge_points, _effective_node_text_colour, _node_rect, _palette

    drawing = Drawing()
    palette = _palette(settings)
    by_id = {str(node["id"]): node for node in scene.nodes}
    dark = settings["theme"] == "dark"
    foreground = palette["text"]

    def depth(node):
        seen = set()
        while (
            node.get("parent_node_id") in by_id and node["parent_node_id"] not in seen
        ):
            seen.add(node["parent_node_id"])
            node = by_id[node["parent_node_id"]]
        return len(seen)

    containers = sorted(
        (
            n
            for n in scene.nodes
            if n.get("node_type") in STRUCTURAL_TYPES | {"container", "frame", "group"}
        ),
        key=depth,
    )
    for node in containers:
        r = _node_rect(node)
        style = node.get("style") or {}
        lane = node.get("node_type") == "bpmnLane"
        fill = _colour(style.get("fill"), "#142220" if dark else "#f4f7fa")
        stroke = _colour(style.get("stroke"), palette["border"])
        drawing.shape(
            "rect", x=r.x, y=r.y, w=r.width, h=r.height, fill=fill, stroke=stroke
        )
        text = str((node.get("label") or {}).get("text") or "")
        header_fill = _colour(style.get("headerFill"), "#24221d" if dark else "#e2e8f0")
        colour = _effective_node_text_colour(style, header_fill, settings)
        if lane:
            maximum_badge_width = min(
                LANE_LABEL_WIDTH, max(1, r.width - LANE_LABEL_INSET * 2)
            )
            size = LANE_LABEL_FONT_SIZE
            heading = lane_actor_heading(node)
            lines = wrap_text(heading, max(12, maximum_badge_width - 20), size, True)
            while len(lines) > 3 and size > LANE_LABEL_MIN_FONT_SIZE:
                size -= 1
                lines = wrap_text(
                    heading, max(12, maximum_badge_width - 20), size, True
                )
            if len(lines) > 3:
                lines = lines[:3]
                lines[-1] = lines[-1].rstrip()[: max(1, len(lines[-1]) - 1)] + "…"
            badge_width = min(
                maximum_badge_width,
                max(88, max(text_width(line, size, True) for line in lines) + 20),
            )
            badge_height = min(
                LANE_LABEL_MAX_HEIGHT,
                max(36, 14 + len(lines) * size * 1.18),
            )
            drawing.shape(
                "rect",
                x=r.x + LANE_LABEL_INSET,
                y=r.y + LANE_LABEL_INSET,
                w=badge_width,
                h=badge_height,
                fill=header_fill,
                stroke=stroke,
                radius=7,
            )
            text_top = r.y + LANE_LABEL_INSET + (badge_height - len(lines) * size * 1.18) / 2
            for i, line in enumerate(lines):
                drawing.text(
                    line,
                    r.x + LANE_LABEL_INSET + 10,
                    text_top + size + i * size * 1.18,
                    size,
                    colour,
                    anchor="start",
                    bold=True,
                )
        else:
            rail_width = r.width
            rail_height = min(48, r.height)
            drawing.shape(
                "rect",
                x=r.x,
                y=r.y,
                w=rail_width,
                h=rail_height,
                fill=header_fill,
                stroke=stroke,
            )
            drawing.label(
                text, r.x, r.y, r.width, rail_height, 15, colour, bold=True, left=True
            )

    drawn_points = {}
    for edge in scene.edges:
        style = edge.get("style") or {}
        kind = style.get("bpmnFlowKind", "sequence") if style.get("bpmnFlow") else None
        points = _edge_points(edge, by_id)
        # Match event/gateway boundary geometry, rather than rectangle corners.
        for index, node_id, guide in [
            (0, edge.get("source_node_id"), points[1]),
            (-1, edge.get("target_node_id"), points[-2]),
        ]:
            node = by_id.get(str(node_id))
            if node and node.get("node_type") in EVENT_TYPES | {"bpmnGateway"}:
                r = _node_rect(node)
                cx, cy = r.x + r.width / 2, r.y + r.height / 2
                dx, dy = points[index][0] - cx, points[index][1] - cy
                denominator = (
                    math.hypot(dx / (r.width / 2), dy / (r.height / 2))
                    if node["node_type"] in EVENT_TYPES
                    else abs(dx / (r.width / 2)) + abs(dy / (r.height / 2))
                )
                if denominator:
                    points[index] = (cx + dx / denominator, cy + dy / denominator)
        stroke = _colour(style.get("stroke"), palette["edge"])
        dash = (
            (8, 6)
            if kind in {"message", "conversation_link"}
            or style.get("lineStyle") == "dashed"
            else (1, 5)
            if kind in {"association", "data_input", "data_output"}
            or style.get("lineStyle") == "dotted"
            else ()
        )
        drawing.line(points, stroke, 2, dash)

        def arrow(end, previous, filled, stroke=stroke):
            angle = math.atan2(end[1] - previous[1], end[0] - previous[0])
            sides = [
                (
                    end[0] - 10 * math.cos(angle) + sign * 4 * math.sin(angle),
                    end[1] - 10 * math.sin(angle) - sign * 4 * math.cos(angle),
                )
                for sign in (-1, 1)
            ]
            drawing.shape(
                "polygon" if filled else "polyline",
                points=[sides[0], end, sides[1]],
                fill=stroke if filled else None,
                stroke=stroke,
                width=1.5,
            )

        direction = style.get("bpmnAssociationDirection", "none")
        if kind == "message":
            drawing.shape(
                "ellipse",
                x=points[0][0] - 4,
                y=points[0][1] - 4,
                w=8,
                h=8,
                fill=palette["background"],
                stroke=stroke,
            )
        if kind == "association" and direction == "both":
            arrow(points[0], points[1], False)
        if kind == "sequence" or (kind is None and edge.get("directed")):
            arrow(points[-1], points[-2], True)
        elif kind in {"message", "data_input", "data_output"} or (
            kind == "association" and direction in {"one", "both"}
        ):
            arrow(points[-1], points[-2], False)
        drawn_points[str(edge.get("id"))] = points

    container_ids = {node["id"] for node in containers}
    for node in scene.nodes:
        if node["id"] in container_ids:
            continue
        r = _node_rect(node)
        x, y, w, h = r.x, r.y, r.width, r.height
        cx, cy = x + w / 2, y + h / 2
        kind = node.get("node_type", "")
        style = node.get("style") or {}
        payload = node.get("payload") or {}
        fill = _colour(style.get("fill"), "#ffffff")
        stroke = _colour(style.get("stroke"), "#475569")
        label = node.get("label") or {}
        text = str(label.get("text") or payload.get("title") or "")
        size = max(7, min(24, float(label.get("fontSize") or 16)))
        external = kind in EXTERNAL_LABEL_TYPES
        standalone_nameplate = not external and _uses_standalone_nameplate(node)
        # Legacy BPMN labels inherited black text from their white shape.
        colour = _colour(style.get("textColor"), "#172033")
        if external and colour.lower() in {"#000000", "#111111", "#172033", "#0f172a"}:
            colour = foreground
        if kind in EVENT_TYPES:
            dashed = (
                (4, 3)
                if kind == "bpmnBoundaryEvent"
                and payload.get("bpmn_cancel_activity") is False
                else ()
            )
            drawing.shape(
                "ellipse",
                x=x,
                y=y,
                w=w,
                h=h,
                fill=fill,
                stroke=stroke,
                width=3.5 if kind == "bpmnEndEvent" else 2,
                dash=dashed,
            )
            if kind in {"bpmnIntermediateEvent", "bpmnBoundaryEvent"}:
                drawing.shape(
                    "ellipse",
                    x=x + 5,
                    y=y + 5,
                    w=max(1, w - 10),
                    h=max(1, h - 10),
                    stroke=stroke,
                    dash=dashed,
                )
            marker = payload.get("bpmn_event_definition", "none")
            radius = min(w, h) * 0.25
            catching = kind in {"bpmnStartEvent", "bpmnBoundaryEvent"} or (
                kind == "bpmnIntermediateEvent"
                and payload.get("bpmn_event_behavior", "catch") != "throw"
            )
            marker_fill = fill if catching else stroke
            if marker == "timer":
                drawing.shape(
                    "ellipse",
                    x=cx - radius,
                    y=cy - radius,
                    w=radius * 2,
                    h=radius * 2,
                    stroke=stroke,
                )
                drawing.line(
                    [(cx, cy - radius * 0.7), (cx, cy), (cx + radius * 0.6, cy)], stroke
                )
            elif marker == "message":
                drawing.shape(
                    "rect",
                    x=cx - radius,
                    y=cy - radius * 0.7,
                    w=radius * 2,
                    h=radius * 1.4,
                    fill=marker_fill,
                    stroke=stroke,
                )
                drawing.line(
                    [
                        (cx - radius, cy - radius * 0.7),
                        (cx, cy),
                        (cx + radius, cy - radius * 0.7),
                    ],
                    stroke if catching else fill,
                )
            elif marker == "terminate":
                drawing.shape(
                    "ellipse",
                    x=cx - radius,
                    y=cy - radius,
                    w=radius * 2,
                    h=radius * 2,
                    fill=stroke,
                    stroke=stroke,
                )
            elif marker == "signal":
                drawing.shape(
                    "polygon",
                    points=[
                        (cx, cy - radius),
                        (cx - radius, cy + radius),
                        (cx + radius, cy + radius),
                    ],
                    fill=marker_fill,
                    stroke=stroke,
                )
            elif marker != "none":
                # Geometry avoids missing glyphs and retains catch/throw notation.
                paths = {
                    "error": [(2, -9), (-6, 1), (-1, 0), (-3, 9), (7, -2), (2, -1)],
                    "escalation": [(0, -8), (7, 7), (0, 2), (-7, 7)],
                    "link": [
                        (-8, -4),
                        (1, -4),
                        (1, -8),
                        (9, 0),
                        (1, 8),
                        (1, 4),
                        (-8, 4),
                    ],
                    "multiple": [
                        (
                            math.cos(i * math.tau / 5 - math.pi / 2) * 8,
                            math.sin(i * math.tau / 5 - math.pi / 2) * 8,
                        )
                        for i in range(5)
                    ],
                }
                unit = min(w, h) / 36
                if marker in paths:
                    drawing.shape(
                        "polygon",
                        points=[
                            (cx + px * unit, cy + py * unit) for px, py in paths[marker]
                        ],
                        fill=marker_fill,
                        stroke=stroke,
                    )
                elif marker == "compensation":
                    for offset in (0, -7):
                        drawing.shape(
                            "polygon",
                            points=[
                                (cx + (offset + px) * unit, cy + py * unit)
                                for px, py in [(0, 0), (7, -6), (7, 6)]
                            ],
                            fill=marker_fill,
                            stroke=stroke,
                        )
                elif marker in {"cancel", "parallel_multiple"}:
                    lines = (
                        [[(-7, -7), (7, 7)], [(7, -7), (-7, 7)]]
                        if marker == "cancel"
                        else [[(-8, 0), (8, 0)], [(0, -8), (0, 8)]]
                    )
                    for points in lines:
                        drawing.line(
                            [(cx + px * unit, cy + py * unit) for px, py in points],
                            stroke,
                            3 * unit,
                        )
                elif marker == "conditional":
                    drawing.shape(
                        "rect",
                        x=cx - 6 * unit,
                        y=cy - 8 * unit,
                        w=12 * unit,
                        h=16 * unit,
                        fill=fill,
                        stroke=stroke,
                    )
                    for row in (-4, 0, 4):
                        drawing.line(
                            [
                                (cx - 3.5 * unit, cy + row * unit),
                                (cx + 3.5 * unit, cy + row * unit),
                            ],
                            stroke,
                        )
        elif kind == "bpmnGateway":
            drawing.shape(
                "polygon",
                points=[(cx, y), (x + w, cy), (cx, y + h), (x, cy)],
                fill=fill,
                stroke=stroke,
                width=2,
            )
            gateway = payload.get("bpmn_gateway_type", "exclusive")
            if gateway in {"inclusive", "event_based"}:
                drawing.shape(
                    "ellipse",
                    x=cx - w * 0.16,
                    y=cy - h * 0.16,
                    w=w * 0.32,
                    h=h * 0.32,
                    stroke=stroke,
                    width=2,
                )
            else:
                drawing.text(
                    "+"
                    if gateway == "parallel"
                    else "*"
                    if gateway == "complex"
                    else "×",
                    cx,
                    cy + h * 0.16,
                    h * 0.5,
                    stroke,
                    bold=True,
                )
        elif kind in {"bpmnDataObject", "bpmnDataInput", "bpmnDataOutput"}:
            fold = min(20, w * 0.2)
            drawing.shape(
                "polygon",
                points=[
                    (x, y),
                    (x + w - fold, y),
                    (x + w, y + fold),
                    (x + w, y + h),
                    (x, y + h),
                ],
                fill=fill,
                stroke=stroke,
            )
            drawing.line(
                [(x + w - fold, y), (x + w - fold, y + fold), (x + w, y + fold)], stroke
            )
        elif kind == "bpmnAnnotation":
            drawing.line([(x + 12, y), (x, y), (x, y + h), (x + 12, y + h)], stroke)
        else:
            drawing.shape(
                "rect",
                x=x,
                y=y,
                w=w,
                h=h,
                fill=fill,
                stroke=stroke,
                radius=10 if kind.startswith("bpmn") else 0,
                width=2,
            )
            subtype = str(payload.get("bpmn_task_type") or "")
            if subtype and subtype != "task":
                drawing.text(subtype.upper(), x + 7, y + 10, 7, stroke, "start", True)
            if kind in {"bpmnSubProcess", "bpmnCallActivity"}:
                drawing.text("+", cx, y + h - 5, 14, stroke, bold=True)
        if standalone_nameplate:
            label_x, label_y, _, _, label_rotation = _standalone_nameplate_layout(
                node, r, text, size
            )
            drawing.text(
                text,
                label_x,
                label_y + size * 0.35,
                size,
                colour,
                anchor="middle",
                bold=True,
                rotation=label_rotation,
            )
        elif external:
            label_width = 180
            for peer in scene.nodes:
                if (
                    peer["id"] == node["id"]
                    or peer.get("node_type") not in EXTERNAL_LABEL_TYPES
                ):
                    continue
                peer_rect = _node_rect(peer)
                if abs((peer_rect.y + peer_rect.height) - (y + h)) < 60:
                    distance = abs(peer_rect.x + peer_rect.width / 2 - cx)
                    if distance > 1:
                        label_width = min(label_width, max(40, distance - 12))
            longest_word = max(
                (text_width(word, size, True) for word in text.split()), default=1
            )
            size = min(size, max(10, size * (label_width - 16) / max(1, longest_word)))
            drawing.label(
                text,
                cx - label_width / 2,
                y + h + 4,
                label_width,
                0,
                size,
                colour,
                external=True,
                bold=True,
            )
        else:
            drawing.label(
                text,
                x,
                y + 10 if payload.get("bpmn_task_type") else y,
                w,
                h - 10 if payload.get("bpmn_task_type") else h,
                size,
                colour,
                bold=kind.startswith("bpmn"),
                horizontal=label.get("textAlign"),
                vertical=label.get("verticalAlign") or "middle",
            )
        agent_binding = payload.get("bpmn_agent_activity_binding")
        if isinstance(agent_binding, dict):
            badge_text = "Deterministic" if agent_binding.get("agent_classification") == "deterministic" else "Non-deterministic AI"
            badge_width = 68 if badge_text == "Deterministic" else 98
            drawing.shape(
                "rect",
                x=x + 7,
                y=y + max(7, h - 26),
                w=badge_width,
                h=19,
                fill="#4f46e5",
                stroke="#ffffff",
                radius=7,
                width=1,
            )
            drawing.text(
                badge_text,
                x + 7 + badge_width / 2,
                y + max(7, h - 26) + 13,
                8,
                "#ffffff",
                bold=True,
            )
    # Same placement rules as the live canvas: clear of tasks, event names,
    # other flows and earlier labels, wrapping long names.
    for placement, estimate in _edge_label_layouts(
        scene.nodes, scene.edges, drawn_points
    ).values():
        lines = estimate.lines[placement.variant]
        line_height = estimate.line_height
        top = placement.y - len(lines) * line_height / 2
        width = max(text_width(line, 11) for line in lines) + 10
        drawing.shape(
            "rect",
            x=placement.x - width / 2,
            y=top - 2,
            w=width,
            h=len(lines) * line_height + 4,
            fill=palette["background"],
            radius=3,
        )
        for i, line in enumerate(lines):
            drawing.text(
                line, placement.x, top + i * line_height + line_height / 2 + 4, 11, foreground
            )
    return drawing


def paint_pdf(canvas, drawing):
    for item in drawing.items:
        canvas.saveState()
        fill, stroke = item.get("fill"), item.get("stroke")
        if fill:
            canvas.setFillColor(HexColor(fill))
        if stroke:
            canvas.setStrokeColor(HexColor(stroke))
        canvas.setLineWidth(item.get("width", 1))
        canvas.setDash(item.get("dash", ()))
        kind = item["kind"]
        if kind == "text":
            canvas.translate(item["x"], item["y"])
            canvas.rotate(item.get("rotation", 0))
            canvas.scale(1, -1)
            canvas.setFont("BpmnBold" if item.get("bold") else "Bpmn", item["size"])
            draw = (
                canvas.drawCentredString
                if item["anchor"] == "middle"
                else canvas.drawRightString
                if item["anchor"] == "end"
                else canvas.drawString
            )
            draw(0, 0, item["text"])
        elif kind == "rect":
            canvas.roundRect(
                item["x"],
                item["y"],
                item["w"],
                item["h"],
                item.get("radius", 0),
                stroke=int(bool(stroke)),
                fill=int(bool(fill)),
            )
        elif kind == "ellipse":
            canvas.ellipse(
                item["x"],
                item["y"],
                item["x"] + item["w"],
                item["y"] + item["h"],
                stroke=int(bool(stroke)),
                fill=int(bool(fill)),
            )
        else:
            path = canvas.beginPath()
            path.moveTo(*item["points"][0])
            for point in item["points"][1:]:
                path.lineTo(*point)
            if kind == "polygon":
                path.close()
            canvas.drawPath(path, stroke=int(bool(stroke)), fill=int(bool(fill)))
        canvas.restoreState()


def render_pdf(scene, settings):
    from ..mcp_exports import (
        MAX_PDF_PAGES,
        BoardExportError,
        RenderedArtifact,
        _palette,
        expand_document_text,
    )

    drawing = build_drawing(scene, settings)
    bounds = drawing_bounds(scene)
    document = settings["document"]
    margin, top, bottom = 28, 82, 42
    full = settings["pdf"]["pageSize"] == "full"
    sizes = {"a4": (595, 842), "a3": (842, 1191), "letter": (612, 792)}
    if full:
        width, height = (
            bounds.width * 0.75 + margin * 2,
            bounds.height * 0.75 + top + bottom,
        )
    else:
        width, height = sizes[settings["pdf"]["pageSize"]]
        if settings["pdf"]["orientation"] == "landscape":
            width, height = height, width
    available_w = width - margin * 2
    top = bottom = margin
    if full:
        height = bounds.height * 0.75 + top + bottom
    available_h = height - top - bottom
    tiled = not full and settings["pdf"]["layout"] == "tiled"
    scale = (
        0.75
        if full or tiled
        else min(available_w / bounds.width, available_h / bounds.height)
    )
    nx, ny = (
        (
            math.ceil(bounds.width * scale / available_w),
            math.ceil(bounds.height * scale / available_h),
        )
        if tiled
        else (1, 1)
    )
    if nx * ny > MAX_PDF_PAGES:
        raise BoardExportError(
            "page_limit_exceeded",
            "Tiled PDF exceeds the maximum page count",
            pageCount=nx * ny,
            maximumPages=MAX_PDF_PAGES,
        )
    output = io.BytesIO()
    canvas = Canvas(output, pagesize=(width, height), invariant=1, pdfVersion=(1, 7))
    canvas.setTitle(document.get("title") or scene.board.get("name") or "BPMN")
    palette = _palette(settings)
    for row in range(ny):
        for col in range(nx):
            canvas.setFillColor(
                HexColor(settings.get("backgroundColor") or palette["background"])
            )
            canvas.rect(0, 0, width, height, stroke=0, fill=1)
            canvas.saveState()
            clip = canvas.beginPath()
            clip.rect(margin, bottom, available_w, available_h)
            canvas.clipPath(clip, stroke=0)
            x = (
                margin
                - col * available_w
                + (0 if tiled else (available_w - bounds.width * scale) / 2)
            )
            canvas.translate(
                x - bounds.x * scale,
                height - top + row * available_h + bounds.y * scale,
            )
            canvas.scale(scale, -scale)
            paint_pdf(canvas, drawing)
            canvas.restoreState()
            canvas.showPage()
    canvas.save()
    return RenderedArtifact(
        output.getvalue(), "application/pdf", "board.pdf", page_count=nx * ny
    )


def render_svg(scene, settings):
    from ..mcp_exports import _document_slots, _palette

    drawing = build_drawing(scene, settings)
    for text, x, y, anchor in _document_slots(scene, settings):
        drawing.text(text, x, y, 10, _palette(settings)["text"], anchor)
    b = drawing_bounds(scene)
    parts = []
    for item in drawing.items:
        kind = item["kind"]
        style = f'fill="{item.get("fill") or "none"}" stroke="{item.get("stroke") or "none"}" stroke-width="{item.get("width", 1)}" stroke-dasharray="{" ".join(map(str, item.get("dash", ())))}"'
        if kind == "text":
            parts.append(
                f'<text x="{item["x"]}" y="{item["y"]}" font-family="Bitstream Vera Sans,Arial,sans-serif" font-size="{item["size"]}" font-weight="{700 if item.get("bold") else 400}" text-anchor="{item["anchor"]}" transform="rotate({item.get("rotation", 0)} {item["x"]} {item["y"]})" {style}>{escape(item["text"])}</text>'
            )
        elif kind == "rect":
            parts.append(
                f'<rect x="{item["x"]}" y="{item["y"]}" width="{item["w"]}" height="{item["h"]}" rx="{item.get("radius", 0)}" {style}/>'
            )
        elif kind == "ellipse":
            parts.append(
                f'<ellipse cx="{item["x"] + item["w"] / 2}" cy="{item["y"] + item["h"] / 2}" rx="{item["w"] / 2}" ry="{item["h"] / 2}" {style}/>'
            )
        else:
            parts.append(
                f'<{kind} points="{" ".join(f"{x},{y}" for x, y in item["points"])}" {style}/>'
            )
    background = (
        "none"
        if settings.get("transparentBackground")
        else settings.get("backgroundColor") or _palette(settings)["background"]
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{b.x} {b.y} {b.width} {b.height}" width="{b.width}" height="{b.height}"><rect x="{b.x}" y="{b.y}" width="{b.width}" height="{b.height}" fill="{background}"/>'
        + "".join(parts)
        + "</svg>"
    ).encode()


def render_png(scene, settings):
    from ..mcp_exports import (
        MAX_PIXEL_AREA,
        RenderedArtifact,
        _document_slots,
        _palette,
    )

    b = drawing_bounds(scene)
    scale = min(
        settings["maxDimensionPx"] / max(b.width, b.height),
        settings["resolution"],
        math.sqrt(MAX_PIXEL_AREA / (b.width * b.height)),
    )
    image = Image.new(
        "RGBA",
        (max(1, math.ceil(b.width * scale)), max(1, math.ceil(b.height * scale))),
        (0, 0, 0, 0)
        if settings.get("transparentBackground")
        else settings.get("backgroundColor") or _palette(settings)["background"],
    )
    draw = ImageDraw.Draw(image)
    drawing = build_drawing(scene, settings)
    for text, x, y, anchor in _document_slots(scene, settings):
        drawing.text(text, x, y, 10, _palette(settings)["text"], anchor)

    def point(x, y):
        return ((x - b.x) * scale, (y - b.y) * scale)

    for item in drawing.items:
        kind = item["kind"]
        fill = item.get("fill")
        stroke = item.get("stroke")
        width = max(1, round(item.get("width", 1) * scale))
        if kind == "text":
            font = ImageFont.truetype(
                BOLD_PATH if item.get("bold") else FONT_PATH,
                max(1, round(item["size"] * scale)),
            )
            x, y = point(item["x"], item["y"])
            if item.get("rotation"):
                box = font.getbbox(item["text"])
                layer = Image.new(
                    "RGBA",
                    (
                        max(1, math.ceil(font.getlength(item["text"])) + 8),
                        max(1, box[3] - box[1] + 8),
                    ),
                )
                ImageDraw.Draw(layer).text(
                    (4, 4 - box[1]), item["text"], font=font, fill=fill
                )
                layer = layer.rotate(-item["rotation"], expand=True)
                image.alpha_composite(
                    layer, (round(x - layer.width / 2), round(y - layer.height / 2))
                )
            else:
                draw.text(
                    (x, y),
                    item["text"],
                    font=font,
                    fill=fill,
                    anchor={"middle": "ms", "start": "ls", "end": "rs"}[item["anchor"]],
                )
        elif kind in {"rect", "ellipse"}:
            box = (
                *point(item["x"], item["y"]),
                *point(item["x"] + item["w"], item["y"] + item["h"]),
            )
            if kind == "ellipse":
                draw.ellipse(
                    box,
                    fill=fill,
                    outline=None if item.get("dash") else stroke,
                    width=width,
                )
                if item.get("dash") and stroke:
                    for start in range(0, 360, 20):
                        draw.arc(box, start, start + 12.4, fill=stroke, width=width)
            else:
                draw.rounded_rectangle(
                    box,
                    radius=item.get("radius", 0) * scale,
                    fill=fill,
                    outline=stroke,
                    width=width,
                )
        else:
            points = [point(x, y) for x, y in item["points"]]
            if kind == "polygon":
                draw.polygon(points, fill=fill, outline=stroke, width=width)
            elif item.get("dash"):
                dash = [length * scale for length in item["dash"]]
                for a, z in pairwise(points):
                    length = math.dist(a, z)
                    position = 0
                    index = 0
                    while position < length:
                        end = min(length, position + dash[index % len(dash)])
                        if index % 2 == 0 and length:
                            draw.line(
                                [
                                    (
                                        a[0] + (z[0] - a[0]) * t / length,
                                        a[1] + (z[1] - a[1]) * t / length,
                                    )
                                    for t in (position, end)
                                ],
                                fill=stroke,
                                width=width,
                            )
                        position = end
                        index += 1
            else:
                draw.line(points, fill=stroke, width=width)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return RenderedArtifact(
        output.getvalue(), "image/png", "board.png", image.width, image.height
    )
