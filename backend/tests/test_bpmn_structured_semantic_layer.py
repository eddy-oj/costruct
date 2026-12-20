from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Iterable
from uuid import UUID

import pytest
import pytest_asyncio
from lxml import etree
from pydantic import ValidationError
from sqlalchemy import select

from app.bpmn.io_service import (
    commit_bpmn_xml_import,
    export_bpmn_definition_xml,
    preview_bpmn_xml_import,
)
from app.bpmn.normative_codec import (
    BpmnNormativeDocumentError,
    normative_di_graph_sha256,
    normative_graph_equivalent,
    normative_graph_sha256,
    normative_semantic_graph_sha256,
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
    translate_bpmn_normative_di,
)
from app.bpmn.normative_document import BpmnNormativeDocumentV1
from app.bpmn.reference_integrity import validate_bpmn_reference_integrity
from app.bpmn.xsd_validation import PINNED_OMG_BPMN_202_XSD_VALIDATOR
from app.bpmn.xsd_registry import clark, normative_xsd_registry, split_clark
from app.database import SessionLocal
from app.models import BpmnDefinition, Board, Organization, Project, User


MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XSD = "http://www.w3.org/2001/XMLSchema"
COSTRUCT = "https://costruct.app/schema/bpmn/1.0"


ROOT_EVENT_DEFINITION_NAMES = (
    "cancelEventDefinition",
    "compensateEventDefinition",
    "conditionalEventDefinition",
    "errorEventDefinition",
    "escalationEventDefinition",
    "linkEventDefinition",
    "messageEventDefinition",
    "signalEventDefinition",
    "terminateEventDefinition",
    "timerEventDefinition",
)


@dataclass(frozen=True, slots=True)
class StructuredSemanticFixture:
    name: str
    xml: str
    tracked_local_names: frozenset[str]
    expected_reference_values: frozenset[str] = frozenset()
    expected_qname_bindings: frozenset[tuple[str, str]] = frozenset()
    expected_foreign_local_names: frozenset[str] = frozenset()
    import_catalog: tuple[dict[str, str], ...] = ()


def _document(
    name: str,
    *,
    namespace_declarations: str = "",
    imports: str = "",
    root_elements: str = "",
    process_header: str = "",
    flow_elements_before_start: str = "",
    middle_element: str = '<bpmn:task id="Task" name="Review"/>',
    second_flow_body: str = "",
    artifacts: str = "",
    extra_shapes: str = "",
) -> str:
    flow_two = (
        '<bpmn:sequenceFlow id="Flow_2" sourceRef="Task" targetRef="End">'
        f"{second_flow_body}</bpmn:sequenceFlow>"
        if second_flow_body
        else '<bpmn:sequenceFlow id="Flow_2" sourceRef="Task" targetRef="End"/>'
    )
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL}"
 xmlns:bpmndi="{BPMNDI}" xmlns:dc="{DC}" xmlns:di="{DI}"
 {namespace_declarations} id="Definitions_{name}"
 targetNamespace="urn:costruct:test:structured:{name}">
 {imports}
 {root_elements}
 <bpmn:process id="Process" name="Structured {name}" isExecutable="false">
  {process_header}
  {flow_elements_before_start}
  <bpmn:startEvent id="Start" name="Start"/>
  {middle_element}
  <bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="Flow_1" sourceRef="Start" targetRef="Task"/>
  {flow_two}
  {artifacts}
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram_{name}">
  <bpmndi:BPMNPlane id="Plane_{name}" bpmnElement="Process">
   <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start">
    <dc:Bounds x="100" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_Task" bpmnElement="Task">
    <dc:Bounds x="230" y="98" width="100" height="80"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="Shape_End" bpmnElement="End">
    <dc:Bounds x="430" y="120" width="36" height="36"/>
   </bpmndi:BPMNShape>
   {extra_shapes}
   <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1">
    <di:waypoint x="136" y="138"/><di:waypoint x="230" y="138"/>
   </bpmndi:BPMNEdge>
   <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2">
    <di:waypoint x="330" y="138"/><di:waypoint x="430" y="138"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


EVENT_DEFINITION_XML = "".join((
    '<bpmn:cancelEventDefinition id="Reusable_Cancel"/>',
    '<bpmn:compensateEventDefinition id="Reusable_Compensate" waitForCompletion="false"/>',
    '<bpmn:conditionalEventDefinition id="Reusable_Conditional">'
    '<bpmn:condition id="Reusable_Condition">risk &gt; 7</bpmn:condition>'
    '</bpmn:conditionalEventDefinition>',
    '<bpmn:errorEventDefinition id="Reusable_Error"/>',
    '<bpmn:escalationEventDefinition id="Reusable_Escalation"/>',
    '<bpmn:linkEventDefinition id="Reusable_Link" name="Reusable hand-off"/>',
    '<bpmn:messageEventDefinition id="Reusable_Message"/>',
    '<bpmn:signalEventDefinition id="Reusable_Signal"/>',
    '<bpmn:terminateEventDefinition id="Reusable_Terminate"/>',
    '<bpmn:timerEventDefinition id="Reusable_Timer">'
    '<bpmn:timeCycle id="Reusable_Cycle">R3/PT5M</bpmn:timeCycle>'
    '</bpmn:timerEventDefinition>',
))


EVENT_DEFINITIONS = StructuredSemanticFixture(
    name="root_event_definitions",
    xml=_document("root_event_definitions", root_elements=EVENT_DEFINITION_XML),
    tracked_local_names=frozenset((*ROOT_EVENT_DEFINITION_NAMES, "condition", "timeCycle")),
)


