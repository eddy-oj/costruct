import math

import pytest
from fastapi import HTTPException

from app.ink_validation import INK_MAX_POINTS, validate_ink_node


def valid_ink(**overrides):
    value = {
        "node_type": "ink",
        "payload": {"canvasAnnotation": True, "ink": {"version": 1, "geometry": "freehand", "points": [[0, 0, .2], [20, 10, .9]], "sourceWidth": 24, "sourceHeight": 14}},
        "style": {"stroke": "#2563eb", "strokeWidth": 4, "strokeOpacity": 1, "lineCap": "round", "inkTool": "pen"},
        "width": 24,
        "height": 14,
        "model_object_id": None,
        "source_model_object_id": None,
    }
    value.update(overrides)
    return value


def test_accepts_valid_annotation_ink():
    validate_ink_node(**valid_ink())


@pytest.mark.parametrize("patch", [
    {"model_object_id": "identity"},
    {"source_model_object_id": "identity"},
    {"payload": {"canvasAnnotation": True, "ink": {"version": 2, "geometry": "freehand", "points": [[0, 0, .5], [1, 1, .5]], "sourceWidth": 2, "sourceHeight": 2}}},
    {"payload": {"canvasAnnotation": True, "ink": {"version": 1, "geometry": "freehand", "points": [[0, 0, -1], [1, 1, .5]], "sourceWidth": 2, "sourceHeight": 2}}},
    {"payload": {"canvasAnnotation": True, "ink": {"version": 1, "geometry": "freehand", "points": [[0, 0, .5], [math.inf, 1, .5]], "sourceWidth": 2, "sourceHeight": 2}}},
])
def test_rejects_malformed_or_identity_linked_ink(patch):
    with pytest.raises(HTTPException) as error:
        validate_ink_node(**valid_ink(**patch))
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "invalid_ink_payload"


def test_rejects_oversized_point_collections_and_payloads():
    too_many = [[index, 0, .5] for index in range(INK_MAX_POINTS + 1)]
    with pytest.raises(HTTPException):
        validate_ink_node(**valid_ink(payload={"canvasAnnotation": True, "ink": {"version": 1, "geometry": "freehand", "points": too_many, "sourceWidth": 2000, "sourceHeight": 2}}))
    huge = valid_ink()["payload"] | {"padding": "x" * (49 * 1024)}
    with pytest.raises(HTTPException):
        validate_ink_node(**valid_ink(payload=huge))


def test_non_ink_nodes_are_unchanged():
    validate_ink_node(**valid_ink(node_type="rect", payload={}))
