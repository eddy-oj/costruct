from __future__ import annotations

import pytest

from app.bpmn.reference_integrity import validate_bpmn_reference_integrity
from app.bpmn.xsd_registry import XSD_NS


MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
WSDL_NS = "http://schemas.xmlsoap.org/wsdl/"


@pytest.fixture(autouse=True)
def reset_database() -> None:
    """This module is pure XML validation and must not initialize a test DB."""


def _definitions(
    body: str,
    *,
    namespace: str = "urn:root",
    namespaces: str = "",
) -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL_NS}"
                  targetNamespace="{namespace}"
                  {namespaces}>
  {body}
</bpmn:definitions>'''


def _import(namespace: str, location: str, import_type: str = MODEL_NS) -> str:
    return (
        f'<bpmn:import namespace="{namespace}" location="{location}" '
        f'importType="{import_type}"/>'
    )


def _catalog(namespace: str, location: str, xml: str) -> dict[str, str]:
    return {"namespace": namespace, "location": location, "xml": xml}


def _codes(xml: str, catalog: list[dict[str, str]]) -> list[str]:
    return [
        item.code
        for item in validate_bpmn_reference_integrity(xml, import_catalog=catalog)
    ]


def test_xsd_catalog_is_compiled_before_legal_global_declarations_are_indexed() -> None:
    root = _definitions(
        _import("urn:types", "types.xsd", XSD_NS)
        + '<bpmn:itemDefinition id="Item" structureRef="types:ExternalType"/>',
        namespaces='xmlns:types="urn:types"',
    )
    invalid_xsd = f'''<xsd:schema xmlns:xsd="{XSD_NS}" targetNamespace="urn:types">
  <xsd:notADeclaration name="ExternalType"/>
</xsd:schema>'''

    codes = _codes(root, [_catalog("urn:types", "types.xsd", invalid_xsd)])

    assert "bpmn_import_xsd_invalid" in codes
    assert "bpmn_external_reference_unverified" in codes


def test_compiled_xsd_catalog_indexes_a_legal_global_type() -> None:
    root = _definitions(
        _import("urn:types", "types.xsd", XSD_NS)
        + '<bpmn:itemDefinition id="Item" structureRef="types:ExternalType"/>',
        namespaces='xmlns:types="urn:types"',
    )
    valid_xsd = f'''<xsd:schema xmlns:xsd="{XSD_NS}" targetNamespace="urn:types">
  <xsd:complexType name="ExternalType">
    <xsd:sequence/>
  </xsd:complexType>
</xsd:schema>'''

    assert validate_bpmn_reference_integrity(
        root,
        import_catalog=[_catalog("urn:types", "types.xsd", valid_xsd)],
    ) == ()


def test_xsd_catalog_compiles_transitive_dependencies_from_memory_only() -> None:
    root = _definitions(
        _import("urn:types", "schemas/types.xsd", XSD_NS)
        + '<bpmn:itemDefinition id="Item" structureRef="types:ExternalType"/>',
        namespaces='xmlns:types="urn:types"',
    )
    types_xsd = f'''<xsd:schema xmlns:xsd="{XSD_NS}"
    xmlns:values="urn:values" targetNamespace="urn:types">
  <xsd:import namespace="urn:values" schemaLocation="values.xsd"/>
  <xsd:complexType name="ExternalType">
    <xsd:sequence><xsd:element name="value" type="values:ValueType"/></xsd:sequence>
  </xsd:complexType>
</xsd:schema>'''
    values_xsd = f'''<xsd:schema xmlns:xsd="{XSD_NS}" targetNamespace="urn:values">
  <xsd:simpleType name="ValueType">
    <xsd:restriction base="xsd:string"/>
  </xsd:simpleType>
</xsd:schema>'''

    assert validate_bpmn_reference_integrity(root, import_catalog=[
        _catalog("urn:types", "schemas/types.xsd", types_xsd),
        _catalog("urn:values", "schemas/values.xsd", values_xsd),
    ]) == ()


def test_wsdl_catalog_is_unverified_without_a_pinned_normative_schema() -> None:
    root = _definitions(
        _import("urn:service", "service.wsdl", WSDL_NS)
        + '<bpmn:itemDefinition id="Item" structureRef="service:ExternalType"/>',
        namespaces='xmlns:service="urn:service"',
    )
    arbitrary_wsdl = f'''<wsdl:definitions xmlns:wsdl="{WSDL_NS}" targetNamespace="urn:service">
  <wsdl:garbage name="ExternalType"/>
