from __future__ import annotations

from collections.abc import Collection
from typing import Any, Literal
from uuid import UUID

NodeSemantics = Literal["model_object_placement", "canvas_annotation", "invalid_hybrid"]


def node_payload(node: Any) -> dict[str, Any]:
    if isinstance(node, dict):
        payload = node.get("payload")
    else:
        payload = getattr(node, "payload", None)
    return payload if isinstance(payload, dict) else {}


def node_model_object_id(node: Any) -> UUID | str | None:
    return node.get("model_object_id") if isinstance(node, dict) else getattr(node, "model_object_id", None)


def canvas_node_semantics(
    node: Any,
    *,
    resolvable_model_object_ids: Collection[UUID | str] | None = None,
) -> NodeSemantics:
    """Classify a node without allowing visual markers to masquerade as identity.

    Existing contradictory records deliberately remain ``invalid_hybrid`` so a
    caller can offer an explicit migration instead of silently changing intent.
    """

    payload = node_payload(node)
    model_object_id = node_model_object_id(node)
    canvas_marker = payload.get("canvasStockItem") is True or payload.get("canvasAnnotation") is True
    reference_marker = payload.get("modelObjectReference") is True
    non_model_reference = payload.get("projectUserReference") is True or payload.get("boardReference") is True

    if model_object_id is None:
        return "invalid_hybrid" if reference_marker else "canvas_annotation"
    if canvas_marker or non_model_reference:
        return "invalid_hybrid"
    if resolvable_model_object_ids is not None:
        normalized = {str(value) for value in resolvable_model_object_ids}
        if str(model_object_id) not in normalized:
            return "invalid_hybrid"
    return "model_object_placement"


def is_model_object_placement(
    node: Any,
    *,
    resolvable_model_object_ids: Collection[UUID | str] | None = None,
) -> bool:
    return canvas_node_semantics(
        node,
        resolvable_model_object_ids=resolvable_model_object_ids,
    ) == "model_object_placement"


def semantic_payload_for_placement(payload: dict[str, Any] | None, object_type: str) -> dict[str, Any]:
    clean = dict(payload or {})
    clean.pop("canvasStockItem", None)
    clean.pop("canvasAnnotation", None)
    clean["modelObjectReference"] = True
    clean["modelObjectType"] = object_type
    return clean


def semantic_payload_for_annotation(payload: dict[str, Any] | None) -> dict[str, Any]:
    clean = dict(payload or {})
    clean.pop("modelObjectReference", None)
    clean.pop("modelObjectType", None)
    clean["canvasAnnotation"] = True
    return clean