DATA_AND_TAXONOMY = StructuredSemanticFixture(
    name="data_and_taxonomy",
    xml=_document(
        "data_and_taxonomy",
        root_elements=(
            '<bpmn:dataStore id="Store_Archive" name="Archive" '
            'capacity="250" isUnlimited="false"/>'
            '<bpmn:category id="Category_Risk" name="Risk taxonomy">'
            '<bpmn:categoryValue id="CategoryValue_Controls" value="Controls"/>'
            '<bpmn:categoryValue id="CategoryValue_Review" value="Manual review"/>'
            '</bpmn:category>'
        ),
        flow_elements_before_start=(
            '<bpmn:dataObject id="Data_Back" name="Case data" isCollection="true"/>'
            '<bpmn:dataObjectReference id="Data_Visible" name="Case file" '
            'dataObjectRef="Data_Back"/>'
            '<bpmn:dataStoreReference id="Store_Visible" name="Archive access" '
            'dataStoreRef="Store_Archive"/>'
        ),
        middle_element=(
            '<bpmn:task id="Task" name="Review">'
            '<bpmn:categoryValueRef>CategoryValue_Review</bpmn:categoryValueRef>'
            '</bpmn:task>'
        ),
        artifacts='<bpmn:group id="Group_Controls" categoryValueRef="CategoryValue_Controls"/>',
        extra_shapes=(
            '<bpmndi:BPMNShape id="Shape_Data" bpmnElement="Data_Visible">'
            '<dc:Bounds x="540" y="90" width="50" height="60"/>'
            '</bpmndi:BPMNShape>'
            '<bpmndi:BPMNShape id="Shape_Store" bpmnElement="Store_Visible">'
            '<dc:Bounds x="650" y="90" width="50" height="60"/>'
            '</bpmndi:BPMNShape>'
            '<bpmndi:BPMNShape id="Shape_Group" bpmnElement="Group_Controls">'
            '<dc:Bounds x="540" y="240" width="180" height="100"/>'
            '</bpmndi:BPMNShape>'
        ),
    ),
    tracked_local_names=frozenset({
        "dataStore", "category", "categoryValue", "dataObject",
        "dataObjectReference", "dataStoreReference", "categoryValueRef", "group",
    }),
    expected_reference_values=frozenset({
        "Data_Back", "Store_Archive", "CategoryValue_Review", "CategoryValue_Controls",
    }),
)


ITEM_IO_AND_EXPRESSIONS = StructuredSemanticFixture(
    name="item_io_expressions",
    xml=_document(
        "item_io_expressions",
        namespace_declarations=f'xmlns:xsi="{XSI}" xmlns:xsd="{XSD}"',
        root_elements=(
            '<bpmn:itemDefinition id="Item_Order" structureRef="xsd:string" '
            'isCollection="false" itemKind="Information"/>'
        ),
        process_header=(
            '<bpmn:ioSpecification id="IO_Process">'
            '<bpmn:dataInput id="DataInput_Order" name="Order input" '
            'itemSubjectRef="Item_Order" isCollection="false"/>'
            '<bpmn:dataOutput id="DataOutput_Result" name="Decision output" '
            'itemSubjectRef="Item_Order" isCollection="false"/>'
            '<bpmn:inputSet id="InputSet_Main" name="Inputs">'
            '<bpmn:dataInputRefs>DataInput_Order</bpmn:dataInputRefs>'
            '<bpmn:optionalInputRefs>DataInput_Order</bpmn:optionalInputRefs>'
            '<bpmn:whileExecutingInputRefs>DataInput_Order</bpmn:whileExecutingInputRefs>'
            '<bpmn:outputSetRefs>OutputSet_Main</bpmn:outputSetRefs>'
            '</bpmn:inputSet>'
            '<bpmn:outputSet id="OutputSet_Main" name="Outputs">'
            '<bpmn:dataOutputRefs>DataOutput_Result</bpmn:dataOutputRefs>'
            '<bpmn:optionalOutputRefs>DataOutput_Result</bpmn:optionalOutputRefs>'
            '<bpmn:whileExecutingOutputRefs>DataOutput_Result</bpmn:whileExecutingOutputRefs>'
            '<bpmn:inputSetRefs>InputSet_Main</bpmn:inputSetRefs>'
            '</bpmn:outputSet>'
            '</bpmn:ioSpecification>'
            '<bpmn:property id="Property_Order" name="Order property" '
            'itemSubjectRef="Item_Order"/>'
        ),
        middle_element=(
            '<bpmn:complexGateway id="Task" name="Decide">'
            '<bpmn:activationCondition id="Expression_Other">amount &gt; 10</bpmn:activationCondition>'
            '</bpmn:complexGateway>'
        ),
        second_flow_body=(
            '<bpmn:conditionExpression id="Expression_Formal" '
            'xsi:type="bpmn:tFormalExpression" language="urn:feel" '
            'evaluatesToTypeRef="Item_Order">approved = true</bpmn:conditionExpression>'
        ),
    ),
    tracked_local_names=frozenset({
        "itemDefinition", "ioSpecification", "dataInput", "dataOutput",
        "inputSet", "dataInputRefs", "optionalInputRefs", "whileExecutingInputRefs",
        "outputSetRefs", "outputSet", "dataOutputRefs", "optionalOutputRefs",
        "whileExecutingOutputRefs", "inputSetRefs", "property",
        "activationCondition", "conditionExpression",
    }),
    expected_reference_values=frozenset({
        "xsd:string", "Item_Order", "DataInput_Order", "DataOutput_Result",
        "InputSet_Main", "OutputSet_Main", "bpmn:tFormalExpression",
    }),
    expected_qname_bindings=frozenset({
        ("xsd:string", XSD),
        ("bpmn:tFormalExpression", MODEL),
    }),
)


DOCUMENTATION_AND_EXTENSION_ELEMENTS = StructuredSemanticFixture(
    name="documentation_extensions",
    xml=_document(
        "documentation_extensions",
        process_header=(
            '<bpmn:documentation id="Documentation_Process" textFormat="text/markdown">'
            '# Approval &amp; escalation</bpmn:documentation>'
            '<bpmn:extensionElements/>'
        ),
        middle_element=(
            '<bpmn:task id="Task" name="Review">'
            '<bpmn:documentation id="Documentation_Task" textFormat="text/plain">'
            'Retain exact documentation text.</bpmn:documentation>'
            '<bpmn:extensionElements/>'
            '</bpmn:task>'
        ),
    ),
    tracked_local_names=frozenset({"documentation", "extensionElements"}),
)


FOREIGN_EXTENSION_NAMESPACE = "urn:costruct:test:structured:foreign-extension"
FOREIGN_DEFAULT_NAMESPACE = "urn:costruct:test:structured:foreign-default"
NESTED_FOREIGN_MIXED_CONTENT = StructuredSemanticFixture(
    name="nested_foreign_mixed_content",
    xml=_document(
        "nested_foreign_mixed_content",
        namespace_declarations=f'xmlns:ext="{FOREIGN_EXTENSION_NAMESPACE}"',
        process_header=(
            '<bpmn:extensionElements>'
            f'<ext:payload xmlns="{FOREIGN_DEFAULT_NAMESPACE}" mode="strict">lead:'
            '<nested rank="1">nested:<plain xmlns="">plain text</plain>:nested-tail</nested>'
            ':payload-tail</ext:payload>'
            '</bpmn:extensionElements>'
        ),
    ),
    tracked_local_names=frozenset({"extensionElements", "payload", "nested", "plain"}),
    expected_foreign_local_names=frozenset({"payload", "nested", "plain"}),
)


