"""Cold saved-document reads retain validation without wrapper traversal."""
from collections import OrderedDict
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.bpmn import service
from app.bpmn.agent_classification import classification_only_semantic_document
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.immutable_json import _JsonObject, canonical_json_bytes, owned_json_snapshot


def saved_document():
    tasks = ''.join(f'<task id="T_{i}" name="Révision 日本語 {i}"/>' for i in range(8))
    shapes = ''.join(f'<bd:BPMNShape id="Shape_{i}" bpmnElement="T_{i}"><dc:Bounds x="{100+i*140}" y="100" width="100" height="80"/></bd:BPMNShape>' for i in range(8))
    xml = f'<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bd="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" id="D" targetNamespace="urn:decode"><process id="P">{tasks}</process><bd:BPMNDiagram id="Diagram"><bd:BPMNPlane id="Plane" bpmnElement="P">{shapes}</bd:BPMNPlane></bd:BPMNDiagram></definitions>'
    return parse_standard_bpmn_document(xml).model_dump(mode="json")


@pytest.mark.parametrize("retired_binding", [False, True])
def test_cold_snapshot_decode_preserves_values_without_walking_every_json_wrapper(monkeypatch, retired_binding):
    raw = saved_document()
    if retired_binding:
        raw["nodes"][0]["agent_binding"] = {"schema_version": 3, "agent_classification": "deterministic", "implementation_state": "design-only"}
    expected = BpmnProcessDocument.model_validate(classification_only_semantic_document(deepcopy(raw)))
    snapshot = owned_json_snapshot(raw)
    before = canonical_json_bytes(snapshot)
    monkeypatch.setattr(service, "_PERSISTED_DOCUMENT_CACHE", OrderedDict())
    lookups = 0
    original = _JsonObject.__getitem__
    def count_lookup(self, key):
        nonlocal lookups
        lookups += 1
        return original(self, key)
    monkeypatch.setattr(_JsonObject, "__getitem__", count_lookup)
    definition = SimpleNamespace(id=uuid4(), revision=1, semantic_document=snapshot)
    actual = service._cached_persisted_document(definition)
    assert lookups < 1000, "Cold loading must not traverse the complete immutable JSON tree in Python"
    assert actual.model_dump(mode="json") == expected.model_dump(mode="json")
    assert canonical_json_bytes(snapshot) == before
    assert service._cached_persisted_document(definition) is actual


@pytest.mark.parametrize("damage", ["duplicate_key", "missing_parent", "invalid_name", "invalid_schema", "strict_bool"])
def test_direct_saved_json_decode_retains_document_validation(monkeypatch, damage):
    raw = saved_document()
    occurrences = raw["normative_document"]["occurrences"]
    if damage == "duplicate_key":
        occurrences[1]["key"] = occurrences[0]["key"]
    elif damage == "missing_parent":
        occurrences[1]["parent_key"] = "absent"
    elif damage == "invalid_name":
        occurrences[1]["name"]["local_name"] = "bad name"
    elif damage == "invalid_schema":
        occurrences[1]["compositor"]["schema_bundle_sha256"] = "invalid"
    else:
        raw["process"]["is_executable"] = "true"
    with pytest.raises(ValidationError) as original:
        BpmnProcessDocument.model_validate(deepcopy(raw))
    monkeypatch.setattr(service, "_PERSISTED_DOCUMENT_CACHE", OrderedDict())
    definition = SimpleNamespace(id=uuid4(), revision=1, semantic_document=owned_json_snapshot(raw))
    with pytest.raises(ValidationError) as decoded:
        service._cached_persisted_document(definition)
    assert {(e['type'], e['loc']) for e in decoded.value.errors()} == {(e['type'], e['loc']) for e in original.value.errors()}
