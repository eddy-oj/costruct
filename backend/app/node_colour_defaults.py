"""Project colour defaults: one shared colour scheme per canvas node kind.

Kinds and attributes mirror frontend/src/canvas/nodeColourDefaults.ts.
"""

from __future__ import annotations

import math
import re
from typing import Any

NODE_COLOUR_KIND_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "bpmnGroup": ("fill", "fillOpacity", "stroke", "textColor"),
    "bpmnLane": ("fill", "fillOpacity", "stroke"),
    "bpmnProcess": ("fill", "fillOpacity", "stroke"),
    "bpmnTask": ("fill", "stroke", "textColor"),
    "bpmnEvent": ("fill", "stroke"),
    "bpmnGateway": ("fill", "stroke"),
    "bpmnData": ("fill", "stroke"),
    "canvasShape": ("fill", "fillOpacity", "stroke", "textColor"),
    "canvasText": ("textColor",),
}

_HEX = re.compile(r"#[0-9a-f]{6}")


def normalize_node_colour_defaults(value: Any) -> dict[str, Any]:
    """Keep known kinds, allowed attributes and valid values; drop the rest."""
    source = value.get("kinds", value) if isinstance(value, dict) else {}
    kinds: dict[str, dict[str, Any]] = {}
    if isinstance(source, dict):
        for kind, entry in source.items():
            attributes = NODE_COLOUR_KIND_ATTRIBUTES.get(kind)
            if attributes is None or not isinstance(entry, dict):
                continue
            clean: dict[str, Any] = {}
            for attribute in attributes:
                raw = entry.get(attribute)
                if attribute == "fillOpacity":
                    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
                        clean[attribute] = round(min(1.0, max(0.0, float(raw))), 2)
                elif isinstance(raw, str) and _HEX.fullmatch(raw.strip().lower()):
                    clean[attribute] = raw.strip().lower()
            if clean:
                kinds[kind] = clean
    return {"version": 1, "kinds": kinds}
