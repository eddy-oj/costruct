from __future__ import annotations

from hashlib import sha256

import pytest

from app.bpmn.normative_codec import (
    normative_graph_equivalent,
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
)
from app.bpmn.normative_document import (
    BpmnExpandedNameV1,
    BpmnNormativeDocumentV1,
    BpmnNormativeOccurrenceV1,
)
from app.bpmn.normative_operations import (
    MAX_NORMATIVE_BATCH_ENCODED_BYTES,
    MAX_NORMATIVE_BATCH_OPERATIONS,
    MAX_NORMATIVE_BATCH_REFERENCE_TARGETS,
    MAX_NORMATIVE_BATCH_TEXT_SEGMENTS,
    MAX_NORMATIVE_BATCH_VALUE_BYTES,
    BpmnInsertOccurrenceV1,
    BpmnNormativeOperationBatchV1,
    BpmnOrderedTextSegmentV1,
    BpmnRemoveAttributeV1,
    BpmnRemoveOccurrenceV1,
    BpmnSchemaPlacementV1,
    BpmnSetAttributeV1,
    BpmnSetExternalQNameReferenceV1,
    BpmnSetLocalReferenceV1,
    BpmnSetOrderedContentV1,
    BpmnUpsertOccurrenceV1,
    BpmnValueSlotV1,
    apply_bpmn_normative_operations,
    normative_authoring_graph_sha256,
    resolve_normative_child_placement,
    resolve_normative_external_qname_targets,
)
from app.bpmn.xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
)


TARGET_NAMESPACE = "urn:costruct:test:graph-operations"
XSD_NS = "http://www.w3.org/2001/XMLSchema"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


BASE_XML = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:bpmndi="{BPMN_DI_NS}" xmlns:di="{OMG_DI_NS}" xmlns:dc="{OMG_DC_NS}"
 xmlns:xsd="{XSD_NS}" xmlns:tns="{TARGET_NAMESPACE}"
 id="Definitions" targetNamespace="{TARGET_NAMESPACE}">
 <bpmn:process id="Process">
  <bpmn:dataObjectReference id="Source"/>
  <bpmn:task id="Activity"/>
  <bpmn:dataObjectReference id="Sink"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram">
  <bpmndi:BPMNPlane id="Plane" bpmnElement="tns:Process"/>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


TARGET_XML = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" xmlns:bpmndi="{BPMN_DI_NS}"
 xmlns:di="{OMG_DI_NS}" xmlns:dc="{OMG_DC_NS}" xmlns:xsd="{XSD_NS}"
 xmlns:tns="{TARGET_NAMESPACE}" id="Definitions" targetNamespace="{TARGET_NAMESPACE}">
 <bpmn:itemDefinition id="Item" structureRef="xsd:string"/>
 <bpmn:process id="Process">
  <bpmn:dataObjectReference id="Source"/>
  <bpmn:task id="Activity">
   <bpmn:documentation>typed graph content</bpmn:documentation>
   <bpmn:ioSpecification id="IO">
    <bpmn:dataInput id="Input1" itemSubjectRef="tns:Item"/>
    <bpmn:dataInput id="Input2" itemSubjectRef="tns:Item"/>
    <bpmn:dataOutput id="Output1" itemSubjectRef="tns:Item"/>
    <bpmn:dataOutput id="Output2" itemSubjectRef="tns:Item"/>
    <bpmn:inputSet id="InputSet1">
     <bpmn:dataInputRefs>Input1</bpmn:dataInputRefs>
     <bpmn:optionalInputRefs>Input1</bpmn:optionalInputRefs>
     <bpmn:whileExecutingInputRefs>Input1</bpmn:whileExecutingInputRefs>
     <bpmn:outputSetRefs>OutputSet1</bpmn:outputSetRefs>
    </bpmn:inputSet>
    <bpmn:inputSet id="InputSet2">
     <bpmn:dataInputRefs>Input2</bpmn:dataInputRefs>
     <bpmn:outputSetRefs>OutputSet2</bpmn:outputSetRefs>
    </bpmn:inputSet>
    <bpmn:outputSet id="OutputSet1">
     <bpmn:dataOutputRefs>Output1</bpmn:dataOutputRefs>
     <bpmn:optionalOutputRefs>Output1</bpmn:optionalOutputRefs>
     <bpmn:whileExecutingOutputRefs>Output1</bpmn:whileExecutingOutputRefs>
     <bpmn:inputSetRefs>InputSet1</bpmn:inputSetRefs>
    </bpmn:outputSet>
    <bpmn:outputSet id="OutputSet2">
     <bpmn:dataOutputRefs>Output2</bpmn:dataOutputRefs>
     <bpmn:inputSetRefs>InputSet2</bpmn:inputSetRefs>
    </bpmn:outputSet>
   </bpmn:ioSpecification>
   <bpmn:property id="Property" itemSubjectRef="tns:Item"/>
   <bpmn:dataInputAssociation id="InputAssociation">
    <bpmn:sourceRef>Source</bpmn:sourceRef>
    <bpmn:sourceRef>Property</bpmn:sourceRef>
    <bpmn:targetRef>Input1</bpmn:targetRef>
    <bpmn:transformation id="Transformation">combine(source)</bpmn:transformation>
    <bpmn:assignment id="Assignment">
     <bpmn:from>source</bpmn:from><bpmn:to>target</bpmn:to>
    </bpmn:assignment>
   </bpmn:dataInputAssociation>
   <bpmn:dataOutputAssociation id="OutputAssociation">
    <bpmn:sourceRef>Output1</bpmn:sourceRef>
    <bpmn:targetRef>Sink</bpmn:targetRef>
    <bpmn:transformation id="OutputTransformation">emit(result)</bpmn:transformation>
   </bpmn:dataOutputAssociation>
  </bpmn:task>
  <bpmn:dataObjectReference id="Sink"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="Diagram">
  <bpmndi:BPMNPlane id="Plane" bpmnElement="tns:Process">
   <bpmndi:BPMNShape id="ShapeSource" bpmnElement="tns:Source">
    <dc:Bounds x="80" y="100" width="50" height="50"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="ShapeInput" bpmnElement="tns:Input1">
    <dc:Bounds x="220" y="100" width="50" height="50"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="ShapeOutput" bpmnElement="tns:Output1">
    <dc:Bounds x="420" y="100" width="50" height="50"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNShape id="ShapeSink" bpmnElement="tns:Sink">
    <dc:Bounds x="560" y="100" width="50" height="50"/>
   </bpmndi:BPMNShape>
   <bpmndi:BPMNEdge id="EdgeInput" bpmnElement="tns:InputAssociation"
    sourceElement="tns:ShapeSource" targetElement="tns:ShapeInput">
    <di:waypoint x="130" y="125"/><di:waypoint x="220" y="125"/>
   </bpmndi:BPMNEdge>
   <bpmndi:BPMNEdge id="EdgeOutput" bpmnElement="tns:OutputAssociation"
    sourceElement="tns:ShapeOutput" targetElement="tns:ShapeSink">
    <di:waypoint x="470" y="125"/><di:waypoint x="560" y="125"/>
   </bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane>
 </bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _expanded(namespace: str, local_name: str) -> BpmnExpandedNameV1:
    return BpmnExpandedNameV1(namespace=namespace, local_name=local_name)