EXTERNAL_TYPES_NAMESPACE = "urn:costruct:test:structured:external-types"
EXTERNAL_TYPES_LOCATION = "schemas/external-types.xsd"
EXTERNAL_TYPES_XSD = f'''<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:xsd="{XSD}" targetNamespace="{EXTERNAL_TYPES_NAMESPACE}"
 elementFormDefault="qualified">
 <xsd:complexType name="ExternalOrder">
  <xsd:sequence><xsd:element name="code" type="xsd:string"/></xsd:sequence>
 </xsd:complexType>
</xsd:schema>'''


IMPORT_DECLARATION = StructuredSemanticFixture(
    name="import_declaration",
    xml=_document(
        "import_declaration",
        namespace_declarations=f'xmlns:types="{EXTERNAL_TYPES_NAMESPACE}"',
        imports=(
            f'<bpmn:import namespace="{EXTERNAL_TYPES_NAMESPACE}" '
            f'location="{EXTERNAL_TYPES_LOCATION}" importType="{XSD}"/>'
        ),
        root_elements=(
            '<bpmn:itemDefinition id="Item_External" '
            'structureRef="types:ExternalOrder" itemKind="Information"/>'
        ),
    ),
    tracked_local_names=frozenset({"import", "itemDefinition"}),
    expected_reference_values=frozenset({"types:ExternalOrder"}),
    expected_qname_bindings=frozenset({("types:ExternalOrder", EXTERNAL_TYPES_NAMESPACE)}),
    import_catalog=({
        "namespace": EXTERNAL_TYPES_NAMESPACE,
        "location": EXTERNAL_TYPES_LOCATION,
        "xml": EXTERNAL_TYPES_XSD,
    },),
)


STRUCTURED_FIXTURES = (
    EVENT_DEFINITIONS,
    DATA_AND_TAXONOMY,
    ITEM_IO_AND_EXPRESSIONS,
    DOCUMENTATION_AND_EXTENSION_ELEMENTS,
    NESTED_FOREIGN_MIXED_CONTENT,
    IMPORT_DECLARATION,
)


def _semantic_walk(xml: str) -> Iterable[tuple[etree._Element, str]]:
    root = etree.fromstring(xml.encode())

    def walk(element: etree._Element, path: str):
        yield element, path
        occurrences: dict[tuple[str, str], int] = {}
        for child in element:
            if not isinstance(child.tag, str):
                continue
            child_qname = etree.QName(child)
            namespace = child_qname.namespace or ""
            if namespace == COSTRUCT:
                continue
            identity = (namespace, child_qname.localname)
            occurrences[identity] = occurrences.get(identity, 0) + 1
            identifier = child.attrib.get("id")
            segment = (
                f"{child_qname.localname}[id={identifier}]"
                if identifier
                else f"{child_qname.localname}[{occurrences[identity]}]"
            )
            yield from walk(child, f"{path}/{segment}")

    root_qname = etree.QName(root)
    root_identity = root.attrib.get("id") or "1"
    yield from walk(root, f"/{root_qname.localname}[id={root_identity}]")


def _selected_semantic_tokens(
    xml: str,
    local_names: frozenset[str],
) -> tuple[tuple[object, ...], ...]:
    tokens: list[tuple[object, ...]] = []
    for element, path in _semantic_walk(xml):
        qname = etree.QName(element)
        if (qname.namespace or "") == COSTRUCT or qname.localname not in local_names:
            continue
        attributes = tuple(sorted(
            (
                etree.QName(raw_name).namespace or "",
                etree.QName(raw_name).localname,
                value,
            )
            for raw_name, value in element.attrib.items()
            if (etree.QName(raw_name).namespace or "") != COSTRUCT
        ))
        text = element.text if element.text and element.text.strip() else None
        child_order = tuple(
            etree.QName(child).localname
            for child in element
            if isinstance(child.tag, str)
            and (etree.QName(child).namespace or "") != COSTRUCT
            and etree.QName(child).localname in local_names
        )
        tokens.append((path, qname.localname, attributes, text, child_order))
    return tuple(tokens)


_REFERENCE_ATTRIBUTES = frozenset({
    "activityRef", "attachedToRef", "calledElement", "categoryValueRef",
    "dataObjectRef", "dataStoreRef", "default", "errorRef",
    "escalationRef", "evaluatesToTypeRef", "itemSubjectRef", "messageRef",
    "operationRef", "processRef", "signalRef", "sourceRef", "structureRef",
    "targetRef",
})
_REFERENCE_TEXT_ELEMENTS = frozenset({
    "categoryValueRef", "dataInputRefs", "dataOutputRefs", "eventDefinitionRef",
    "inputSetRefs", "optionalInputRefs", "optionalOutputRefs", "outputSetRefs",
    "source", "target", "whileExecutingInputRefs", "whileExecutingOutputRefs",
})


def _reference_receipts(xml: str) -> tuple[tuple[str, str, str], ...]:
    receipts: list[tuple[str, str, str]] = []
    for element, path in _semantic_walk(xml):
        qname = etree.QName(element)
        if (qname.namespace or "") != MODEL:
            continue
        for raw_name, value in element.attrib.items():
            attribute = etree.QName(raw_name)
            if attribute.localname in _REFERENCE_ATTRIBUTES or (
                (attribute.namespace or "") == XSI and attribute.localname == "type"
            ):
                receipts.append((path, f"@{attribute.localname}", value))
        if qname.localname in _REFERENCE_TEXT_ELEMENTS and (element.text or "").strip():
            receipts.append((path, "text", element.text or ""))
    return tuple(receipts)


_QNAME_ATTRIBUTES = frozenset({
    "activityRef", "attachedToRef", "calledElement", "categoryValueRef",
    "dataStoreRef", "errorRef", "escalationRef", "evaluatesToTypeRef",
    "itemSubjectRef", "messageRef", "operationRef", "processRef", "signalRef",
    "sourceRef", "structureRef", "targetRef", "type",
})


def _prefixed_qname_bindings(xml: str) -> frozenset[tuple[str, str]]:
    bindings: set[tuple[str, str]] = set()
    for element, _path in _semantic_walk(xml):
        if (etree.QName(element).namespace or "") != MODEL:
            continue
        for raw_name, lexical in element.attrib.items():
            attribute = etree.QName(raw_name)
            if attribute.localname not in _QNAME_ATTRIBUTES or ":" not in lexical:
                continue
            prefix, _local = lexical.split(":", 1)
            namespace = element.nsmap.get(prefix)
            assert namespace is not None, f"Unbound QName prefix {prefix!r} in {lexical!r}"
            bindings.add((lexical, str(namespace)))
    return frozenset(bindings)


def _catalog(case: StructuredSemanticFixture) -> list[dict[str, str]]:
    return [dict(item) for item in case.import_catalog]


def _occurrences(
    document: BpmnNormativeDocumentV1,
    local_name: str,
) -> list:
    return [item for item in document.occurrences if item.name.local_name == local_name]