</wsdl:definitions>'''

    codes = _codes(
        root,
        [_catalog("urn:service", "service.wsdl", arbitrary_wsdl)],
    )

    assert "bpmn_import_wsdl_unverified" in codes
    assert "bpmn_external_reference_unverified" in codes


def test_dangling_reference_in_imported_bpmn_blocks_root_with_location() -> None:
    root = _definitions(
        _import("urn:external", "external.bpmn")
        + '<bpmn:process id="Root"><bpmn:sendTask id="Send" '
        'messageRef="external:Message"/></bpmn:process>',
        namespaces='xmlns:external="urn:external"',
    )
    external = _definitions(
        '<bpmn:message id="Message"/>'
        '<bpmn:process id="External">'
        '<bpmn:task id="Source"/><bpmn:task id="Target"/>'
        '<bpmn:sequenceFlow id="Broken" sourceRef="Source" targetRef="Missing"/>'
        '</bpmn:process>',
        namespace="urn:external",
    )

    findings = validate_bpmn_reference_integrity(
        root,
        import_catalog=[_catalog("urn:external", "external.bpmn", external)],
    )

    dangling = next(item for item in findings if item.code == "bpmn_reference_unresolved")
    assert "import:external.bpmn#Broken:targetRef" in dangling.element_refs
    assert dangling.data["import_location"] == "external.bpmn"


def test_transitive_bpmn_references_are_checked_and_cycles_are_bounded() -> None:
    root = _definitions(
        _import("urn:a", "a.bpmn")
        + '<bpmn:process id="Root"><bpmn:sendTask id="RootSend" '
        'messageRef="a:MessageA"/></bpmn:process>',
        namespaces='xmlns:a="urn:a"',
    )
    document_a = _definitions(
        _import("urn:b", "b.bpmn")
        + '<bpmn:message id="MessageA"/>'
        '<bpmn:process id="ProcessA"><bpmn:sendTask id="SendA" '
        'messageRef="b:MessageB"/></bpmn:process>',
        namespace="urn:a",
        namespaces='xmlns:b="urn:b"',
    )
    document_b = _definitions(
        _import("urn:a", "a.bpmn")
        + '<bpmn:message id="MessageB"/>'
        '<bpmn:process id="ProcessB"><bpmn:sendTask id="SendB" '
        'messageRef="a:MessageA"/></bpmn:process>',
        namespace="urn:b",
        namespaces='xmlns:a="urn:a"',
    )

    assert validate_bpmn_reference_integrity(root, import_catalog=[
        _catalog("urn:a", "a.bpmn", document_a),
        _catalog("urn:b", "b.bpmn", document_b),
    ]) == ()


def test_dangling_reference_in_second_level_bpmn_import_is_attributed() -> None:
    root = _definitions(
        _import("urn:a", "a.bpmn")
        + '<bpmn:process id="Root"><bpmn:sendTask id="RootSend" '
        'messageRef="a:MessageA"/></bpmn:process>',
        namespaces='xmlns:a="urn:a"',
    )
    document_a = _definitions(
        _import("urn:b", "b.bpmn") + '<bpmn:message id="MessageA"/>',
        namespace="urn:a",
    )
    document_b = _definitions(
        '<bpmn:process id="ProcessB">'
        '<bpmn:task id="Source"/><bpmn:task id="Target"/>'
        '<bpmn:sequenceFlow id="BrokenB" sourceRef="Source" targetRef="Absent"/>'
        '</bpmn:process>',
        namespace="urn:b",
    )

    findings = validate_bpmn_reference_integrity(root, import_catalog=[
        _catalog("urn:a", "a.bpmn", document_a),
        _catalog("urn:b", "b.bpmn", document_b),
    ])

    dangling = next(item for item in findings if item.code == "bpmn_reference_unresolved")
    assert "import:b.bpmn#BrokenB:targetRef" in dangling.element_refs
    assert dangling.data["import_location"] == "b.bpmn"


def test_bpmn_import_graph_depth_limit_still_applies_to_catalog_recursion() -> None:
    root = _definitions(_import("urn:1", "1.bpmn"))
    catalog: list[dict[str, str]] = []
    for index in range(1, 6):
        next_import = (
            _import(f"urn:{index + 1}", f"{index + 1}.bpmn")
            if index < 5
            else ""
        )
        catalog.append(_catalog(
            f"urn:{index}",
            f"{index}.bpmn",
            _definitions(next_import, namespace=f"urn:{index}"),
        ))

    findings = validate_bpmn_reference_integrity(root, import_catalog=catalog)

    exceeded = next(item for item in findings if item.code == "bpmn_import_depth_exceeded")
    assert "import:5.bpmn" in exceeded.element_refs