def _by_xml_id(document: BpmnNormativeDocumentV1) -> dict[str, BpmnNormativeOccurrenceV1]:
    return {item.xml_id: item for item in document.occurrences if item.xml_id is not None}


def _placement(occurrence: BpmnNormativeOccurrenceV1) -> BpmnSchemaPlacementV1:
    assert occurrence.compositor is not None
    return BpmnSchemaPlacementV1(
        element_name=occurrence.name,
        declared_type=occurrence.declared_type,
        binding=occurrence.compositor,
    )


def _operations_to_reproduce(
    source: BpmnNormativeDocumentV1,
    target: BpmnNormativeDocumentV1,
) -> tuple[list[object], dict[str, str]]:
    """Build typed graph operations from a separately validated target oracle."""

    source_ids = _by_xml_id(source)
    target_by_key = {item.key: item for item in target.occurrences}
    key_map: dict[str, str] = {target.definitions_key: source.definitions_key}
    next_key = 1_000
    new_target_keys: list[str] = []
    operations: list[object] = []

    for occurrence in target.occurrences[1:]:
        existing = source_ids.get(occurrence.xml_id or "")
        if existing is not None and existing.name == occurrence.name:
            key_map[occurrence.key] = existing.key
            continue
        mapped_key = f"occ_{next_key:08d}"
        next_key += 1
        key_map[occurrence.key] = mapped_key
        new_target_keys.append(occurrence.key)
        assert occurrence.parent_key is not None
        operations.append(BpmnInsertOccurrenceV1(
            occurrence_key=mapped_key,
            parent_key=key_map[occurrence.parent_key],
            sibling_index=occurrence.sibling_index,
            placement=_placement(occurrence),
            preferred_prefix=occurrence.preferred_prefix,
        ))

    deferred_references: list[tuple[str, object, object]] = []
    for target_key in new_target_keys:
        occurrence = target_by_key[target_key]
        mapped_key = key_map[target_key]
        for attribute in occurrence.attributes:
            if attribute.value.kind in {"QName", "IDREF", "IDREFS"}:
                slot = BpmnValueSlotV1(
                    kind="attribute",
                    attribute_name=attribute.name,
                    attribute_preferred_prefix=attribute.preferred_prefix,
                )
                deferred_references.append((mapped_key, slot, attribute.value))
            else:
                operations.append(BpmnSetAttributeV1(
                    occurrence_key=mapped_key,
                    name=attribute.name,
                    lexical=attribute.value.lexical,
                    preferred_prefix=attribute.preferred_prefix,
                ))

    for target_key in new_target_keys:
        occurrence = target_by_key[target_key]
        leading = (
            occurrence.text.lexical
            if occurrence.text is not None
            and occurrence.text.kind not in {"QName", "IDREF", "IDREFS"}
            else None
        )
        segments = [BpmnOrderedTextSegmentV1(text=leading)]
        segments.extend(
            BpmnOrderedTextSegmentV1(
                after_child_key=key_map[child_key],
                text=target_by_key[child_key].tail,
            )
            for child_key in occurrence.child_keys
        )
        if leading is not None or any(item.text is not None for item in segments[1:]):
            operations.append(BpmnSetOrderedContentV1(
                occurrence_key=key_map[target_key],
                segments=segments,
            ))
        if occurrence.text is not None and occurrence.text.kind in {"QName", "IDREF", "IDREFS"}:
            deferred_references.append((
                key_map[target_key],
                BpmnValueSlotV1(kind="text"),
                occurrence.text,
            ))

    for occurrence_key, slot, value in deferred_references:
        if value.resolved_occurrence_keys:
            operations.append(BpmnSetLocalReferenceV1(
                occurrence_key=occurrence_key,
                slot=slot,
                target_occurrence_keys=[key_map[key] for key in value.resolved_occurrence_keys],
            ))
        else:
            assert value.external_targets
            operations.append(BpmnSetExternalQNameReferenceV1(
                occurrence_key=occurrence_key,
                slot=slot,
                targets=value.external_targets,
            ))
    assert len(operations) <= MAX_NORMATIVE_BATCH_OPERATIONS
    return operations, key_map