def _one_occurrence(
    document: BpmnNormativeDocumentV1,
    local_name: str,
    *,
    xml_id: str | None = None,
):
    matches = [
        item for item in _occurrences(document, local_name)
        if xml_id is None or item.xml_id == xml_id
    ]
    assert len(matches) == 1, (local_name, xml_id, [item.xml_id for item in matches])
    return matches[0]


def _attribute(occurrence, local_name: str, *, namespace: str = ""):
    matches = [
        item for item in occurrence.attributes
        if item.name.namespace == namespace and item.name.local_name == local_name
    ]
    assert len(matches) == 1, (occurrence.key, local_name, namespace)
    return matches[0]


def _child_local_names(document: BpmnNormativeDocumentV1, occurrence) -> tuple[str, ...]:
    by_key = {item.key: item for item in document.occurrences}
    return tuple(by_key[key].name.local_name for key in occurrence.child_keys)


def _assert_exact_occurrence_projection(
    xml: str,
    document: BpmnNormativeDocumentV1,
) -> None:
    """Prove that every source token has one ordered graph occurrence."""

    root = etree.fromstring(xml.encode())
    elements = list(root.iter())
    assert len(document.occurrences) == len(elements)
    assert document.source_sha256 == hashlib.sha256(xml.encode()).hexdigest()
    assert document.source_bytes == len(xml.encode())
    assert [item.key for item in document.occurrences] == [
        f"occ_{index:08d}" for index in range(1, len(elements) + 1)
    ]
    key_by_element = {
        id(element): document.occurrences[index].key
        for index, element in enumerate(elements)
    }

    for index, (element, occurrence) in enumerate(zip(elements, document.occurrences)):
        assert occurrence.name.clark_name == str(element.tag)
        assert occurrence.preferred_prefix == (element.prefix or "")
        assert occurrence.source_line == element.sourceline
        assert occurrence.depth == len(list(element.iterancestors()))

        parent = element.getparent()
        assert occurrence.parent_key == (
            key_by_element[id(parent)] if parent is not None else None
        )
        if parent is None:
            assert occurrence.sibling_index == 0
            assert occurrence.compositor is None
        else:
            assert occurrence.sibling_index == parent.index(element)
            assert (occurrence.compositor is None) != (occurrence.foreign_authority_key is None)
            if occurrence.compositor is not None:
                assert occurrence.compositor.owner_type.local_name
                assert len(occurrence.compositor.schema_bundle_sha256) == 64
                assert len(occurrence.compositor.registry_inventory_sha256) == 64
                assert occurrence.compositor.source_schema in {
                    "BPMN20.xsd", "Semantic.xsd", "BPMNDI.xsd", "DC.xsd", "DI.xsd",
                }
                assert occurrence.compositor.source_line > 0

        assert occurrence.child_keys == [key_by_element[id(child)] for child in element]
        assert [
            (item.name.clark_name, item.value.lexical, item.specified)
            for item in occurrence.attributes
        ] == [
            (str(name), value, True)
            for name, value in element.attrib.items()
        ]
        assert (
            occurrence.text.lexical if occurrence.text is not None else None
        ) == element.text
        assert occurrence.tail == element.tail

        parent_nsmap = parent.nsmap if parent is not None else {}
        assert [
            (item.prefix, item.namespace)
            for item in occurrence.namespace_declarations
        ] == [
            (prefix or "", namespace)
            for prefix, namespace in element.nsmap.items()
            if parent_nsmap.get(prefix) != namespace
        ]

        id_attributes = [
            item.value.lexical
            for item in occurrence.attributes
            if item.value.kind == "ID"
        ]
        assert occurrence.xml_id == (id_attributes[0] if id_attributes else None)
        assert occurrence.key == f"occ_{index + 1:08d}"


def test_reusable_event_definition_fixture_covers_every_concrete_pinned_xsd_variant() -> None:
    registry = normative_xsd_registry()
    concrete_members = {
        split_clark(qname)[1]
        for qname in registry.substitution_members(clark(MODEL, "eventDefinition"))
        if not registry.element_is_abstract(qname)
    }
    assert concrete_members == set(ROOT_EVENT_DEFINITION_NAMES)

    root = etree.fromstring(EVENT_DEFINITIONS.xml.encode())
    fixture_members = {
        etree.QName(child).localname
        for child in root
        if isinstance(child.tag, str)
        and etree.QName(child).localname in ROOT_EVENT_DEFINITION_NAMES
    }
    assert fixture_members == concrete_members


@pytest.mark.parametrize("case", STRUCTURED_FIXTURES, ids=lambda case: case.name)
def test_structured_semantic_fixture_is_official_xsd_valid(
    case: StructuredSemanticFixture,
) -> None:
    root = etree.fromstring(case.xml.encode())
    # These fixtures intentionally exercise only the newly requested semantic
    # layer. Multi-Process projection, multiple planes, and BPMNLabel remain
    # outside this acceptance slice.
    assert len(root.findall(clark(MODEL, "process"))) == 1
    assert len(root.findall(clark(BPMNDI, "BPMNDiagram"))) == 1
    assert len(root.findall(f".//{clark(BPMNDI, 'BPMNPlane')}")) == 1
    assert root.findall(f".//{clark(BPMNDI, 'BPMNLabel')}") == []

    xsd_errors = [
        item.model_dump(mode="json")
        for item in PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(case.xml.encode())
    ]
    assert xsd_errors == []
    # QName/IDREF target-kind checks are not expressible in XSD 1.0.  Prove
    # those separately, including the supplied offline catalog for imports.
    assert validate_bpmn_reference_integrity(
        case.xml,
        import_catalog=_catalog(case),
    ) == ()


