from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from uuid import uuid4
import weakref

import orjson
import pytest

from app.bpmn.service import bpmn_canvas_projection_digest, bpmn_canonical_persisted_projection


def fixture():
    board, process_id, model_id, project_id = [uuid4() for _ in range(4)]
    node = {"id": process_id, "board_id": board, "model_object_id": model_id,
            "node_type": "bpmnTask", "parent_node_id": None, "x": 1e-7, "y": -100.0,
            "width": 160.0, "height": 80.0, "lift": 0, "sort_order": 1,
            "label": {"text": 'Révision 日本語 🙂\\n"&<>'},
            "payload": {"bpmn_semantic_key": "Task", "bpmn_actor_binding": {
                "id": uuid4(), "at": datetime(2026, 11, 5, tzinfo=timezone.utc),
                "é": [True, None, 1e-7], "Z": "e\u0301",
            }, "unowned_business_field": "excluded"}}
    edge = {"id": uuid4(), "board_id": board, "model_object_id": None,
            "source_node_id": process_id, "target_node_id": process_id,
            "source": {"port": "right", "offset": 1e-7}, "target": {"port": "left"},
            "waypoints": [{"x": 1e-7, "y": -0.0}], "routing": "smoothstep",
            "style": {"bpmnFlow": True, "bpmn_semantic_key": "F", "color": "excluded"},
            "label": "承認", "directed": True, "rewirable": True, "sort_order": 0}
    model = {"id": model_id, "project_id": project_id, "object_type": "bpmnTask",
             "name": "Révision", "metadata_values": {"bpmn_semantic_key": "Task"}}
    return node, {"z": node, "a": {**node, "id": uuid4()}}, {"F": edge}, {model_id: model}


@pytest.mark.parametrize("encoding", ["ascii", "utf8", "orjson"])
@pytest.mark.parametrize("empty", [False, True])
def test_streamed_digest_matches_exact_legacy_and_v2_json_contracts(encoding, empty):
    process, nodes, edges, models = fixture()
    if empty:
        nodes, edges, models = {}, {}, {}
    payload = bpmn_canonical_persisted_projection(process, nodes, edges, models)
    encoded = orjson.dumps(payload, option=orjson.OPT_SORT_KEYS, default=str) if encoding == "orjson" else json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=encoding == "ascii", default=str).encode()
    expected = hashlib.sha256(encoded).hexdigest()
    before = deepcopy((process, nodes, edges, models))
    assert bpmn_canvas_projection_digest(process, nodes, edges, models, encoding=encoding) == expected
    assert (process, nodes, edges, models) == before
    # Presentation/business fields remain outside the existing authority
    # contract, while an actual coordinate change must change its digest.
    process["payload"]["unowned_business_field"] = "Changed"
    assert bpmn_canvas_projection_digest(process, nodes, edges, models, encoding=encoding) == expected
    if not empty:
        process["x"] += 1
        assert bpmn_canvas_projection_digest(process, nodes, edges, models, encoding=encoding) != expected


def test_streamed_digest_releases_completed_rows_instead_of_retaining_a_whole_projection(monkeypatch):
    import app.bpmn.service as service
    process, _, _, _ = fixture()
    nodes = {f"Task_{i:04}": {**process, "id": uuid4()} for i in range(500)}
    original = service._canonical_canvas_node_row
    references = []
    class TrackedPayload(dict):
        pass
    def checked(row):
        result = original(row)
        payload = TrackedPayload(result["payload"])
        references.append(weakref.ref(payload))
        assert sum(reference() is not None for reference in references) <= 2
        result["payload"] = payload
        return result
    monkeypatch.setattr(service, "_canonical_canvas_node_row", checked)
    service.bpmn_canvas_projection_digest(process, nodes, {}, {}, encoding="orjson")
    assert len(references) == 500
    assert all(reference() is None for reference in references)