def _apply_target(
    target_xml: str = TARGET_XML,
) -> tuple[BpmnNormativeDocumentV1, BpmnNormativeDocumentV1, object, dict[str, str]]:
    source = parse_bpmn_normative_document(BASE_XML)
    target = parse_bpmn_normative_document(target_xml)
    operations, key_map = _operations_to_reproduce(source, target)
    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=operations,
    ))
    return source, target, result, key_map


def _codes(result: object) -> tuple[str, ...]:
    return tuple(item.code for item in result.diagnostics)


def test_atomic_batch_authors_exact_activity_io_associations_and_di() -> None:
    source, target, result, key_map = _apply_target()

    assert result.graph_batch_valid is True, [item.to_dict() for item in result.diagnostics]
    assert result.public_projection_committed is False
    assert result.base_graph_sha256 == normative_authoring_graph_sha256(source)
    assert result.result_graph_sha256 == normative_authoring_graph_sha256(result.document)
    assert result.result_graph_sha256 != result.base_graph_sha256
    assert normative_graph_equivalent(result.document, target)
    assert source == parse_bpmn_normative_document(BASE_XML)

    source_ids = _by_xml_id(source)
    result_ids = _by_xml_id(result.document)
    for xml_id in ("Definitions", "Process", "Source", "Activity", "Sink", "Diagram", "Plane"):
        assert result_ids[xml_id].key == source_ids[xml_id].key
    assert result_ids["Input1"].parent_key == result_ids["IO"].key
    assert result_ids["Output1"].parent_key == result_ids["IO"].key

    input_edge = result_ids["EdgeInput"]
    edge_attributes = {item.name.local_name: item for item in input_edge.attributes}
    assert edge_attributes["bpmnElement"].value.resolved_occurrence_keys == [
        result_ids["InputAssociation"].key,
    ]
    assert edge_attributes["sourceElement"].value.resolved_occurrence_keys == [
        result_ids["ShapeSource"].key,
    ]
    assert edge_attributes["targetElement"].value.resolved_occurrence_keys == [
        result_ids["ShapeInput"].key,
    ]
    assert edge_attributes["targetElement"].value.resolved_occurrence_keys != [
        result_ids["Activity"].key,
    ]

    serialized = serialize_bpmn_normative_document(result.document)
    assert serialized.count("<bpmn:sourceRef") == 3
    assert "combine(source)" in serialized
    assert "<bpmn:assignment" in serialized
    assert "<bpmndi:BPMNShape" in serialized and "<bpmndi:BPMNEdge" in serialized
    assert result.document.source_sha256 == sha256(serialized.encode()).hexdigest()
    assert key_map


def test_remove_attribute_preserves_omission_and_remove_occurrence_is_cascading() -> None:
    _source, _target, built, _key_map = _apply_target()
    document = built.document
    input_occurrence = _by_xml_id(document)["Input1"]
    is_collection = _expanded("", "isCollection")
    set_result = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=[BpmnSetAttributeV1(
            occurrence_key=input_occurrence.key,
            name=is_collection,
            lexical="false",
        )],
    ))
    assert set_result.valid is True
    remove_result = apply_bpmn_normative_operations(
        set_result.document,
        BpmnNormativeOperationBatchV1(
            expected_graph_sha256=normative_authoring_graph_sha256(set_result.document),
            operations=[BpmnRemoveAttributeV1(
                occurrence_key=input_occurrence.key,
                name=is_collection,
            )],
        ),
    )
    assert remove_result.valid is True
    remaining = _by_xml_id(remove_result.document)["Input1"]
    assert all(item.name.local_name != "isCollection" for item in remaining.attributes)
    assert "isCollection=" not in serialize_bpmn_normative_document(remove_result.document).split(
        'id="Input1"', 1,
    )[1].split("/>", 1)[0]

    documentation = next(
        item for item in remove_result.document.occurrences
        if item.name.local_name == "documentation"
        and item.parent_key == _by_xml_id(remove_result.document)["Activity"].key
    )
    stable_activity_key = _by_xml_id(remove_result.document)["Activity"].key
    removal = apply_bpmn_normative_operations(
        remove_result.document,
        BpmnNormativeOperationBatchV1(
            expected_graph_sha256=normative_authoring_graph_sha256(remove_result.document),
            operations=[BpmnRemoveOccurrenceV1(
                occurrence_key=documentation.key,
                parent_key=documentation.parent_key,
                placement=_placement(documentation),
            )],
        ),
    )
    assert removal.valid is True
    assert documentation.key not in {item.key for item in removal.document.occurrences}
    assert _by_xml_id(removal.document)["Activity"].key == stable_activity_key