@pytest.mark.parametrize("case", STRUCTURED_FIXTURES, ids=lambda case: case.name)
def test_structured_semantics_round_trip_through_the_ordered_normative_graph(
    case: StructuredSemanticFixture,
) -> None:
    catalog = _catalog(case)
    source_graph = parse_bpmn_normative_document(
        case.xml,
        import_catalog=catalog,
    )
    assert isinstance(source_graph, BpmnNormativeDocumentV1)
    assert source_graph.format == "costruct.bpmn.normative.v1"
    _assert_exact_occurrence_projection(case.xml, source_graph)

    by_key = {item.key: item for item in source_graph.occurrences}
    root = by_key[source_graph.definitions_key]
    assert root.name.clark_name == clark(MODEL, "definitions")
    assert source_graph.semantic_root_keys == [
        key for key in root.child_keys if by_key[key].name.namespace == MODEL
    ]
    assert source_graph.di_root_keys == [
        key for key in root.child_keys if by_key[key].name.namespace == BPMNDI
    ]
    assert len(source_graph.di_root_keys) == 1
    assert {
        item.name.local_name
        for item in source_graph.occurrences
        if item.domain == "foreign"
    } == case.expected_foreign_local_names

    source_tokens = _selected_semantic_tokens(case.xml, case.tracked_local_names)
    assert source_tokens
    source_references = _reference_receipts(case.xml)
    source_reference_values = {value for _path, _site, value in source_references}
    assert case.expected_reference_values <= source_reference_values
    assert case.expected_qname_bindings <= _prefixed_qname_bindings(case.xml)

    serialized = serialize_bpmn_normative_document(
        source_graph,
        import_catalog=catalog,
    )
    assert _selected_semantic_tokens(
        serialized,
        case.tracked_local_names,
    ) == source_tokens
    assert _reference_receipts(serialized) == source_references
    assert _prefixed_qname_bindings(serialized) == _prefixed_qname_bindings(case.xml)

    reparsed = parse_bpmn_normative_document(
        serialized,
        import_catalog=catalog,
    )
    _assert_exact_occurrence_projection(serialized, reparsed)
    assert normative_graph_equivalent(source_graph, reparsed) is True
    assert normative_graph_sha256(source_graph) == normative_graph_sha256(reparsed)
    assert serialize_bpmn_normative_document(
        reparsed,
        import_catalog=catalog,
    ) == serialized


def test_root_event_definitions_preserve_all_concrete_variants_and_xsd_substitutions() -> None:
    document = parse_bpmn_normative_document(EVENT_DEFINITIONS.xml)
    by_key = {item.key: item for item in document.occurrences}
    root = by_key[document.definitions_key]
    root_event_definitions = [
        by_key[key]
        for key in root.child_keys
        if by_key[key].name.local_name in ROOT_EVENT_DEFINITION_NAMES
    ]
    assert tuple(item.name.local_name for item in root_event_definitions) == ROOT_EVENT_DEFINITION_NAMES
    assert tuple(item.xml_id for item in root_event_definitions) == (
        "Reusable_Cancel", "Reusable_Compensate", "Reusable_Conditional",
        "Reusable_Error", "Reusable_Escalation", "Reusable_Link",
        "Reusable_Message", "Reusable_Signal", "Reusable_Terminate", "Reusable_Timer",
    )
    assert all(item.key in document.semantic_root_keys for item in root_event_definitions)
    for occurrence in root_event_definitions:
        assert occurrence.declared_type == occurrence.effective_type
        assert occurrence.declared_type is not None
        assert occurrence.declared_type.namespace == MODEL
        assert occurrence.compositor is not None
        assert occurrence.compositor.via_substitution is True
        assert occurrence.compositor.particle_element is not None
        assert occurrence.compositor.particle_element.clark_name == clark(MODEL, "rootElement")

    wait = _attribute(
        _one_occurrence(document, "compensateEventDefinition"),
        "waitForCompletion",
    )
    assert wait.value.lexical == "false"
    assert wait.value.kind == "boolean"
    assert wait.specified is True
    condition = _one_occurrence(document, "condition", xml_id="Reusable_Condition")
    cycle = _one_occurrence(document, "timeCycle", xml_id="Reusable_Cycle")
    assert condition.text is not None and condition.text.lexical == "risk > 7"
    assert cycle.text is not None and cycle.text.lexical == "R3/PT5M"
    assert by_key[condition.parent_key].xml_id == "Reusable_Conditional"
    assert by_key[cycle.parent_key].xml_id == "Reusable_Timer"


def test_data_store_object_category_and_reference_values_are_typed_and_owned() -> None:
    document = parse_bpmn_normative_document(DATA_AND_TAXONOMY.xml)
    by_key = {item.key: item for item in document.occurrences}

    store = _one_occurrence(document, "dataStore", xml_id="Store_Archive")
    assert _attribute(store, "capacity").value.kind == "integer"
    assert _attribute(store, "capacity").value.lexical == "250"
    assert _attribute(store, "isUnlimited").value.kind == "boolean"
    assert _attribute(store, "isUnlimited").value.lexical == "false"
    data_object = _one_occurrence(document, "dataObject", xml_id="Data_Back")
    assert _attribute(data_object, "isCollection").value.lexical == "true"

    data_ref = _attribute(
        _one_occurrence(document, "dataObjectReference", xml_id="Data_Visible"),
        "dataObjectRef",
    )
    assert data_ref.value.kind == "IDREF"
    assert data_ref.value.lexical == "Data_Back"
    assert data_ref.value.resolved_idrefs == ["Data_Back"]
    store_ref = _attribute(
        _one_occurrence(document, "dataStoreReference", xml_id="Store_Visible"),
        "dataStoreRef",
    )
    assert store_ref.value.kind == "QName"
    assert store_ref.value.lexical == "Store_Archive"
    assert [item.clark_name for item in store_ref.value.resolved_qnames] == ["Store_Archive"]

    category = _one_occurrence(document, "category", xml_id="Category_Risk")
    assert _child_local_names(document, category) == ("categoryValue", "categoryValue")
    values = _occurrences(document, "categoryValue")
    assert [item.xml_id for item in values] == ["CategoryValue_Controls", "CategoryValue_Review"]
    assert all(by_key[item.parent_key].key == category.key for item in values)

    task_ref = _one_occurrence(document, "categoryValueRef")
    assert task_ref.text is not None
    assert task_ref.text.kind == "QName"
    assert task_ref.text.lexical == "CategoryValue_Review"
    assert [item.clark_name for item in task_ref.text.resolved_qnames] == ["CategoryValue_Review"]
    assert by_key[task_ref.parent_key].xml_id == "Task"
    group_ref = _attribute(
        _one_occurrence(document, "group", xml_id="Group_Controls"),
        "categoryValueRef",
    )
    assert group_ref.value.lexical == "CategoryValue_Controls"
    assert [item.clark_name for item in group_ref.value.resolved_qnames] == ["CategoryValue_Controls"]


