from __future__ import annotations

from typing import Any


def classification_only_agent_binding(value: Any) -> Any:
    """Remove the retired task-level state from classification-only metadata."""

    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 3
        or "implementation_state" not in value
    ):
        return value
    return {
        key: item
        for key, item in value.items()
        if key != "implementation_state"
    }


def classification_only_canvas_payload(value: Any) -> Any:
    """Return a canvas payload whose v3 AI binding contains classification only."""

    if not isinstance(value, dict):
        return value
    binding = value.get("bpmn_agent_activity_binding")
    normalized = classification_only_agent_binding(binding)
    if normalized is binding:
        return value
    return {**value, "bpmn_agent_activity_binding": normalized}


def classification_only_semantic_document(value: Any) -> Any:
    """Normalize retired v3 task state while reading persisted BPMN documents."""

    if not isinstance(value, dict) or not isinstance(value.get("nodes"), list):
        return value
    changed = False
    nodes: list[Any] = []
    for node in value["nodes"]:
        if not isinstance(node, dict):
            nodes.append(node)
            continue
        binding = node.get("agent_binding")
        normalized = classification_only_agent_binding(binding)
        if normalized is binding:
            nodes.append(node)
            continue
        nodes.append({**node, "agent_binding": normalized})
        changed = True
    return {**value, "nodes": nodes} if changed else value