def test_stale_empty_no_effect_and_failed_middle_operation_are_atomic() -> None:
    source = parse_bpmn_normative_document(BASE_XML)
    graph_sha = normative_authoring_graph_sha256(source)
    task = _by_xml_id(source)["Activity"]
    task_placement = _placement(task)

    stale = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256="0" * 64,
        operations=[BpmnSetAttributeV1(
            occurrence_key=task.key,
            name=_expanded("", "name"),
            lexical="Changed",
        )],
    ))
    assert _codes(stale) == ("normative_graph_precondition_failed",)
    assert stale.document is source

    empty = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[],
    ))
    assert _codes(empty) == ("normative_operation_batch_empty",)

    no_effect = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[BpmnUpsertOccurrenceV1(
            occurrence_key=task.key,
            parent_key=task.parent_key,
            sibling_index=task.sibling_index,
            placement=task_placement,
            preferred_prefix=task.preferred_prefix,
        )],
    ))
    assert _codes(no_effect) == ("normative_operation_batch_no_effect",)

    failed = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[
            BpmnSetAttributeV1(
                occurrence_key=task.key,
                name=_expanded("", "name"),
                lexical="Tentative",
            ),
            BpmnSetAttributeV1(
                occurrence_key=task.key,
                name=_expanded("", "notDeclared"),
                lexical="rejected",
            ),
        ],
    ))
    assert failed.applied is False
    assert failed.document is source
    assert failed.result_graph_sha256 == graph_sha
    assert failed.diagnostics[0].operation_index == 1
    assert _codes(failed) == ("attribute_schema_placement_not_found",)
    assert normative_authoring_graph_sha256(source) == graph_sha


def test_key_only_remove_reinsert_is_a_normalized_no_effect() -> None:
    _source, _target, built, _key_map = _apply_target()
    document = built.document
    activity = _by_xml_id(document)["Activity"]
    documentation = next(
        item for item in document.occurrences
        if item.parent_key == activity.key and item.name.local_name == "documentation"
    )
    result = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=[
            BpmnRemoveOccurrenceV1(
                occurrence_key=documentation.key,
                parent_key=activity.key,
                placement=_placement(documentation),
            ),
            BpmnInsertOccurrenceV1(
                occurrence_key="occ_00009999",
                parent_key=activity.key,
                sibling_index=documentation.sibling_index,
                placement=_placement(documentation),
                preferred_prefix=documentation.preferred_prefix,
            ),
            BpmnSetOrderedContentV1(
                occurrence_key="occ_00009999",
                segments=[BpmnOrderedTextSegmentV1(
                    text=documentation.text.lexical if documentation.text else None,
                )],
            ),
        ],
    ))
    assert _codes(result) == ("normative_operation_batch_no_effect",)
    assert result.document is document


@pytest.mark.parametrize(
    ("target_xml", "expected_code"),
    [
        (
            TARGET_XML.replace(
                "<bpmn:dataInputRefs>Input2</bpmn:dataInputRefs>", "",
                1,
            ),
            "io_data_input_not_in_input_set",
        ),
        (
            TARGET_XML.replace(
                "<bpmn:optionalInputRefs>Input1</bpmn:optionalInputRefs>",
                "<bpmn:optionalInputRefs>Input2</bpmn:optionalInputRefs>",
                1,
            ),
            "io_optional_input_not_primary",
        ),
        (
            TARGET_XML.replace(
                "<bpmn:inputSetRefs>InputSet2</bpmn:inputSetRefs>", "",
                1,
            ),
            "io_set_cross_reference_not_reciprocal",
        ),
        (
            TARGET_XML.replace(
                '<bpmn:transformation id="Transformation">combine(source)</bpmn:transformation>',
                "",
                1,
            ),
            "data_association_multiple_sources_require_transformation",
        ),
        (
            TARGET_XML.replace(
                '<bpmn:transformation id="OutputTransformation">emit(result)</bpmn:transformation>',
                "",
                1,
            ),
            "data_association_item_definition_mismatch",
        ),
        (
            TARGET_XML.replace(
                'id="Input1" itemSubjectRef="tns:Item"',
                'id="Input1" itemSubjectRef="tns:Item" isCollection="true"',
                1,
            ),
            "io_item_definition_collection_mismatch",
        ),
    ],
)
def test_bpmn_io_semantic_rules_fail_with_stable_diagnostics(
    target_xml: str,
    expected_code: str,
) -> None:
    source, _target, first, _key_map = _apply_target(target_xml)
    _source, _target, second, _key_map = _apply_target(target_xml)
    assert first.applied is False
    assert expected_code in _codes(first)
    assert [item.to_dict() for item in first.diagnostics] == [
        item.to_dict() for item in second.diagnostics
    ]
    assert first.document is source


