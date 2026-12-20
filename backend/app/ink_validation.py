from __future__ import annotations

import json
import math
import re
from typing import Any

from fastapi import HTTPException

INK_GEOMETRIES = {"freehand", "line", "arrow", "rectangle", "ellipse"}
INK_MAX_POINTS = 1024
INK_MAX_PAYLOAD_BYTES = 48 * 1024
HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _invalid(message: str) -> None:
    raise HTTPException(status_code=422, detail={"code": "invalid_ink_payload", "message": message})


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _invalid(f"{name} must be a finite number")
    return float(value)


def validate_ink_node(
    *,
    node_type: str,
    payload: Any,
    style: Any,
    width: Any,
    height: Any,
    model_object_id: Any,
    source_model_object_id: Any,
) -> None:
    if node_type != "ink":
        return
    if model_object_id is not None or source_model_object_id is not None:
        _invalid("Ink must remain an ordinary canvas annotation")
    if not isinstance(payload, dict) or payload.get("canvasAnnotation") is not True:
        _invalid("Ink must be marked as a canvas annotation")
    try:
        encoded_size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        _invalid("Ink payload must be valid JSON")
    if encoded_size > INK_MAX_PAYLOAD_BYTES:
        _invalid("Ink payload exceeds 48 KiB")
    ink = payload.get("ink")
    if not isinstance(ink, dict) or ink.get("version") != 1:
        _invalid("Ink payload version must be 1")
    if ink.get("geometry") not in INK_GEOMETRIES:
        _invalid("Ink geometry is not supported")
    points = ink.get("points")
    if not isinstance(points, list) or not 2 <= len(points) <= INK_MAX_POINTS:
        _invalid("Ink must contain between 2 and 1,024 points")
    source_width = _finite_number(ink.get("sourceWidth"), "Ink source width")
    source_height = _finite_number(ink.get("sourceHeight"), "Ink source height")
    node_width = _finite_number(width, "Ink node width")
    node_height = _finite_number(height, "Ink node height")
    if not 0 < source_width <= 1_000_000 or not 0 < source_height <= 1_000_000:
        _invalid("Ink source dimensions are outside the supported range")
    if not 0 < node_width <= 1_000_000 or not 0 < node_height <= 1_000_000:
        _invalid("Ink node dimensions are outside the supported range")
    tolerance = 1.0
    for index, point in enumerate(points):
        if not isinstance(point, (list, tuple)) or len(point) != 3:
            _invalid(f"Ink point {index} must contain x, y and pressure")
        x = _finite_number(point[0], f"Ink point {index} x")
        y = _finite_number(point[1], f"Ink point {index} y")
        pressure = _finite_number(point[2], f"Ink point {index} pressure")
        if not -tolerance <= x <= source_width + tolerance or not -tolerance <= y <= source_height + tolerance:
            _invalid(f"Ink point {index} lies outside its local bounds")
        if not 0 <= pressure <= 1:
            _invalid(f"Ink point {index} pressure must be between 0 and 1")
    if not isinstance(style, dict):
        _invalid("Ink style is required")
    if not HEX_COLOUR.fullmatch(str(style.get("stroke") or "")):
        _invalid("Ink stroke colour must be a six-digit hex colour")
    stroke_width = _finite_number(style.get("strokeWidth"), "Ink stroke width")
    stroke_opacity = _finite_number(style.get("strokeOpacity"), "Ink stroke opacity")
    if not 0.5 <= stroke_width <= 96:
        _invalid("Ink stroke width is outside the supported range")
    if not 0 <= stroke_opacity <= 1:
        _invalid("Ink stroke opacity must be between 0 and 1")
    if style.get("lineCap") != "round" or style.get("inkTool") not in {"pen", "highlighter"}:
        _invalid("Ink style is not supported")
