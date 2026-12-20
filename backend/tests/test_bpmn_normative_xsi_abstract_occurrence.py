from __future__ import annotations

import pytest

from app.bpmn.normative_codec import (
    BpmnNormativeDocumentError,
    normative_graph_equivalent,
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
)
from app.bpmn.normative_content_model import (
    resolve_content_binding,
    validate_content_binding,
    validate_sibling_content,
)
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark
from app.bpmn.xml_validation import validate_bpmn_xml


XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XSD_NS = "http://www.w3.org/2001/XMLSchema"


def _document(xsi_type: str | None) -> str:
    type_attribute = f' xsi:type="bpmn:{xsi_type}"' if xsi_type is not None else ""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="{BPMN_MODEL_NS}"
    xmlns:xsi="{XSI_NS}"
    id="Definitions_Abstract_Typed"
    targetNamespace="urn:costruct:test:abstract-typed">
  <bpmn:process id="Process_Abstract_Typed">
    <bpmn:flowElement{type_attribute} id="Typed_Flow_Element" name="Typed" />
  </bpmn:process>
</bpmn:definitions>'''


def _error_codes(report) -> set[str]:
    return {item.code for item in report.errors}


@pytest.mark.parametrize(
    "effective_type",
    ("tTask", "tSubProcess", "tAdHocSubProcess", "tTransaction"),
)
def test_abstract_declared_flow_element_accepts_concrete_derived_xsi_type(
    effective_type: str,
) -> None:
    flow_element = clark(BPMN_MODEL_NS, "flowElement")
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=flow_element,
    )

    assert binding is not None
    assert binding.element_abstract is True
    assert binding.resolved_child_type_qname == clark(BPMN_MODEL_NS, "tFlowElement")
    assert validate_content_binding(
        binding,
        child_xsi_type_qname=clark(BPMN_MODEL_NS, effective_type),
    ).valid
    assert validate_sibling_content(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qnames=(flow_element,),
        child_xsi_type_qnames=(clark(BPMN_MODEL_NS, effective_type),),
    ).valid


def test_abstract_declared_flow_element_still_rejects_missing_abstract_or_unrelated_type() -> None:
    flow_element = clark(BPMN_MODEL_NS, "flowElement")
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=flow_element,
    )
    assert binding is not None and binding.element_abstract

    missing = validate_content_binding(binding)
    still_abstract = validate_content_binding(
        binding,
        child_xsi_type_qname=clark(BPMN_MODEL_NS, "tFlowElement"),
    )
    unrelated = validate_content_binding(
        binding,
        child_xsi_type_qname=clark(BPMN_MODEL_NS, "tMessage"),
    )

    assert "abstract_element_occurrence_not_allowed" in _error_codes(missing)
    assert "abstract_element_occurrence_not_allowed" in _error_codes(still_abstract)
    assert "xsi_type_not_derived_from_declared_type" in _error_codes(unrelated)


@pytest.mark.parametrize(
    "effective_type",
    ("tTask", "tSubProcess", "tAdHocSubProcess", "tTransaction"),
)
def test_concrete_xsi_typed_flow_element_round_trips_with_effective_type(
    effective_type: str,
) -> None:
    source = parse_bpmn_normative_document(_document(effective_type))
    occurrence = next(
        item for item in source.occurrences if item.xml_id == "Typed_Flow_Element"
    )

    assert occurrence.name.clark_name == clark(BPMN_MODEL_NS, "flowElement")
    assert occurrence.declared_type is not None
    assert occurrence.declared_type.clark_name == clark(BPMN_MODEL_NS, "tFlowElement")
    assert occurrence.effective_type is not None
    assert occurrence.effective_type.clark_name == clark(BPMN_MODEL_NS, effective_type)
    assert occurrence.compositor is not None
    assert occurrence.compositor.element_abstract is True

    serialized = serialize_bpmn_normative_document(source)
    assert f'xsi:type="bpmn:{effective_type}"' in serialized
    reparsed = parse_bpmn_normative_document(serialized)
    assert normative_graph_equivalent(source, reparsed)


@pytest.mark.parametrize("xsi_type", (None, "tFlowElement", "tMessage"))
def test_pinned_xsd_still_rejects_non_concrete_or_unrelated_flow_element_type(
    xsi_type: str | None,
) -> None:
    with pytest.raises(BpmnNormativeDocumentError) as caught:
        parse_bpmn_normative_document(_document(xsi_type))

    assert caught.value.code == "normative_xsd_validation_failed"


def test_lax_foreign_wildcard_keeps_external_xsi_type_under_xsd_authority() -> None:
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions
    xmlns:bpmn="{BPMN_MODEL_NS}"
    xmlns:xsi="{XSI_NS}"
    xmlns:xsd="{XSD_NS}"
    xmlns:vendor="urn:costruct:test:vendor"
    id="Definitions_Foreign_Typed"
    targetNamespace="urn:costruct:test:foreign-typed">
  <bpmn:process id="Process_Foreign_Typed">
    <bpmn:extensionElements>
      <vendor:payload xsi:type="xsd:string">opaque</vendor:payload>
    </bpmn:extensionElements>
  </bpmn:process>
</bpmn:definitions>'''

    source = parse_bpmn_normative_document(xml)
    payload = next(
        item
        for item in source.occurrences
        if item.name.clark_name == clark("urn:costruct:test:vendor", "payload")
    )

    assert payload.declared_type is None
    assert payload.effective_type is not None
    assert payload.effective_type.clark_name == clark(XSD_NS, "string")
    serialized = serialize_bpmn_normative_document(source)
    assert normative_graph_equivalent(
        source,
        parse_bpmn_normative_document(serialized),
    )


@pytest.mark.parametrize(
    "effective_type",
    ("tSubProcess", "tAdHocSubProcess", "tTransaction"),
)
def test_xsi_typed_embedded_subprocess_io_finding_binds_exact_child_and_owner(
    effective_type: str,
) -> None:
    xml = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:xsi="{XSI_NS}" targetNamespace="urn:abstract-typed-direct-io">
 <bpmn:process id="Process">
  <bpmn:flowElement id="Owner" xsi:type="bpmn:{effective_type}">
   <bpmn:ioSpecification id="ForbiddenIO">
    <bpmn:inputSet id="InputSet"/><bpmn:outputSet id="OutputSet"/>
   </bpmn:ioSpecification>
  </bpmn:flowElement>
 </bpmn:process>
</bpmn:definitions>'''

    parsed = parse_bpmn_normative_document(xml)
    assert parse_bpmn_normative_document(
        serialize_bpmn_normative_document(parsed)
    )
    result = validate_bpmn_xml(xml, normative_authority=True)
    findings = [
        item for item in result.report.findings
        if item.code == "xml_embedded_subprocess_direct_io_forbidden"
    ]

    assert len(findings) == 1
    assert findings[0].element_refs == ["xml:ForbiddenIO", "xml:Owner"]
    assert findings[0].data["normative_rule_id"] == (
        "omg-bpmn-2.0.2-10.3.1-embedded-subprocess-direct-io"
    )