@pytest.mark.parametrize("owner_tag", ("subProcess", "adHocSubProcess", "transaction"))
def test_embedded_subprocess_family_rejects_direct_io(owner_tag: str) -> None:
    base = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" targetNamespace="urn:subprocess-io">
 <bpmn:process id="Process"><bpmn:{owner_tag} id="Embedded"/></bpmn:process>
</bpmn:definitions>'''
    target_xml = base.replace(
        f'<bpmn:{owner_tag} id="Embedded"/>',
        f'<bpmn:{owner_tag} id="Embedded"><bpmn:ioSpecification id="ForbiddenIO">'
        '<bpmn:inputSet/><bpmn:outputSet/></bpmn:ioSpecification>'
        f'</bpmn:{owner_tag}>',
    )
    source = parse_bpmn_normative_document(base)
    target = parse_bpmn_normative_document(target_xml)
    operations, _key_map = _operations_to_reproduce(source, target)
    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=operations,
    ))
    assert "subprocess_direct_io_not_allowed" in _codes(result)
    prohibition = next(
        item for item in result.diagnostics
        if item.code == "subprocess_direct_io_not_allowed"
    )
    assert prohibition.normative_rule_id == (
        "omg-bpmn-2.0.2-10.3.1-embedded-subprocess-direct-io"
    )
    assert [
        item for item in result.diagnostics
        if item.occurrence_key == prohibition.occurrence_key
    ] == [prohibition]
    assert result.document is source


def test_abstract_declared_flow_element_with_concrete_task_xsi_type_is_authorable() -> None:
    source_xml = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:xsi="{XSI_NS}" targetNamespace="urn:abstract-particle-task">
 <bpmn:process id="Process">
  <bpmn:flowElement id="Task" xsi:type="bpmn:tTask"/>
 </bpmn:process>
</bpmn:definitions>'''
    source = parse_bpmn_normative_document(source_xml)
    task = next(item for item in source.occurrences if item.xml_id == "Task")

    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnSetAttributeV1(
            occurrence_key=task.key,
            name=_expanded("", "name"),
            lexical="Concrete task through an abstract particle",
        )],
    ))

    assert result.applied is True, [item.to_dict() for item in result.diagnostics]
    canonical = serialize_bpmn_normative_document(result.document)
    reparsed = parse_bpmn_normative_document(canonical)
    assert normative_graph_equivalent(result.document, reparsed)


@pytest.mark.parametrize(
    "owner_xsi_type",
    ("tSubProcess", "tAdHocSubProcess", "tTransaction"),
)
def test_abstract_declared_subprocess_xsi_type_uses_shared_direct_io_rule(
    owner_xsi_type: str,
) -> None:
    source_xml = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}"
 xmlns:xsi="{XSI_NS}" targetNamespace="urn:abstract-particle-subprocess">
 <bpmn:process id="Process">
  <bpmn:flowElement id="Owner" xsi:type="bpmn:{owner_xsi_type}">
   <bpmn:ioSpecification id="ForbiddenIO">
    <bpmn:inputSet id="InputSet"/><bpmn:outputSet id="OutputSet"/>
   </bpmn:ioSpecification>
  </bpmn:flowElement>
 </bpmn:process>
</bpmn:definitions>'''
    source = parse_bpmn_normative_document(source_xml)
    owner = next(item for item in source.occurrences if item.xml_id == "Owner")

    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnSetAttributeV1(
            occurrence_key=owner.key,
            name=_expanded("", "name"),
            lexical="Forbidden embedded direct IO",
        )],
    ))

    assert [item.code for item in result.diagnostics] == [
        "subprocess_direct_io_not_allowed"
    ]
    assert result.diagnostics[0].normative_rule_id == (
        "omg-bpmn-2.0.2-10.3.1-embedded-subprocess-direct-io"
    )
    assert result.document is source


def test_called_call_activity_io_fails_closed_until_callable_parity_is_proven() -> None:
    source_xml = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" xmlns:tns="urn:call-io" targetNamespace="urn:call-io">
 <bpmn:process id="Called"><bpmn:ioSpecification id="CalledIO"><bpmn:inputSet/><bpmn:outputSet/></bpmn:ioSpecification></bpmn:process>
 <bpmn:process id="Caller"><bpmn:callActivity id="Call" calledElement="tns:Called">
  <bpmn:ioSpecification id="CallIO"><bpmn:inputSet/><bpmn:outputSet/></bpmn:ioSpecification>
 </bpmn:callActivity></bpmn:process>
</bpmn:definitions>'''
    source = parse_bpmn_normative_document(source_xml)
    call_activity = next(
        item for item in source.occurrences
        if item.name.namespace == BPMN_MODEL_NS
        and item.name.local_name == "callActivity"
    )

    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnSetAttributeV1(
            occurrence_key=call_activity.key,
            name=_expanded("", "name"),
            lexical="Call",
        )],
    ))

    assert "call_activity_io_callable_match_unverified" in _codes(result)
    assert result.document is source