def test_item_property_io_sets_and_both_expression_types_preserve_typed_values() -> None:
    document = parse_bpmn_normative_document(ITEM_IO_AND_EXPRESSIONS.xml)

    item = _one_occurrence(document, "itemDefinition", xml_id="Item_Order")
    structure_ref = _attribute(item, "structureRef")
    assert structure_ref.value.kind == "QName"
    assert structure_ref.value.lexical == "xsd:string"
    assert [value.clark_name for value in structure_ref.value.resolved_qnames] == [
        clark(XSD, "string")
    ]
    assert _attribute(item, "isCollection").value.lexical == "false"
    assert _attribute(item, "itemKind").value.lexical == "Information"

    io_specification = _one_occurrence(document, "ioSpecification", xml_id="IO_Process")
    assert _child_local_names(document, io_specification) == (
        "dataInput", "dataOutput", "inputSet", "outputSet",
    )
    input_set = _one_occurrence(document, "inputSet", xml_id="InputSet_Main")
    output_set = _one_occurrence(document, "outputSet", xml_id="OutputSet_Main")
    assert _child_local_names(document, input_set) == (
        "dataInputRefs", "optionalInputRefs", "whileExecutingInputRefs", "outputSetRefs",
    )
    assert _child_local_names(document, output_set) == (
        "dataOutputRefs", "optionalOutputRefs", "whileExecutingOutputRefs", "inputSetRefs",
    )
    for local_name, expected in (
        ("dataInputRefs", "DataInput_Order"),
        ("optionalInputRefs", "DataInput_Order"),
        ("whileExecutingInputRefs", "DataInput_Order"),
        ("outputSetRefs", "OutputSet_Main"),
        ("dataOutputRefs", "DataOutput_Result"),
        ("optionalOutputRefs", "DataOutput_Result"),
        ("whileExecutingOutputRefs", "DataOutput_Result"),
        ("inputSetRefs", "InputSet_Main"),
    ):
        occurrence = _one_occurrence(document, local_name)
        assert occurrence.text is not None
        assert occurrence.text.kind == "IDREF"
        assert occurrence.text.lexical == expected
        assert occurrence.text.resolved_idrefs == [expected]

    property_occurrence = _one_occurrence(document, "property", xml_id="Property_Order")
    assert _attribute(property_occurrence, "itemSubjectRef").value.lexical == "Item_Order"

    other = _one_occurrence(document, "activationCondition", xml_id="Expression_Other")
    assert other.declared_type is not None and other.effective_type is not None
    assert other.declared_type.clark_name == clark(MODEL, "tExpression")
    assert other.effective_type.clark_name == clark(MODEL, "tExpression")
    assert other.text is not None and other.text.lexical == "amount > 10"

    formal = _one_occurrence(document, "conditionExpression", xml_id="Expression_Formal")
    assert formal.declared_type is not None and formal.effective_type is not None
    assert formal.declared_type.clark_name == clark(MODEL, "tExpression")
    assert formal.effective_type.clark_name == clark(MODEL, "tFormalExpression")
    assert formal.text is not None and formal.text.lexical == "approved = true"
    xsi_type = _attribute(formal, "type", namespace=XSI)
    assert xsi_type.value.kind == "QName"
    assert xsi_type.value.lexical == "bpmn:tFormalExpression"
    assert [value.clark_name for value in xsi_type.value.resolved_qnames] == [
        clark(MODEL, "tFormalExpression")
    ]
    assert _attribute(formal, "language").value.lexical == "urn:feel"
    assert _attribute(formal, "language").value.kind == "anyURI"
    evaluates = _attribute(formal, "evaluatesToTypeRef")
    assert evaluates.value.lexical == "Item_Order"
    assert [value.clark_name for value in evaluates.value.resolved_qnames] == ["Item_Order"]


def test_documentation_text_tails_and_empty_extension_element_presence_are_exact() -> None:
    document = parse_bpmn_normative_document(DOCUMENTATION_AND_EXTENSION_ELEMENTS.xml)
    by_key = {item.key: item for item in document.occurrences}
    documentation = _occurrences(document, "documentation")
    assert [item.xml_id for item in documentation] == [
        "Documentation_Process", "Documentation_Task",
    ]
    assert [item.text.lexical if item.text else None for item in documentation] == [
        "# Approval & escalation", "Retain exact documentation text.",
    ]
    assert [
        _attribute(item, "textFormat").value.lexical for item in documentation
    ] == ["text/markdown", "text/plain"]
    assert [by_key[item.parent_key].xml_id for item in documentation] == ["Process", "Task"]

    extension_elements = _occurrences(document, "extensionElements")
    assert len(extension_elements) == 2
    assert all(item.attributes == [] and item.child_keys == [] and item.text is None for item in extension_elements)
    assert [by_key[item.parent_key].xml_id for item in extension_elements] == ["Process", "Task"]
    assert any(item.tail is not None for item in document.occurrences)

    serialized = serialize_bpmn_normative_document(document)
    reparsed = parse_bpmn_normative_document(serialized)
    assert [item.tail for item in reparsed.occurrences] == [
        item.tail for item in document.occurrences
    ]


def test_nested_foreign_wildcard_preserves_mixed_content_and_default_namespace_undeclaration() -> None:
    document = parse_bpmn_normative_document(NESTED_FOREIGN_MIXED_CONTENT.xml)
    payload = _one_occurrence(document, "payload")
    nested = _one_occurrence(document, "nested")
    plain = _one_occurrence(document, "plain")

    assert payload.name.namespace == FOREIGN_EXTENSION_NAMESPACE
    assert payload.preferred_prefix == "ext"
    assert payload.compositor is not None
    assert payload.compositor.wildcard is True
    assert payload.compositor.wildcard_namespace == "##other"
    assert payload.foreign_authority_key is None
    assert payload.text is not None and payload.text.lexical == "lead:"
    assert _attribute(payload, "mode").value.lexical == "strict"

    assert nested.name.namespace == FOREIGN_DEFAULT_NAMESPACE
    assert nested.preferred_prefix == ""
    assert nested.compositor is None
    assert nested.foreign_authority_key == payload.key
    assert nested.text is not None and nested.text.lexical == "nested:"
    assert _attribute(nested, "rank").value.lexical == "1"
    assert nested.tail == ":payload-tail"

    assert plain.name.namespace == ""
    assert plain.preferred_prefix == ""
    assert plain.compositor is None
    assert plain.foreign_authority_key == payload.key
    assert plain.text is not None and plain.text.lexical == "plain text"
    assert plain.tail == ":nested-tail"
    assert [(item.prefix, item.namespace) for item in payload.namespace_declarations] == [
        ("", FOREIGN_DEFAULT_NAMESPACE),
    ]
    assert [(item.prefix, item.namespace) for item in plain.namespace_declarations] == [
        ("", ""),
    ]

    serialized = serialize_bpmn_normative_document(document)
    assert 'xmlns=""' in serialized
    reparsed = parse_bpmn_normative_document(serialized)
    assert normative_graph_equivalent(document, reparsed) is True
    assert _selected_semantic_tokens(
        serialized,
        NESTED_FOREIGN_MIXED_CONTENT.tracked_local_names,
    ) == _selected_semantic_tokens(
        NESTED_FOREIGN_MIXED_CONTENT.xml,
        NESTED_FOREIGN_MIXED_CONTENT.tracked_local_names,
    )


