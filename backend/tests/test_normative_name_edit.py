"""The fast label path must preserve the existing lossless graph contract."""
import hashlib
import json

import pytest

from app.bpmn.normative_codec import (
    BpmnNormativeDocumentError,
    _only_existing_names_changed,
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
)
from app.bpmn.normative_document import BpmnNormativeValueV1
from app.bpmn.normative_operations import normative_authoring_graph_sha256

XML = '''<b:definitions xmlns:b="http://www.omg.org/spec/BPMN/20100524/MODEL" id="Definitions" targetNamespace="urn:name-test"><b:process id="Process" name="Review"><b:task id="Task" name="Before"/></b:process></b:definitions>'''


def renamed(baseline, name):
    target = next(o for o in baseline.occurrences if o.xml_id == "Task")
    changed = target.model_copy(update={"attributes": [
        a.model_copy(update={"value": BpmnNormativeValueV1(lexical=name)}) if a.name.local_name == "name" else a
        for a in target.attributes
    ]})
    return baseline.model_copy(update={"occurrences": [changed if o is target else o for o in baseline.occurrences]})


@pytest.mark.parametrize("name", ["After", 'Révision 日本語 & <quoted> "name"', "Review\nsecond line"])
def test_fast_label_serialization_matches_full_round_trip_and_preserves_original(name):
    baseline = parse_bpmn_normative_document(XML)
    candidate = renamed(baseline, name)
    assert _only_existing_names_changed(baseline, candidate)
    assert serialize_bpmn_normative_document(candidate, verified_name_edit_from=baseline) == serialize_bpmn_normative_document(candidate)
    assert 'name="Before"' in serialize_bpmn_normative_document(baseline)
    expected = hashlib.sha256(json.dumps(candidate.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    assert normative_authoring_graph_sha256(candidate) == expected


def test_fast_name_proof_rejects_structure_and_forged_attribute_authority():
    baseline = parse_bpmn_normative_document(XML)
    candidate = renamed(baseline, "After")
    task = next(o for o in candidate.occurrences if o.xml_id == "Task")
    bad = candidate.model_copy(update={"occurrences": [
        o.model_copy(update={"child_keys": ["missing"]}) if o is task else o for o in candidate.occurrences
    ]})
    assert not _only_existing_names_changed(baseline, bad)
    with pytest.raises(BpmnNormativeDocumentError):
        serialize_bpmn_normative_document(bad, verified_name_edit_from=baseline)
    attribute = next(a for a in task.attributes if a.name.local_name == "name")
    forged_attribute = attribute.model_copy(update={"schema_fixed": "forged"})
    forged_task = task.model_copy(update={"attributes": [forged_attribute if a is attribute else a for a in task.attributes]})
    forged = candidate.model_copy(update={"occurrences": [forged_task if o is task else o for o in candidate.occurrences]})
    assert not _only_existing_names_changed(baseline, forged)
    with pytest.raises(BpmnNormativeDocumentError):
        serialize_bpmn_normative_document(forged, verified_name_edit_from=baseline)


def test_projection_refuses_a_reused_xml_body_with_a_different_receipt():
    from app.bpmn.standard_import import project_bpmn_normative_document
    from app.bpmn.xml_codec import BpmnXmlCodecError
    document = parse_bpmn_normative_document(XML)
    with pytest.raises(BpmnXmlCodecError, match="source receipt"):
        project_bpmn_normative_document(document, verified_serialized_xml=XML.replace("Before", "Forged"))

DI_XML = '''<b:definitions xmlns:b="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bd="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" id="Defs" targetNamespace="urn:geometry"><b:process id="Process"><b:task id="Task" name="Review"/></b:process><bd:BPMNDiagram id="Diagram"><bd:BPMNPlane id="Plane" bpmnElement="Process"><bd:BPMNShape id="Shape" bpmnElement="Task"><dc:Bounds x="100" y="100" width="100" height="80"/></bd:BPMNShape></bd:BPMNPlane></bd:BPMNDiagram></b:definitions>'''


def di_batch(document, name='x', lexical='125.5'):
    from app.bpmn.normative_document import BpmnExpandedNameV1
    from app.bpmn.normative_operations import BpmnNormativeOperationBatchV1, BpmnSetAttributeV1
    bounds = next(o for o in document.occurrences if o.name.local_name == 'Bounds')
    return BpmnNormativeOperationBatchV1(expected_graph_sha256=normative_authoring_graph_sha256(document), operations=[
        BpmnSetAttributeV1(occurrence_key=bounds.key, name=BpmnExpandedNameV1(local_name=name), lexical=lexical),
    ])


def test_fast_geometry_matches_strict_operation_and_keeps_the_original_unchanged():
    from app.bpmn.normative_operations import apply_verified_di_operations, apply_bpmn_normative_operations
    from app.bpmn.normative_codec import _only_existing_di_values_changed
    original = parse_bpmn_normative_document(DI_XML)
    before = original.model_dump(mode='json')
    batch = di_batch(original)
    fast = apply_verified_di_operations(original, batch)
    strict = apply_bpmn_normative_operations(original, batch)
    assert fast is not None and fast.applied and strict.applied
    assert fast.document.model_dump(mode='json') == strict.document.model_dump(mode='json')
    assert fast.serialized_xml == serialize_bpmn_normative_document(fast.document)
    assert _only_existing_di_values_changed(original, fast.document)
    assert original.model_dump(mode='json') == before


@pytest.mark.parametrize(('name', 'value'), [('width', '0'), ('height', '-1'), ('x', 'NaN'), ('y', 'INF')])
def test_fast_geometry_does_not_admit_invalid_native_dimensions(name, value):
    from app.bpmn.normative_operations import apply_verified_di_operations
    document = parse_bpmn_normative_document(DI_XML)
    assert apply_verified_di_operations(document, di_batch(document, name, value)) is None


def test_fast_geometry_proof_rejects_forged_attributes_and_duplicate_slots():
    from app.bpmn.normative_operations import apply_verified_di_operations
    from app.bpmn.normative_codec import _only_existing_di_values_changed
    original = parse_bpmn_normative_document(DI_XML)
    candidate = apply_verified_di_operations(original, di_batch(original)).document
    bounds = next(o for o in candidate.occurrences if o.name.local_name == 'Bounds')
    changed = next(a for a in bounds.attributes if a.name.local_name == 'x')
    for attributes in [bounds.attributes + [changed], [a.model_copy(update={'schema_fixed': 'forged'}) if a is changed else a for a in bounds.attributes]]:
        forged_bounds = bounds.model_copy(update={'attributes': attributes})
        forged = candidate.model_copy(update={'occurrences': [forged_bounds if o is bounds else o for o in candidate.occurrences]})
        assert not _only_existing_di_values_changed(original, forged)
        with pytest.raises(BpmnNormativeDocumentError):
            serialize_bpmn_normative_document(forged, verified_di_edit_from=original)

@pytest.mark.parametrize('with_label', [False, True])
def test_existing_geometry_projection_matches_complete_projector(with_label):
    from app.bpmn.di_edit import project_existing_di_edit
    from app.bpmn.normative_operations import apply_verified_di_operations
    from app.bpmn.standard_import import parse_standard_bpmn_document, project_bpmn_normative_document
    xml = DI_XML
    if with_label:
        xml = xml.replace('</bd:BPMNShape>', '<bd:BPMNLabel><dc:Bounds x="20" y="40" width="160" height="20"/></bd:BPMNLabel></bd:BPMNShape>')
    document = parse_standard_bpmn_document(xml)
    candidate = apply_verified_di_operations(document.normative_document, di_batch(document.normative_document)).document
    fast = project_existing_di_edit(document, candidate)
    complete = project_bpmn_normative_document(candidate).document
    assert fast is not None
    assert fast.model_dump(mode='json') == complete.model_dump(mode='json')


def test_existing_waypoint_projection_matches_complete_projector():
    from app.bpmn.di_edit import project_existing_di_edit
    from app.bpmn.normative_document import BpmnExpandedNameV1
    from app.bpmn.normative_operations import BpmnNormativeOperationBatchV1, BpmnSetAttributeV1, apply_verified_di_operations
    from app.bpmn.standard_import import parse_standard_bpmn_document, project_bpmn_normative_document
    xml = DI_XML.replace('xmlns:dc=', 'xmlns:d="http://www.omg.org/spec/DD/20100524/DI" xmlns:dc=')
    xml = xml.replace('</b:process>', '<b:task id="Task2" name="After"/><b:sequenceFlow id="Flow" sourceRef="Task" targetRef="Task2"/></b:process>')
    xml = xml.replace('</bd:BPMNPlane>', '<bd:BPMNShape id="Shape2" bpmnElement="Task2"><dc:Bounds x="400" y="100" width="100" height="80"/></bd:BPMNShape><bd:BPMNEdge id="Edge" bpmnElement="Flow"><d:waypoint x="200" y="140"/><d:waypoint x="300" y="140"/><d:waypoint x="300" y="180"/><d:waypoint x="400" y="180"/></bd:BPMNEdge></bd:BPMNPlane>')
    document = parse_standard_bpmn_document(xml)
    original = document.normative_document
    point = next(o for o in original.occurrences if o.name.local_name == 'waypoint')
    batch = BpmnNormativeOperationBatchV1(expected_graph_sha256=normative_authoring_graph_sha256(original), operations=[BpmnSetAttributeV1(occurrence_key=point.key, name=BpmnExpandedNameV1(local_name='x'), lexical='225.5')])
    candidate = apply_verified_di_operations(original, batch).document
    fast = project_existing_di_edit(document, candidate)
    assert fast is not None
    assert fast.model_dump(mode='json') == project_bpmn_normative_document(candidate).document.model_dump(mode='json')


def test_fast_route_growth_matches_strict_validation_and_rejects_orphaned_new_points():
    from app.bpmn.normative_codec import _only_di_geometry_changed
    from app.bpmn.normative_authoring_contract import BpmnPublicMoveDiShapeV1
    from app.bpmn.normative_operations import apply_verified_di_operations, apply_bpmn_normative_operations
    from app.bpmn.normative_public_operations import compile_public_di_shape_operations
    from app.bpmn.standard_import import parse_standard_bpmn_document
    xml = DI_XML.replace('xmlns:dc=', 'xmlns:d="http://www.omg.org/spec/DD/20100524/DI" xmlns:dc=')
    xml = xml.replace('</b:process>', '<b:task id="Task2" name="After"/><b:sequenceFlow id="Flow" sourceRef="Task" targetRef="Task2"/></b:process>')
    xml = xml.replace('</bd:BPMNPlane>', '<bd:BPMNShape id="Shape2" bpmnElement="Task2"><dc:Bounds x="400" y="100" width="100" height="80"/></bd:BPMNShape><bd:BPMNEdge id="Edge" bpmnElement="Flow"><d:waypoint x="200" y="140"/><d:waypoint x="400" y="140"/></bd:BPMNEdge></bd:BPMNPlane>')
    document = parse_standard_bpmn_document(xml)
    original = document.normative_document
    batch = compile_public_di_shape_operations(document, [BpmnPublicMoveDiShapeV1(semantic_node_key='Task', x=125, y=160, width=100, height=80)], expected_graph_sha256=normative_authoring_graph_sha256(original), automatic_route_keys=frozenset({'Flow'}))
    fast = apply_verified_di_operations(original, batch)
    strict = apply_bpmn_normative_operations(original, batch)
    assert fast is not None and strict.applied
    assert fast.document.model_dump(mode='json') == strict.document.model_dump(mode='json')
    assert fast.serialized_xml == strict.serialized_xml
    new_keys = {o.key for o in fast.document.occurrences} - {o.key for o in original.occurrences}
    assert new_keys
    added = next(o for o in fast.document.occurrences if o.key in new_keys)
    parent = next(o for o in fast.document.occurrences if o.key == added.parent_key)
    for replacement in [parent.model_copy(update={'child_keys': [k for k in parent.child_keys if k != added.key]}), parent.model_copy(update={'child_keys': [*parent.child_keys, added.key]})]:
        bad = fast.document.model_copy(update={'occurrences': [replacement if o is parent else o for o in fast.document.occurrences]})
        assert not _only_di_geometry_changed(original, bad)
        with pytest.raises(BpmnNormativeDocumentError):
            serialize_bpmn_normative_document(bad, verified_di_edit_from=original)


def test_locked_geometry_path_reuses_verified_digest_without_changing_authority():
    from app.bpmn.normative_operations import apply_verified_di_operations
    original = parse_bpmn_normative_document(DI_XML)
    batch = di_batch(original)
    complete = apply_verified_di_operations(original, batch)
    reused = apply_verified_di_operations(
        original, batch,
        _verified_graph_sha256=batch.expected_graph_sha256,
        _defer_result_digest=True,
    )
    assert complete is not None and reused is not None
    assert reused.document == complete.document
    assert reused.serialized_xml == complete.serialized_xml
    # The transaction obtains this exact digest from its persisted payload.
    assert reused.result_graph_sha256 == ""
    assert normative_authoring_graph_sha256(reused.document) == complete.result_graph_sha256
    stale = batch.model_copy(update={"expected_graph_sha256": "0" * 64})
    assert apply_verified_di_operations(original, stale) is None
    assert apply_verified_di_operations(original, stale, _verified_graph_sha256=batch.expected_graph_sha256) is None


def test_incremental_persistence_is_byte_exact_and_keeps_previous_revision_unchanged():
    import orjson
    from app.bpmn.di_edit import project_existing_di_edit
    from app.bpmn.normative_operations import apply_verified_di_operations
    from app.bpmn.standard_import import parse_standard_bpmn_document
    from app.bpmn.verified_persistence import verified_process_document_payload
    previous = parse_standard_bpmn_document(DI_XML)
    raw = previous.model_dump(mode="json")
    before = orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)
    accepted = apply_verified_di_operations(previous.normative_document, di_batch(previous.normative_document))
    current = project_existing_di_edit(previous, accepted.document)
    payload = verified_process_document_payload(current, previous_document=previous, previous_payload=raw)
    assert orjson.dumps(payload, option=orjson.OPT_SORT_KEYS) == orjson.dumps(current.model_dump(mode="json"), option=orjson.OPT_SORT_KEYS)
    assert orjson.dumps(raw, option=orjson.OPT_SORT_KEYS) == before
    # Untouched occurrence JSON is shared read-only, changed coordinates are new.
    old = {o["key"]: o for o in raw["normative_document"]["occurrences"]}
    new = {o["key"]: o for o in payload["normative_document"]["occurrences"]}
    bounds = next(o for o in previous.normative_document.occurrences if o.name.local_name == "Bounds")
    assert new[bounds.key] is not old[bounds.key]
    assert new[previous.normative_document.definitions_key] is old[previous.normative_document.definitions_key]
    malformed = {**raw, "normative_document": {**raw["normative_document"], "occurrences": []}}
    assert verified_process_document_payload(current, previous_document=previous, previous_payload=malformed) == current.model_dump(mode="json")


def test_fast_storage_size_matches_existing_json_contract():
    import orjson
    doc = renamed(parse_bpmn_normative_document(XML), 'Révision 日本語\n"&<>')
    assert len(doc.model_dump_json().encode("utf-8")) == len(orjson.dumps(doc.model_dump(mode="json"), option=orjson.OPT_SORT_KEYS))


def test_reference_results_are_reused_only_for_a_proven_private_delta(monkeypatch):
    import app.bpmn.normative_codec as codec
    baseline = parse_bpmn_normative_document(XML)
    candidate = renamed(baseline, "After")
    calls = []
    def checked(*args, **kwargs):
        calls.append(True)
        return []
    monkeypatch.setattr(codec, "validate_bpmn_reference_integrity", checked)
    codec.serialize_bpmn_normative_document(candidate, verified_name_edit_from=baseline)
    assert calls
    calls.clear()
    codec.serialize_bpmn_normative_document(candidate, verified_name_edit_from=baseline, _reuse_verified_reference_checks=True)
    assert not calls
    # Merely requesting reuse provides no proof or permission to skip checks.
    codec.serialize_bpmn_normative_document(candidate, _reuse_verified_reference_checks=True)
    assert calls


def test_old_duplicate_reports_keep_distinct_findings_and_correct_counts():
    from app.bpmn.normative_authoring_service import _load_persisted_validation_report
    evidence = {"phase": "pre_apply", "valid": True, "error_count": 0, "warning_count": 3, "findings": [
        {"code": "process_without_lanes", "severity": "warning", "message": "No lanes", "element_refs": ["process:Process"]},
        {"code": "process_without_lanes", "severity": "warning", "message": "No lanes", "element_refs": ["process:Process"]},
        {"code": "process_without_lanes", "severity": "warning", "message": "No lanes", "element_refs": ["process:Other"]},
    ]}
    report = _load_persisted_validation_report(evidence)
    assert report.warning_count == 2
    assert [f.element_refs for f in report.findings] == [["process:Process"], ["process:Other"]]
    assert evidence["warning_count"] == 3 and len(evidence["findings"]) == 3


def test_process_level_lane_warning_is_reported_once_for_a_large_draft():
    from app.bpmn.schemas import BpmnProcessDocument
    from app.bpmn.validator import validate_document
    document = BpmnProcessDocument.model_validate({"process": {"key": "Process", "name": "Draft"}, "nodes": [{"key": f"Task_{i}", "name": "Review", "node_type": "bpmnTask"} for i in range(100)]})
    report = validate_document(document)
    assert sum(f.code == "process_without_lanes" for f in report.findings) == 1
    assert sum(f.code == "missing_outgoing_sequence" for f in report.findings) == 100


def test_private_metadata_compaction_is_lossless_and_shared_values_cannot_change():
    from pydantic import ValidationError
    from app.bpmn.compact_metadata import compact_normative_metadata
    xml = XML.replace('<b:task id="Task" name="Before"/>', ''.join(f'<b:task id="Task_{i}" name="Review"/>' for i in range(20)))
    document = parse_bpmn_normative_document(xml)
    # Parsing can already share immutable schema values. Supply independent
    # valid copies so this test still exercises the compactor itself.
    for occurrence in document.occurrences:
        for attribute in occurrence.attributes:
            attribute.binding = attribute.binding.model_copy(deep=True)
    before = document.model_dump(mode="json")
    previous_bindings = {id(a.binding) for o in document.occurrences for a in o.attributes}
    compact_normative_metadata(document)
    assert document.model_dump(mode="json") == before
    bindings = [a.binding for o in document.occurrences for a in o.attributes]
    assert len({id(value) for value in bindings}) < len(previous_bindings)
    task_names = [o.name for o in document.occurrences if o.name.local_name == "task"]
    assert len({id(value) for value in task_names}) == 1
    with pytest.raises(ValidationError): task_names[0].local_name = "forged"
    with pytest.raises(ValidationError): bindings[0].schema_fixed = "forged"
    with pytest.raises(TypeError): bindings[0].enum_values.append("forged")
    # The normal strict codec and exact persistence digest still agree.
    assert serialize_bpmn_normative_document(document)
    assert document.model_dump(mode="json") == before


def test_incremental_native_json_keeps_legacy_defaults_and_whitespace_normalization():
    import orjson
    from app.bpmn.di_edit import project_existing_di_edit
    from app.bpmn.normative_operations import apply_verified_di_operations
    from app.bpmn.schemas import BpmnProcessDocument
    from app.bpmn.standard_import import parse_standard_bpmn_document
    from app.bpmn.verified_persistence import verified_process_document_payload
    raw = parse_standard_bpmn_document(DI_XML).model_dump(mode="json")
    raw["nodes"][0]["name"] = "  Review  "
    raw["nodes"][0].pop("role")
    original_bytes = orjson.dumps(raw, option=orjson.OPT_SORT_KEYS)
    previous = BpmnProcessDocument.model_validate(raw)
    accepted = apply_verified_di_operations(previous.normative_document, di_batch(previous.normative_document))
    current = project_existing_di_edit(previous, accepted.document)
    payload = verified_process_document_payload(current, previous_document=previous, previous_payload=raw)
    assert orjson.dumps(payload, option=orjson.OPT_SORT_KEYS) == orjson.dumps(current.model_dump(mode="json"), option=orjson.OPT_SORT_KEYS)
    assert payload["nodes"][0]["name"] == "Review"
    assert "role" in payload["nodes"][0]
    assert orjson.dumps(raw, option=orjson.OPT_SORT_KEYS) == original_bytes


def test_native_json_memo_does_not_keep_its_process_document_alive():
    import gc
    import weakref
    from app.bpmn.standard_import import parse_standard_bpmn_document
    from app.bpmn.verified_persistence import remember_native_payload
    document = parse_standard_bpmn_document(DI_XML)
    reference = weakref.ref(document)
    remember_native_payload(document)
    del document
    gc.collect()
    assert reference() is None


def test_projection_hashes_remain_byte_compatible_with_saved_revisions():
    from pathlib import Path
    from app.bpmn.compact_metadata import compact_normative_metadata
    from app.bpmn.normative_codec import normative_graph_sha256, normative_semantic_graph_sha256, normative_di_graph_sha256, normative_lexical_graph_sha256
    expected = json.loads((Path(__file__).parent / "fixtures/bpmn-projection-digests.json").read_text())
    for key, document in [("name", parse_bpmn_normative_document(XML)), ("di", parse_bpmn_normative_document(DI_XML)), ("unicode", renamed(parse_bpmn_normative_document(XML), 'Révision 日本語 & <quoted>'))]:
        compact_normative_metadata(document)
        for name, fn in [("graph", normative_graph_sha256), ("semantic", normative_semantic_graph_sha256), ("di", normative_di_graph_sha256), ("lexical", normative_lexical_graph_sha256)]:
            assert fn(document) == expected[key][name]


def test_shared_projection_metadata_cannot_be_changed_between_requests():
    from app.bpmn.compact_metadata import compact_normative_metadata
    from app.bpmn.normative_codec import _attribute_binding_payload
    document = parse_bpmn_normative_document(XML)
    compact_normative_metadata(document)
    binding = next(o for o in document.occurrences if o.xml_id == "Task").attributes[0].binding
    payload = _attribute_binding_payload(binding)
    before = json.dumps(payload, sort_keys=True)
    with pytest.raises(TypeError): payload["schema_fixed"] = "forged"
    assert json.dumps(_attribute_binding_payload(binding), sort_keys=True) == before


def test_rename_keeps_unchanged_native_bindings_and_exact_json():
    from app.bpmn.normative_authoring_service import _project_simple_element_edit
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    from app.bpmn.standard_import import parse_standard_bpmn_document
    from app.bpmn.verified_persistence import verified_process_document_payload
    previous = parse_standard_bpmn_document(DI_XML)
    authority = renamed(previous.normative_document, "After")
    selection = previous.normative_projection_selection
    current = _project_simple_element_edit(
        previous, authority,
        BpmnPublicEditElementV1(semantic_node_key="Task", node_type="bpmnTask", name="After", subtype="task"),
        process_occurrence_key=selection.process_occurrence_key,
        diagram_occurrence_key=selection.diagram_occurrence_key,
    )
    assert current is not None
    assert all(a is b for a, b in zip(current.normative_projection_bindings, previous.normative_projection_bindings))
    payload = verified_process_document_payload(current, previous_document=previous, previous_payload=previous.model_dump(mode="json"))
    assert payload == current.model_dump(mode="json")
    assert current.nodes[0].name == "After"
    assert previous.nodes[0].name == "Review"


def test_dense_native_replacement_uses_linear_field_serialization(monkeypatch):
    from app.bpmn.schemas import BpmnProcessDocument
    from app.bpmn.verified_persistence import _native_model_payload
    previous = BpmnProcessDocument.model_validate({"process": {"key": "P", "name": "Draft"}, "nodes": [{"key": f"Task_{i}", "name": "Review", "node_type": "bpmnTask"} for i in range(100)]})
    current = previous.model_copy(update={"nodes": [node.model_copy(update={"name": "After"}) for node in previous.nodes]})
    dump = BpmnProcessDocument.model_dump
    def checked(self, *args, **kwargs):
        include = kwargs.get("include")
        assert not isinstance(include, dict) or not isinstance(include.get("nodes"), set)
        return dump(self, *args, **kwargs)
    monkeypatch.setattr(BpmnProcessDocument, "model_dump", checked)
    assert _native_model_payload(current, previous, previous.model_dump(mode="json")) == current.model_dump(mode="json")


@pytest.mark.parametrize("scope,lexical", [("all", False), ("semantic", False), ("di", False), ("all", True)])
def test_streamed_projection_digest_matches_full_canonical_json(scope, lexical):
    import orjson
    from app.bpmn.normative_codec import _graph_projection, _projection_sha256
    for document in [parse_bpmn_normative_document(DI_XML), renamed(parse_bpmn_normative_document(XML), "日本語 & Révision\n")]:
        complete = _graph_projection(document, scope=scope, lexical=lexical)
        streamed = _graph_projection(document, scope=scope, lexical=lexical, _stream_occurrences=True)
        expected = hashlib.sha256(orjson.dumps(complete, option=orjson.OPT_SORT_KEYS)).hexdigest()
        assert _projection_sha256(streamed) == expected
