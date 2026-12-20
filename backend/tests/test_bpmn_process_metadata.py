from __future__ import annotations

from xml.etree import ElementTree

import pytest

from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.layout import layout_document
from app.bpmn.normative_codec import BpmnNormativeDocumentError
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.standard_import import parse_standard_bpmn_document
from app.bpmn.xml_codec import serialize_bpmn_document
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark


def _standard_process_xml(attribute: str = "") -> str:
    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 targetNamespace="urn:process-metadata">
 <bpmn:process id="Process" name="Metadata process"{attribute}>
  <bpmn:task id="Task" name="Retained task"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram">
  <bpmndi:BPMNPlane id="Plane" bpmnElement="Process">
   <bpmndi:BPMNShape id="TaskShape" bpmnElement="Task">
    <dc:Bounds x="120" y="100" width="100" height="80"/>
   </bpmndi:BPMNShape>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


@pytest.mark.parametrize(
    ("attribute", "expected", "canonical_lexical"),
    [
        pytest.param("", None, None, id="omitted-no-xsd-default"),
        pytest.param(' isExecutable="false"', False, "false", id="explicit-false"),
        pytest.param(' isExecutable="true"', True, "true", id="explicit-true"),
        pytest.param(' isExecutable="0"', False, "0", id="xsd-zero"),
        pytest.param(' isExecutable="1"', True, "1", id="xsd-one"),
    ],
)
def test_process_is_executable_round_trips_as_metadata(
    attribute: str,
    expected: bool | None,
    canonical_lexical: str | None,
) -> None:
    source_document = parse_standard_bpmn_document(_standard_process_xml(attribute))

    assert source_document.process.is_executable is expected
    assert source_document.model_dump(mode="json")["process"]["is_executable"] is expected

    canonical = serialize_bpmn_document(source_document, layout_document(source_document))
    root = ElementTree.fromstring(canonical.xml)
    process = root.find(clark(BPMN_MODEL_NS, "process"))
    assert process is not None
    assert process.attrib.get("isExecutable") == canonical_lexical

    canonical_document = parse_standard_bpmn_document(canonical.xml)
    assert canonical_document.process.is_executable is expected
    assert canonical_document.process == source_document.process


def test_process_is_executable_schema_default_preserves_omission() -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "process", "name": "Metadata process"},
    })

    assert document.process.is_executable is None
    assert document.process.model_dump(mode="json")["is_executable"] is None

    with pytest.raises(ValueError, match="is_executable"):
        BpmnProcessDocument.model_validate({
            "process": {
                "key": "process",
                "name": "Metadata process",
                "is_executable": "true",
            },
        })


def test_process_is_executable_rejects_invalid_xsd_boolean() -> None:
    with pytest.raises(BpmnNormativeDocumentError) as raised:
        parse_standard_bpmn_document(_standard_process_xml(' isExecutable="yes"'))
    assert raised.value.code == "normative_xsd_validation_failed"
    assert raised.value.findings


def test_process_is_executable_is_in_scope_semantic_metadata() -> None:
    row = next(
        item
        for item in capability_manifest().attribute_placements
        if item.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
        and item.attribute_qname == "isExecutable"
    )

    assert row.classification == "lossless_semantic_only"
    assert row.use == "optional"
    assert row.default is None
    assert row.evidence.addressability == "semantic_key"
    assert row.evidence.di == "not_applicable"