def test_import_declaration_has_a_bound_offline_receipt_and_expanded_external_qname() -> None:
    catalog = _catalog(IMPORT_DECLARATION)
    document = parse_bpmn_normative_document(
        IMPORT_DECLARATION.xml,
        import_catalog=catalog,
    )
    declaration = _one_occurrence(document, "import")
    assert [item.name.local_name for item in declaration.attributes] == [
        "namespace", "location", "importType",
    ]
    assert [item.value.kind for item in declaration.attributes] == [
        "anyURI", "string", "anyURI",
    ]
    assert [item.value.lexical for item in declaration.attributes] == [
        EXTERNAL_TYPES_NAMESPACE, EXTERNAL_TYPES_LOCATION, XSD,
    ]

    item = _one_occurrence(document, "itemDefinition", xml_id="Item_External")
    structure_ref = _attribute(item, "structureRef")
    assert structure_ref.value.lexical == "types:ExternalOrder"
    assert [value.clark_name for value in structure_ref.value.resolved_qnames] == [
        clark(EXTERNAL_TYPES_NAMESPACE, "ExternalOrder")
    ]

    assert len(document.import_receipts) == 1
    receipt = document.import_receipts[0]
    assert receipt.namespace == EXTERNAL_TYPES_NAMESPACE
    assert receipt.location == EXTERNAL_TYPES_LOCATION
    assert receipt.import_type == XSD
    assert receipt.source_content_sha256 == hashlib.sha256(EXTERNAL_TYPES_XSD.encode()).hexdigest()
    assert receipt.content_sha256 == hashlib.sha256(receipt.validated_xml.encode()).hexdigest()
    assert receipt.content_bytes == len(receipt.validated_xml.encode())
    assert receipt.target_namespace == EXTERNAL_TYPES_NAMESPACE
    assert receipt.root_name is not None
    assert receipt.root_name.clark_name == clark(XSD, "schema")


@pytest.mark.parametrize("case", STRUCTURED_FIXTURES, ids=lambda case: case.name)
def test_structured_semantics_are_supported_by_the_governed_preview_boundary(
    case: StructuredSemanticFixture,
) -> None:
    catalog = _catalog(case)
    source_graph = parse_bpmn_normative_document(case.xml, import_catalog=catalog)
    preview = preview_bpmn_xml_import(case.xml, import_catalog=catalog)

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True, preview["validation_report"]
    assert preview["blocker_codes"] == []
    assert preview["canonical_xml"] is not None
    assert "normative_document" not in preview["semantic_document"]
    assert preview["normative_authority"] == {
        "format": "costruct.bpmn.normative.v1",
        "occurrence_count": len(source_graph.occurrences),
        "semantic_sha256": preview["semantic_sha256"],
        "diagram_sha256": preview["diagram_sha256"],
    }
    exported_graph = parse_bpmn_normative_document(
        preview["canonical_xml"],
        import_catalog=catalog,
    )
    assert normative_graph_equivalent(source_graph, exported_graph)


def test_preview_preserves_diagram_metadata_and_offline_import_catalog() -> None:
    xml = IMPORT_DECLARATION.xml.replace(
        '<bpmndi:BPMNDiagram id="Diagram_import_declaration">',
        '<bpmndi:BPMNDiagram id="Diagram_import_declaration" '
        'name="Graph-only imported view">',
    )

    preview = preview_bpmn_xml_import(
        xml,
        import_catalog=_catalog(IMPORT_DECLARATION),
        error_policy="strict",
    )

    assert preview["valid"] is True, preview["validation_report"]
    assert preview["supported_for_commit"] is True
    assert preview["blocker_codes"] == []
    assert preview["selected_view"] is not None
    source = parse_bpmn_normative_document(xml, import_catalog=_catalog(IMPORT_DECLARATION))
    exported = parse_bpmn_normative_document(preview["canonical_xml"], import_catalog=_catalog(IMPORT_DECLARATION))
    assert normative_graph_equivalent(source, exported)
    assert len(preview["available_views"]) == 1
    assert preview["available_views"][0]["diagram_name"] == (
        "Graph-only imported view"
    )


@pytest_asyncio.fixture
async def structured_import_project():
    async with SessionLocal() as session:
        user = User(
            email="structured-normative-import@example.com",
            display_name="Structured Importer",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        organization = Organization(name="Structured normative workspace")
        session.add(organization)
        await session.flush()
        project = Project(
            name="Structured normative project",
            owner_id=user.id,
            organization_id=organization.id,
        )
        session.add(project)
        await session.flush()
        board = Board(
            project_id=project.id,
            name="Structured import target",
            camera={},
            layers=[],
        )
        session.add(board)
        await session.commit()
        return user.id, project.id, board.id


@pytest.mark.parametrize("case", STRUCTURED_FIXTURES, ids=lambda case: case.name)
async def test_structured_semantics_persist_in_current_and_versioned_exports(
    case: StructuredSemanticFixture,
    structured_import_project,
) -> None:
    user_id, project_id, board_id = structured_import_project
    catalog = _catalog(case)
    source_graph = parse_bpmn_normative_document(case.xml, import_catalog=catalog)
    preview = preview_bpmn_xml_import(case.xml, import_catalog=catalog)
    assert preview["supported_for_commit"] is True, preview["validation_report"]

    async with SessionLocal() as session:
        result = await commit_bpmn_xml_import(
            session,
            project_id=project_id,
            user_id=user_id,
            command={
                "xml": case.xml,
                "imports": catalog,
                "destination": {
                    "kind": "existing_board",
                    "board_id": str(board_id),
                    "expected_board_revision": 0,
                },
                "target": {"kind": "new_process"},
            },
        )
        await session.commit()
        definition_id = UUID(result["definition_id"])
        version_id = UUID(result["current_version_id"])

    async with SessionLocal() as session:
        definition = await session.scalar(
            select(BpmnDefinition).where(BpmnDefinition.id == definition_id)
        )
        assert definition is not None
        persisted = definition.semantic_document.get("normative_document")
        assert isinstance(persisted, dict)
        assert len(persisted["occurrences"]) == len(source_graph.occurrences)
        assert definition.validated_version_id == version_id

        current = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
        )
        versioned = await export_bpmn_definition_xml(
            session,
            project_id=project_id,
            definition_id=definition_id,
            version_id=version_id,
        )
        assert current["xml"] == versioned["xml"] == preview["canonical_xml"]
        assert current["semantic_sha256"] == versioned["semantic_sha256"]
        assert current["diagram_sha256"] == versioned["diagram_sha256"]
        reimported = parse_bpmn_normative_document(
            current["xml"],
            import_catalog=catalog,
        )
        assert normative_graph_equivalent(source_graph, reimported)