@pytest.mark.parametrize(
    ("insert_before", "anonymous_item", "expected_code"),
    (
        (
            '<bpmn:dataInput id="Input2"',
            '<bpmn:dataInput name="Anonymous input"/>\n   ',
            "io_data_input_not_in_input_set",
        ),
        (
            '<bpmn:inputSet id="InputSet1"',
            '<bpmn:dataOutput name="Anonymous output"/>\n   ',
            "io_data_output_not_in_output_set",
        ),
    ),
    ids=("data-input", "data-output"),
)
def test_idless_activity_io_cannot_bypass_primary_set_membership(
    insert_before: str,
    anonymous_item: str,
    expected_code: str,
) -> None:
    source_xml = TARGET_XML.replace(
        insert_before,
        f"{anonymous_item}{insert_before}",
        1,
    )
    source = parse_bpmn_normative_document(source_xml)
    task = next(
        item for item in source.occurrences
        if item.name.namespace == BPMN_MODEL_NS
        and item.name.local_name == "task"
    )

    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnSetAttributeV1(
            occurrence_key=task.key,
            name=_expanded("", "name"),
            lexical="Touched",
        )],
    ))

    assert expected_code in _codes(result)
    assert result.document is source


def test_activity_association_direction_allows_property_only_on_external_side() -> None:
    base = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" targetNamespace="urn:direction">
 <bpmn:process id="Process"><bpmn:task id="Activity"/></bpmn:process>
</bpmn:definitions>'''
    body = '''<bpmn:ioSpecification id="IO">
 <bpmn:dataInput id="Input"/><bpmn:dataOutput id="Output"/>
 <bpmn:inputSet><bpmn:dataInputRefs>Input</bpmn:dataInputRefs></bpmn:inputSet>
 <bpmn:outputSet><bpmn:dataOutputRefs>Output</bpmn:dataOutputRefs></bpmn:outputSet>
</bpmn:ioSpecification><bpmn:property id="Property"/>
<bpmn:dataInputAssociation id="In"><bpmn:sourceRef>Property</bpmn:sourceRef>
 <bpmn:targetRef>Input</bpmn:targetRef></bpmn:dataInputAssociation>
<bpmn:dataOutputAssociation id="Out"><bpmn:sourceRef>Output</bpmn:sourceRef>
 <bpmn:targetRef>Property</bpmn:targetRef></bpmn:dataOutputAssociation>'''
    target_xml = base.replace('<bpmn:task id="Activity"/>', f'<bpmn:task id="Activity">{body}</bpmn:task>')

    def apply_variant(xml: str):
        source = parse_bpmn_normative_document(base)
        target = parse_bpmn_normative_document(xml)
        operations, _key_map = _operations_to_reproduce(source, target)
        return apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
            expected_graph_sha256=normative_authoring_graph_sha256(source),
            operations=operations,
        ))

    accepted = apply_variant(target_xml)
    assert accepted.valid is True, [item.to_dict() for item in accepted.diagnostics]
    wrong_input = apply_variant(target_xml.replace(
        "<bpmn:targetRef>Input</bpmn:targetRef>",
        "<bpmn:targetRef>Property</bpmn:targetRef>",
        1,
    ))
    assert "activity_data_association_io_owner_mismatch" in _codes(wrong_input)
    wrong_output = apply_variant(target_xml.replace(
        "<bpmn:sourceRef>Output</bpmn:sourceRef>",
        "<bpmn:sourceRef>Property</bpmn:sourceRef>",
        1,
    ))
    assert "activity_data_association_io_owner_mismatch" in _codes(wrong_output)


def test_data_association_item_type_follows_backing_reference() -> None:
    base = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" xmlns:tns="urn:backing"
 targetNamespace="urn:backing">
 <bpmn:itemDefinition id="TypeA"/><bpmn:itemDefinition id="TypeB"/>
 <bpmn:process id="Process"><bpmn:dataObject id="Backing" itemSubjectRef="tns:TypeA"/>
  <bpmn:dataObjectReference id="Reference" dataObjectRef="Backing"/>
  <bpmn:task id="Activity"/>
 </bpmn:process>
</bpmn:definitions>'''
    activity_body = '''<bpmn:ioSpecification id="IO">
 <bpmn:dataInput id="Input" itemSubjectRef="tns:TypeA"/>
 <bpmn:inputSet><bpmn:dataInputRefs>Input</bpmn:dataInputRefs></bpmn:inputSet>
 <bpmn:outputSet/>
</bpmn:ioSpecification>
<bpmn:dataInputAssociation id="Association"><bpmn:sourceRef>Reference</bpmn:sourceRef>
 <bpmn:targetRef>Input</bpmn:targetRef>{transformation}</bpmn:dataInputAssociation>'''

    def apply_variant(*, input_type: str, transformation: str = ""):
        source = parse_bpmn_normative_document(base)
        body = activity_body.format(transformation=transformation).replace(
            'itemSubjectRef="tns:TypeA"',
            f'itemSubjectRef="tns:{input_type}"',
            1,
        )
        target_xml = base.replace(
            '<bpmn:task id="Activity"/>',
            f'<bpmn:task id="Activity">{body}</bpmn:task>',
        )
        target = parse_bpmn_normative_document(target_xml)
        operations, _key_map = _operations_to_reproduce(source, target)
        return apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
            expected_graph_sha256=normative_authoring_graph_sha256(source),
            operations=operations,
        ))

    matching = apply_variant(input_type="TypeA")
    assert matching.valid is True, [item.to_dict() for item in matching.diagnostics]
    mismatch = apply_variant(input_type="TypeB")
    assert "data_association_item_definition_mismatch" in _codes(mismatch)
    transformed = apply_variant(
        input_type="TypeB",
        transformation=(
            '<bpmn:transformation id="Transform">convert</bpmn:transformation>'
        ),
    )
    assert transformed.valid is True, [item.to_dict() for item in transformed.diagnostics]


