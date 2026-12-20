"""Completed graph walks must release state without a full cyclic-GC pause."""
import gc
import weakref
from xml.etree import ElementTree

from app.bpmn.normative_codec import parse_bpmn_normative_document
from app.bpmn.normative_operations import _GraphState
from app.bpmn.standard_import import _ImportTokenLedger

XML = '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="D" targetNamespace="urn:release"><process id="P"><task id="T"/></process></definitions>'


def test_graph_rebuild_releases_its_operation_state_without_cyclic_collection():
    document = parse_bpmn_normative_document(XML)
    previous = document.model_dump(mode="json")
    enabled = gc.isenabled()
    gc.disable()
    try:
        state = _GraphState(document)
        state.rebuild()
        reference = weakref.ref(state)
        assert state.ordered == document.occurrences
        assert all(before is after for before, after in zip(document.occurrences, state.ordered))
        del state
        assert reference() is None
        assert document.model_dump(mode="json") == previous
    finally:
        if enabled:
            gc.enable()


def test_import_token_walk_releases_its_ledger_without_cyclic_collection():
    enabled = gc.isenabled()
    gc.disable()
    try:
        ledger = _ImportTokenLedger(ElementTree.fromstring(XML))
        reference = weakref.ref(ledger)
        assert ledger._remaining
        del ledger
        assert reference() is None
    finally:
        if enabled:
            gc.enable()


def test_lane_participant_lookup_releases_document_without_cyclic_collection():
    from app.bpmn.schemas import BpmnProcessDocument
    from app.bpmn.validator import _participant_for_lane
    document = BpmnProcessDocument.model_validate({"process": {"key": "P", "name": "Draft"}, "lanes": [{"key": "Parent", "name": "Parent"}, {"key": "Child", "name": "Child", "parent_lane_key": "Parent"}]})
    reference = weakref.ref(document)
    enabled = gc.isenabled()
    gc.disable()
    try:
        assert _participant_for_lane(document, "Child") == "P"
        del document
        assert reference() is None
    finally:
        if enabled:
            gc.enable()


def test_xml_validation_releases_its_parsed_tree_without_cyclic_collection(monkeypatch):
    import app.bpmn.xml_validation as validation
    # Finish registry setup before observing request-local XML input trees.
    validation.validate_bpmn_xml(XML)
    parse = ElementTree.fromstring
    references = []
    def traced(*args, **kwargs):
        root = parse(*args, **kwargs)
        if root.attrib.get("id") == "D":
            references.append(weakref.ref(root))
        return root
    monkeypatch.setattr(ElementTree, "fromstring", traced)
    enabled = gc.isenabled()
    gc.disable()
    try:
        result = validation.validate_bpmn_xml(XML)
        assert result.xsd_validation_performed
        assert references and all(reference() is None for reference in references)
    finally:
        if enabled:
            gc.enable()


def test_semantic_validation_releases_temporary_findings_without_cyclic_collection():
    from app.bpmn.schemas import BpmnProcessDocument
    from app.bpmn.validator import validate_document
    document = BpmnProcessDocument.model_validate({"process": {"key": "P", "name": "Draft"}, "nodes": [{"key": "Task", "name": "Review", "node_type": "bpmnTask"}]})
    validate_document(document)
    enabled = gc.isenabled()
    gc.disable()
    try:
        report = validate_document(document)
        assert report.findings
        references = [weakref.ref(finding) for finding in report.findings]
        del report
        assert all(reference() is None for reference in references)
    finally:
        if enabled:
            gc.enable()