def test_di_translation_uses_only_declared_geometry_particles_not_wildcard_lookalikes() -> None:
    xml = f'''<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:bpmndi="{BPMNDI}"
 xmlns:di="{DI}" xmlns:dc="{DC}" targetNamespace="urn:structured:di-extension">
 <bpmn:process id="P"><bpmn:task id="Task"/></bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="P">
  <bpmndi:BPMNShape id="Shape" bpmnElement="Task">
   <di:extension><dc:Bounds x="901" y="902" width="3" height="4"/></di:extension>
   <dc:Bounds x="10" y="20" width="100" height="80"/>
  </bpmndi:BPMNShape>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''
    source = parse_bpmn_normative_document(xml)
    semantic_sha = normative_semantic_graph_sha256(source)
    di_sha = normative_di_graph_sha256(source)
    translated = translate_bpmn_normative_di(source, dx=5, dy=7)
    serialized = serialize_bpmn_normative_document(translated)
    root = etree.fromstring(serialized.encode())

    assert root.xpath("//dc:Bounds/@x", namespaces={"dc": DC}) == ["901", "15"]
    assert root.xpath("//dc:Bounds/@y", namespaces={"dc": DC}) == ["902", "27"]
    assert normative_semantic_graph_sha256(translated) == semantic_sha
    assert normative_di_graph_sha256(translated) != di_sha


def test_external_xsd_symbol_spaces_with_the_same_qname_remain_component_qualified() -> None:
    namespace = "urn:structured:symbol-space"
    location = "types.xsd"
    xml = f'''<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:t="{namespace}"
 targetNamespace="urn:structured:root">
 <bpmn:import namespace="{namespace}" location="{location}" importType="{XSD}"/>
 <bpmn:itemDefinition id="Item" structureRef="t:T"/>
 <bpmn:process id="P"/>
</bpmn:definitions>'''
    schema = f'''<xsd:schema xmlns:xsd="{XSD}" targetNamespace="{namespace}">
 <xsd:complexType name="T"><xsd:sequence/></xsd:complexType>
 <xsd:element name="T" type="xsd:string"/>
</xsd:schema>'''
    catalog = [{"namespace": namespace, "location": location, "xml": schema}]
    document = parse_bpmn_normative_document(xml, import_catalog=catalog)
    item = _one_occurrence(document, "itemDefinition", xml_id="Item")
    value = _attribute(item, "structureRef").value

    assert [target.component_kind for target in value.external_targets] == [
        "complexType", "element",
    ]
    reparsed = parse_bpmn_normative_document(
        serialize_bpmn_normative_document(document),
        import_catalog=catalog,
    )
    assert normative_graph_equivalent(document, reparsed)


@pytest.mark.parametrize(
    ("field", "value", "model_valid"),
    (
        ("component_kind", "forged_component_kind", True),
        ("target_xml_id", "ForgedTarget", True),
        ("kind", "imported_bpmn", True),
        ("import_location", "forged.xsd", False),
        ("content_sha256", "0" * 64, False),
    ),
)
def test_external_target_authority_metadata_is_hash_visible_and_revalidated(
    field: str,
    value: str,
    model_valid: bool,
) -> None:
    namespace = "urn:structured:target-tamper"
    location = "types.xsd"
    xml = f'''<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:t="{namespace}"
 targetNamespace="urn:structured:root">
 <bpmn:import namespace="{namespace}" location="{location}" importType="{XSD}"/>
 <bpmn:itemDefinition id="Item" structureRef="t:T"/>
 <bpmn:process id="P"/>
</bpmn:definitions>'''
    schema = f'''<xsd:schema xmlns:xsd="{XSD}" targetNamespace="{namespace}">
 <xsd:complexType name="T"><xsd:sequence/></xsd:complexType>
</xsd:schema>'''
    catalog = [{"namespace": namespace, "location": location, "xml": schema}]
    document = parse_bpmn_normative_document(xml, import_catalog=catalog)
    payload = document.model_dump(mode="json")
    target_payload = next(
        target
        for occurrence in payload["occurrences"]
        for attribute in occurrence["attributes"]
        if attribute["name"]["local_name"] == "structureRef"
        for target in attribute["value"]["external_targets"]
    )
    target_payload[field] = value
    if not model_valid:
        with pytest.raises(ValidationError):
            BpmnNormativeDocumentV1.model_validate(payload)
        return
    tampered = BpmnNormativeDocumentV1.model_validate(payload)

    assert normative_graph_sha256(tampered) != normative_graph_sha256(document)
    with pytest.raises(
        BpmnNormativeDocumentError,
        match="external target metadata|persisted receipt",
    ):
        serialize_bpmn_normative_document(tampered)


def test_transitive_offline_import_graph_is_persisted_and_reproducible() -> None:
    type_namespace = "urn:structured:types"
    value_namespace = "urn:structured:values"
    root_xml = f'''<bpmn:definitions xmlns:bpmn="{MODEL}" xmlns:t="{type_namespace}"
 targetNamespace="urn:structured:root">
 <bpmn:import namespace="{type_namespace}" location="schemas/types.xsd" importType="{XSD}"/>
 <bpmn:itemDefinition id="Item" structureRef="t:T"/>
 <bpmn:process id="P"/>
</bpmn:definitions>'''
    types_xsd = f'''<xsd:schema xmlns:xsd="{XSD}" xmlns:v="{value_namespace}"
 targetNamespace="{type_namespace}">
 <xsd:import namespace="{value_namespace}" schemaLocation="values.xsd"/>
 <xsd:complexType name="T"><xsd:sequence>
  <xsd:element name="value" type="v:V"/>
 </xsd:sequence></xsd:complexType>
</xsd:schema>'''
    values_xsd = f'''<xsd:schema xmlns:xsd="{XSD}" targetNamespace="{value_namespace}">
 <xsd:simpleType name="V"><xsd:restriction base="xsd:string"/></xsd:simpleType>
</xsd:schema>'''
    catalog = [
        {"namespace": type_namespace, "location": "schemas/types.xsd", "xml": types_xsd},
        {"namespace": value_namespace, "location": "schemas/values.xsd", "xml": values_xsd},
    ]
    document = parse_bpmn_normative_document(root_xml, import_catalog=catalog)
    assert [(item.namespace, item.location) for item in document.import_receipts] == [
        (type_namespace, "schemas/types.xsd"),
        (value_namespace, "schemas/values.xsd"),
    ]
    assert [
        (item.owner_location, item.location, item.declaration_location, item.depth)
        for item in document.import_dependencies
    ] == [
        (None, "schemas/types.xsd", "schemas/types.xsd", 1),
        ("schemas/types.xsd", "schemas/values.xsd", "values.xsd", 2),
    ]
    reparsed = parse_bpmn_normative_document(
        serialize_bpmn_normative_document(document),
        import_catalog=catalog,
    )
    assert normative_graph_equivalent(document, reparsed)