def test_content_xsd_reference_and_placement_authorities_reject_candidates() -> None:
    source = parse_bpmn_normative_document(BASE_XML)
    task = _by_xml_id(source)["Activity"]
    io_placement = resolve_normative_child_placement(
        source,
        parent_key=task.key,
        element_name=_expanded(BPMN_MODEL_NS, "ioSpecification"),
    )
    incomplete = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnInsertOccurrenceV1(
            occurrence_key="occ_00000900",
            parent_key=task.key,
            sibling_index=0,
            placement=io_placement,
        )],
    ))
    assert "particle_min_occurs_not_met" in _codes(incomplete)

    forged = io_placement.model_copy(update={
        "binding": io_placement.binding.model_copy(update={
            "source_line": io_placement.binding.source_line + 1,
        }),
    })
    wrong_placement = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnInsertOccurrenceV1(
            occurrence_key="occ_00000901",
            parent_key=task.key,
            sibling_index=0,
            placement=forged,
        )],
    ))
    assert _codes(wrong_placement) == ("schema_placement_authority_mismatch",)

    target = parse_bpmn_normative_document(TARGET_XML)
    operations, key_map = _operations_to_reproduce(source, target)
    property_key = key_map[_by_xml_id(target)["Property"].key]
    task_key = _by_xml_id(source)["Activity"].key
    tampered: list[object] = []
    changed = False
    for operation in operations:
        if (
            isinstance(operation, BpmnSetLocalReferenceV1)
            and operation.occurrence_key == property_key
            and operation.slot.kind == "attribute"
            and operation.slot.attribute_name is not None
            and operation.slot.attribute_name.local_name == "itemSubjectRef"
        ):
            operation = operation.model_copy(update={"target_occurrence_keys": [task_key]})
            changed = True
        tampered.append(operation)
    assert changed
    reference_rejected = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=tampered,
    ))
    assert "normative_graph_reference_invalid" in _codes(reference_rejected)
    assert "bpmn_reference_target_type" in _codes(reference_rejected)

    xsd_operations: list[object] = []
    omitted_width = False
    for operation in operations:
        if (
            not omitted_width
            and isinstance(operation, BpmnSetAttributeV1)
            and operation.name.local_name == "width"
        ):
            omitted_width = True
            continue
        xsd_operations.append(operation)
    assert omitted_width
    xsd_rejected = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=xsd_operations,
    ))
    assert "normative_graph_xsd_invalid" in _codes(xsd_rejected)
    assert "normative_xsd_validation_failed" in _codes(xsd_rejected)


def test_import_receipt_external_target_is_exact_and_tamper_proof() -> None:
    namespace = "urn:costruct:test:operation-import"
    location = "types.xsd"
    schema = f'''<xsd:schema xmlns:xsd="{XSD_NS}" targetNamespace="{namespace}">
 <xsd:complexType name="ExternalOrder"><xsd:sequence/></xsd:complexType>
</xsd:schema>'''
    xml = f'''<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" xmlns:ext="{namespace}"
 targetNamespace="urn:costruct:test:operation-import-owner">
 <bpmn:import namespace="{namespace}" location="{location}" importType="{XSD_NS}"/>
 <bpmn:itemDefinition id="Item"/>
 <bpmn:process id="Process"/>
</bpmn:definitions>'''
    document = parse_bpmn_normative_document(
        xml,
        import_catalog=[{"namespace": namespace, "location": location, "xml": schema}],
    )
    item = _by_xml_id(document)["Item"]
    targets = resolve_normative_external_qname_targets(
        document,
        name=_expanded(namespace, "ExternalOrder"),
    )
    operation = BpmnSetExternalQNameReferenceV1(
        occurrence_key=item.key,
        slot=BpmnValueSlotV1(
            kind="attribute",
            attribute_name=_expanded("", "structureRef"),
        ),
        targets=list(targets),
    )
    accepted = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=[operation],
    ))
    assert accepted.valid is True, [item.to_dict() for item in accepted.diagnostics]
    structure_ref = next(
        value for value in _by_xml_id(accepted.document)["Item"].attributes
        if value.name.local_name == "structureRef"
    )
    assert structure_ref.value.external_targets == list(targets)

    forged_target = targets[0].model_copy(update={"component_kind": "element"})
    rejected = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=[operation.model_copy(update={"targets": [forged_target]})],
    ))
    assert _codes(rejected) == ("normative_external_target_authority_mismatch",)
    assert rejected.document is document


def test_id_change_and_every_reference_rewrite_commit_atomically() -> None:
    _source, _target, built, _key_map = _apply_target()
    document = built.document
    input_occurrence = _by_xml_id(document)["Input1"]
    id_change = BpmnSetAttributeV1(
        occurrence_key=input_occurrence.key,
        name=_expanded("", "id"),
        lexical="InputRenamed",
    )
    rejected = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=[id_change],
    ))
    assert _codes(rejected) == ("normative_graph_model_invalid",)
    assert rejected.document is document

    rewrites: list[object] = [id_change]
    for occurrence in document.occurrences:
        for attribute in occurrence.attributes:
            if input_occurrence.key in attribute.value.resolved_occurrence_keys:
                rewrites.append(BpmnSetLocalReferenceV1(
                    occurrence_key=occurrence.key,
                    slot=BpmnValueSlotV1(
                        kind="attribute",
                        attribute_name=attribute.name,
                        attribute_preferred_prefix=attribute.preferred_prefix,
                    ),
                    target_occurrence_keys=attribute.value.resolved_occurrence_keys,
                ))
        if (
            occurrence.text is not None
            and input_occurrence.key in occurrence.text.resolved_occurrence_keys
        ):
            rewrites.append(BpmnSetLocalReferenceV1(
                occurrence_key=occurrence.key,
                slot=BpmnValueSlotV1(kind="text"),
                target_occurrence_keys=occurrence.text.resolved_occurrence_keys,
            ))
    accepted = apply_bpmn_normative_operations(document, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(document),
        operations=rewrites,
    ))
    assert accepted.valid is True, [item.to_dict() for item in accepted.diagnostics]
    renamed = _by_xml_id(accepted.document)["InputRenamed"]
    assert renamed.key == input_occurrence.key
    for occurrence in accepted.document.occurrences:
        values = [item.value for item in occurrence.attributes]
        if occurrence.text is not None:
            values.append(occurrence.text)
        for value in values:
            if input_occurrence.key in value.resolved_occurrence_keys:
                assert "InputRenamed" in value.lexical


def test_aggregate_reference_budget_fails_before_graph_mutation() -> None:
    source = parse_bpmn_normative_document(BASE_XML)
    task = _by_xml_id(source)["Activity"]
    oversized_targets = [task.key] * 10_001
    result = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=normative_authoring_graph_sha256(source),
        operations=[BpmnSetLocalReferenceV1(
            occurrence_key=task.key,
            slot=BpmnValueSlotV1(kind="text"),
            target_occurrence_keys=oversized_targets,
        )],
    ))
    assert _codes(result) == ("normative_operation_batch_reference_limit_exceeded",)
    assert result.document is source


def test_other_aggregate_batch_budgets_fail_before_graph_mutation() -> None:
    source = parse_bpmn_normative_document(BASE_XML)
    task = _by_xml_id(source)["Activity"]
    graph_sha = normative_authoring_graph_sha256(source)

    encoded_value = "e" * (MAX_NORMATIVE_BATCH_ENCODED_BYTES // 3 + 1)
    encoded = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[
            BpmnSetAttributeV1(
                occurrence_key=task.key,
                name=_expanded("", "name"),
                lexical=encoded_value,
            )
            for _index in range(3)
        ],
    ))
    assert _codes(encoded) == ("normative_operation_batch_encoded_bytes_exceeded",)

    value = "v" * (MAX_NORMATIVE_BATCH_VALUE_BYTES // 2 + 1)
    value_bytes = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[
            BpmnSetAttributeV1(
                occurrence_key=task.key,
                name=_expanded("", "name"),
                lexical=value,
            )
            for _index in range(2)
        ],
    ))
    assert _codes(value_bytes) == ("normative_operation_batch_value_bytes_exceeded",)

    too_many_segments = [
        BpmnOrderedTextSegmentV1()
        for _index in range(MAX_NORMATIVE_BATCH_TEXT_SEGMENTS + 1)
    ]
    segments = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[BpmnSetOrderedContentV1(
            occurrence_key=task.key,
            segments=too_many_segments,
        )],
    ))
    assert _codes(segments) == ("normative_operation_batch_text_segment_limit_exceeded",)

    maximum_targets = [task.key] * MAX_NORMATIVE_BATCH_REFERENCE_TARGETS
    maximum_segments = [
        BpmnOrderedTextSegmentV1()
        for _index in range(MAX_NORMATIVE_BATCH_TEXT_SEGMENTS)
    ]
    work = apply_bpmn_normative_operations(source, BpmnNormativeOperationBatchV1(
        expected_graph_sha256=graph_sha,
        operations=[
            BpmnSetLocalReferenceV1(
                occurrence_key=task.key,
                slot=BpmnValueSlotV1(kind="text"),
                target_occurrence_keys=maximum_targets,
            ),
            BpmnSetOrderedContentV1(
                occurrence_key=task.key,
                segments=maximum_segments,
            ),
        ],
    ))
    assert _codes(work) == ("normative_operation_batch_work_limit_exceeded",)
    assert all(result.document is source for result in (encoded, value_bytes, segments, work))
