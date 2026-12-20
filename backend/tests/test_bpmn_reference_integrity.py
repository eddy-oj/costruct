from __future__ import annotations

from collections import Counter

import pytest

from app.bpmn.capability_manifest import (
    EXPECTED_CAPABILITY_MANIFEST_SHA256,
    GENERATED_WITHOUT_SEMANTIC_ANCHOR,
    capability_manifest,
    process_modeling_capability_status,
)
from app.bpmn.layout import layout_document
from app.bpmn.normalization import normalize_role_lanes
from app.bpmn.reference_integrity import (
    EXPECTED_REFERENCE_MANIFEST_SHA256,
    reference_site_manifest,
    validate_bpmn_reference_integrity,
)
from app.bpmn.schemas import BpmnProcessDocument
from app.bpmn.xml_codec import serialize_bpmn_document
from app.bpmn.xsd_registry import XSD_NS, clark, normative_xsd_registry, split_clark
from app.bpmn.xsd_validation import PINNED_OMG_BPMN_202_XSD_VALIDATOR


MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"


@pytest.fixture(autouse=True)
def reset_database() -> None:
    """These schema-only tests intentionally do not mutate the application DB."""


def _document(body: str, *, extra_namespaces: str = "", imports: str = "") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL_NS}"
                  xmlns:ext="urn:external"
                  xmlns:xsd="http://www.w3.org/2001/XMLSchema"
                  targetNamespace="urn:local"
                  {extra_namespaces}>
  {imports}
  {body}
</bpmn:definitions>"""


def _codes(xml: str, *, import_catalog=None) -> list[str]:
    return [
        item.code
        for item in validate_bpmn_reference_integrity(xml, import_catalog=import_catalog)
    ]


def _external_bpmn(body: str, *, namespace: str = "urn:external") -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="{MODEL_NS}" targetNamespace="{namespace}">
  {body}
</bpmn:definitions>'''


def test_reference_manifest_is_exactly_the_schema_derived_inventory() -> None:
    registry = normative_xsd_registry()
    manifest = reference_site_manifest()
    reference_types = {
        clark(XSD_NS, "QName"),
        clark(XSD_NS, "IDREF"),
        clark(XSD_NS, "IDREFS"),
    }
    expected_attribute_identities = {
        (item.owner_type_qname, "attribute", item.qname)
        for item in registry.direct_attributes
        if item.type_qname in reference_types
    }
    expected_child_identities = {
        (item.owner_type_qname, "child_element", item.element_qname)
        for item in registry.direct_particles
        if item.declared_type_qname in reference_types
    }

    assert {item.identity for item in manifest.attribute_sites} == expected_attribute_identities
    assert {item.identity for item in manifest.child_element_sites} == expected_child_identities
    assert len(manifest.sites) == len(expected_attribute_identities | expected_child_identities)
    assert manifest.manifest_sha256 == EXPECTED_REFERENCE_MANIFEST_SHA256
    assert len({item.evidence_id for item in manifest.sites}) == len(manifest.sites)


@pytest.mark.parametrize(
    "site",
    reference_site_manifest().sites,
    ids=lambda item: (
        f"{split_clark(item.owner_type_qname)[1]}-"
        f"{item.kind}-{split_clark(item.field_qname)[1]}"
    ),
)
def test_every_reference_site_has_a_non_tautological_target_rule(site) -> None:
    assert site.target_rule.normative_target
    assert site.target_rule.resolution in {
        "local_required",
        "local_or_explicit_import",
        "declaration_or_explicit_import",
    }
    if site.value_kind in {"IDREF", "IDREFS"}:
        assert site.target_rule.resolution == "local_required"
    assert site.source_schema.endswith(".xsd")
    assert site.source_line > 0
    # All official local attributes are correctly unqualified.  This catches
    # the former target-namespace-for-attributes inventory bug.
    if site.kind == "attribute":
        assert split_clark(site.field_qname)[0] == ""


def test_capability_manifest_exhaustively_covers_effective_facets_and_wildcards() -> None:
    registry = normative_xsd_registry()
    manifest = capability_manifest()

    expected_element_wildcards = 0
    expected_attribute_wildcards = 0
    for owner_type in registry.types:
        current = owner_type
        seen: set[str] = set()
        while current and current in registry.types and current not in seen:
            seen.add(current)
            definition = registry.types[current]
            expected_element_wildcards += len(definition.element_wildcards)
            if definition.derivation == "restriction":
                break
            current = definition.base_type_qname
        current = owner_type
        seen = set()
        while current and current in registry.types and current not in seen:
            seen.add(current)
            definition = registry.types[current]
            expected_attribute_wildcards += len(definition.any_attributes)
            current = definition.base_type_qname

    assert len(manifest.global_elements) == len(registry.elements)
    assert len(manifest.element_placements) == len(registry.all_effective_element_placements())
    assert len(manifest.attribute_placements) == len(registry.all_effective_attribute_placements())
    assert Counter(item.kind for item in manifest.wildcards) == {
        "element": expected_element_wildcards,
        "attribute": expected_attribute_wildcards,
    }
    assert manifest.manifest_sha256 == EXPECTED_CAPABILITY_MANIFEST_SHA256
    assert all(item.classification != "unclassified" for item in manifest.global_elements)
    assert all(item.classification != "unclassified" for item in manifest.element_placements)
    assert all(item.classification != "unclassified" for item in manifest.attribute_placements)
    assert len(manifest.compositors) > 0
    assert {item.semantics for item in manifest.compositors} >= {"ordered", "exclusive"}
    all_rows = (
        *manifest.global_elements,
        *manifest.element_placements,
        *manifest.attribute_placements,
        *manifest.compositors,
        *manifest.wildcards,
    )
    assert len({item.evidence.evidence_id for item in all_rows}) == len(all_rows)
    compositor_branch_ids = {
        branch.branch_id
        for compositor in manifest.compositors
        for branch in compositor.branches
    }
    assert all(
        branch_id in compositor_branch_ids
        for item in manifest.element_placements
        for branch_id in (
            *item.ordered_sequence_positions,
            *item.exclusive_choice_branches,
        )
    )


def test_capability_gate_is_fail_closed_and_generated_internals_are_not_addressable() -> None:
    manifest = capability_manifest()
    rows = (*manifest.global_elements, *manifest.element_placements)
    generated = [
        item
        for item in rows
        if split_clark(item.element_qname)[1] in GENERATED_WITHOUT_SEMANTIC_ANCHOR
        and item.classification not in {"infrastructure", "excluded_choreography"}
    ]

    assert generated
    occurrence_addressable = [
        item for item in generated
        if item.evidence.addressability == "normative_occurrence_key"
    ]
    assert len(occurrence_addressable) == 9
    assert all(
        split_clark(item.element_qname)[1] == "ioSpecification"
        for item in occurrence_addressable
    )
    assert all(
        item.evidence.addressability == "generated_without_semantic_anchor"
        for item in generated
        if item not in occurrence_addressable
    )
    assert all(not item.evidence.complete for item in generated)
    assert manifest.conformance_ready is False
    assert manifest.gap_evidence_ids
    status = process_modeling_capability_status()
    assert status["ready"] is False
    assert "bpmn_capability_evidence_incomplete" in status["gap_codes"]
    assert "bpmn_generated_elements_not_addressable" in status["gap_codes"]


def test_local_event_collision_uses_its_concrete_context_not_the_abstract_global_head() -> None:
    manifest = capability_manifest()
    placement = next(
        item
        for item in manifest.element_placements
        if split_clark(item.owner_type_qname)[1] == "tComplexBehaviorDefinition"
        and split_clark(item.element_qname)[1] == "event"
    )
    assert split_clark(placement.declared_type_qname or "")[1] == "tImplicitThrowEvent"
    assert placement.classification == "native_visual"
    assert placement.evidence.addressability == "generated_without_semantic_anchor"


def test_choreography_owner_context_exclusion_takes_precedence() -> None:
    manifest = capability_manifest()
    choreography_rows = [
        item
        for item in manifest.element_placements
        if split_clark(item.owner_type_qname)[1]
        in {
            "tChoreography", "tChoreographyActivity", "tChoreographyTask",
            "tSubChoreography", "tCallChoreography", "tGlobalChoreographyTask",
        }
    ]
    assert choreography_rows
    assert all(item.classification == "excluded_choreography" for item in choreography_rows)


def test_non_visual_semantic_roots_do_not_claim_di_evidence() -> None:
    manifest = capability_manifest()
    for local_name in {
        "message", "resource", "signal", "error", "escalation", "category",
        "categoryValue", "correlationKey", "dataObject", "dataStore",
    }:
        row = next(
            item
            for item in manifest.global_elements
            if split_clark(item.element_qname)[1] == local_name
        )
        assert row.classification == "lossless_semantic_only"
        assert row.evidence.di == "not_applicable"


def test_global_abstractness_includes_abstract_declared_complex_types() -> None:
    registry = normative_xsd_registry()
    manifest = capability_manifest()
    assert {
        item.element_qname for item in manifest.global_elements if item.abstract
    } == {
        qname for qname in registry.elements if registry.element_is_abstract(qname)
    }


def test_compositor_manifest_preserves_choice_context_and_order() -> None:
    manifest = capability_manifest()
    resource_ref = next(
        item
        for item in manifest.element_placements
        if split_clark(item.owner_type_qname)[1] == "tResourceRole"
        and split_clark(item.element_qname)[1] == "resourceRef"
    )
    time_date = next(
        item
        for item in manifest.element_placements
        if split_clark(item.owner_type_qname)[1] == "tTimerEventDefinition"
        and split_clark(item.element_qname)[1] == "timeDate"
    )
    time_duration = next(
        item
        for item in manifest.element_placements
        if split_clark(item.owner_type_qname)[1] == "tTimerEventDefinition"
        and split_clark(item.element_qname)[1] == "timeDuration"
    )

    assert resource_ref.min_occurs == "1"
    assert resource_ref.contextual_min_occurs == "0"
    assert resource_ref.context_required is False
    assert resource_ref.exclusive_choice_branches
    assert resource_ref.ordered_sequence_positions
    assert time_date.exclusive_choice_branches
    assert time_duration.exclusive_choice_branches
    assert time_date.exclusive_choice_branches != time_duration.exclusive_choice_branches


def test_official_xsd_and_manifest_agree_on_choice_cardinality() -> None:
    empty_resource_role = _document(
        '<bpmn:process id="process"><bpmn:resourceRole id="role"/></bpmn:process>'
    )
    two_timer_alternatives = _document("""
      <bpmn:process id="process">
        <bpmn:startEvent id="start">
          <bpmn:timerEventDefinition id="timer">
            <bpmn:timeDate/>
            <bpmn:timeDuration/>
          </bpmn:timerEventDefinition>
        </bpmn:startEvent>
      </bpmn:process>
    """)

    assert PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(empty_resource_role.encode()) == []
    findings = PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(two_timer_alternatives.encode())
    assert any(item.code == "normative_xsd_validation_failed" for item in findings)


def test_current_canonical_refund_export_has_no_reference_findings() -> None:
    document = BpmnProcessDocument.model_validate({
        "process": {"key": "refund", "name": "Customer refund"},
        "nodes": [
            {"key": "start", "node_type": "bpmnStartEvent", "name": "Requested", "role": "Customer"},
            {"key": "review", "node_type": "bpmnTask", "name": "Review", "role": "Support"},
            {"key": "end", "node_type": "bpmnEndEvent", "name": "Complete", "role": "Support"},
        ],
        "flows": [
            {"key": "request-review", "source_key": "start", "target_key": "review"},
            {"key": "review-end", "source_key": "review", "target_key": "end"},
        ],
        "lane_inference": {
            "defaults": [
                {"role": "Customer", "lane_key": "customer", "lane_name": "Customer", "order": 0},
                {"role": "Support", "lane_key": "support", "lane_name": "Support", "order": 1},
            ]
        },
    })
    normalized = normalize_role_lanes(document).document
    xml = serialize_bpmn_document(normalized, layout_document(normalized)).xml
    assert validate_bpmn_reference_integrity(xml) == ()


@pytest.mark.parametrize(
    ("body", "expected_code"),
    [
        (
            '<bpmn:process id="P"><bpmn:supports>MISSING_PROCESS</bpmn:supports></bpmn:process>',
            "bpmn_reference_unresolved",
        ),
        (
            '<bpmn:process id="P"><bpmn:sendTask id="send" messageRef="ext:M"/></bpmn:process>',
            "bpmn_external_reference_not_imported",
        ),
        (
            '<bpmn:process id="P"><bpmn:sendTask id="send" operationRef="missing:O"/></bpmn:process>',
            "bpmn_reference_unbound_prefix",
        ),
        (
            '<bpmn:process id="P"><bpmn:correlationSubscription id="sub" correlationKeyRef="missing"/></bpmn:process>',
            "bpmn_reference_unresolved",
        ),
        (
            '<bpmn:process id="P"><bpmn:task id="task"/><bpmn:exclusiveGateway id="gate" default="task"/></bpmn:process>',
            "bpmn_reference_target_type",
        ),
        (
            '<bpmn:process id="P"><bpmn:task id="task"><bpmn:dataInputAssociation id="a"><bpmn:sourceRef>task</bpmn:sourceRef><bpmn:targetRef>task</bpmn:targetRef></bpmn:dataInputAssociation></bpmn:task></bpmn:process>',
            "bpmn_reference_target_type",
        ),
    ],
)
def test_reference_integrity_rejects_missing_external_and_wrong_typed_targets(
    body: str,
    expected_code: str,
) -> None:
    assert expected_code in _codes(_document(body))


def test_external_qnames_require_a_complete_explicit_import() -> None:
    body = '<bpmn:process id="P"><bpmn:sendTask id="send" messageRef="ext:M" operationRef="ext:O"/></bpmn:process>'
    incomplete = '<bpmn:import namespace="urn:external" location="external.bpmn"/>'
    complete = (
        '<bpmn:import namespace="urn:external" location="external.bpmn" '
        'importType="http://www.omg.org/spec/BPMN/20100524/MODEL"/>'
    )

    assert _codes(_document(body, imports=incomplete)).count(
        "bpmn_external_reference_not_imported"
    ) == 2
    assert "bpmn_import_content_missing" in _codes(_document(body, imports=complete))
    assert "bpmn_external_reference_unverified" in _codes(_document(body, imports=complete))

    external_xml = _external_bpmn(
        '<bpmn:message id="M"/>'
        '<bpmn:interface id="I" name="External">'
        '<bpmn:operation id="O" name="Operate"><bpmn:inMessageRef>M</bpmn:inMessageRef></bpmn:operation>'
        '</bpmn:interface>'
    )
    catalog = [{
        "namespace": "urn:external",
        "location": "external.bpmn",
        "xml": external_xml,
    }]
    assert validate_bpmn_reference_integrity(
        _document(body, imports=complete), import_catalog=catalog,
    ) == ()


@pytest.mark.parametrize("import_type", ["text/plain", XSD_NS])
def test_bpmn_associations_reject_non_bpmn_import_types(import_type: str) -> None:
    imports = (
        '<bpmn:import namespace="urn:external" location="external.bpmn" '
        f'importType="{import_type}"/>'
    )
    xml = _document(
        '<bpmn:process id="P"><bpmn:sendTask id="send" messageRef="ext:M"/></bpmn:process>',
        imports=imports,
    )
    assert "bpmn_external_import_type_invalid" in _codes(xml)


def test_imported_event_definition_resource_and_endpoint_are_typed_and_resolved() -> None:
    imports = (
        '<bpmn:import namespace="urn:external" location="external.bpmn" '
        f'importType="{MODEL_NS}"/>'
    )
    external_xml = _external_bpmn(
        '<bpmn:timerEventDefinition id="ED"><bpmn:timeDuration>PT5M</bpmn:timeDuration></bpmn:timerEventDefinition>'
        '<bpmn:resource id="R" name="Reviewer"/>'
        '<bpmn:endPoint id="Endpoint"/>'
    )
    xml = _document(
        '<bpmn:collaboration id="C"><bpmn:participant id="Part" name="External">'
        '<bpmn:endPointRef>ext:Endpoint</bpmn:endPointRef>'
        '</bpmn:participant></bpmn:collaboration>'
        '<bpmn:process id="P"><bpmn:startEvent id="Start">'
        '<bpmn:eventDefinitionRef>ext:ED</bpmn:eventDefinitionRef>'
        '</bpmn:startEvent><bpmn:task id="Task"><bpmn:resourceRole id="Role">'
        '<bpmn:resourceRef>ext:R</bpmn:resourceRef>'
        '</bpmn:resourceRole></bpmn:task></bpmn:process>',
        imports=imports,
    )
    assert validate_bpmn_reference_integrity(xml, import_catalog=[{
        "namespace": "urn:external",
        "location": "external.bpmn",
        "xml": external_xml,
    }]) == ()


def test_import_catalog_rejects_xsd_invalid_bpmn_before_indexing_targets() -> None:
    imports = (
        '<bpmn:import namespace="urn:external" location="external.bpmn" '
        f'importType="{MODEL_NS}"/>'
    )
    local = _document(
        '<bpmn:process id="P"><bpmn:sendTask id="send" messageRef="ext:M"/></bpmn:process>',
        imports=imports,
    )
    invalid_external = _external_bpmn(
        '<bpmn:process id="XP"><bpmn:message id="M"/></bpmn:process>'
    )
    codes = _codes(local, import_catalog=[{
        "namespace": "urn:external",
        "location": "external.bpmn",
        "xml": invalid_external,
    }])
    assert "bpmn_import_normative_xsd_invalid" in codes
    assert "bpmn_external_reference_unverified" in codes


def test_local_reference_targets_are_checked_by_effective_inherited_type() -> None:
    xml = _document("""
      <bpmn:message id="message"/>
      <bpmn:interface id="interface" name="Sales">
        <bpmn:operation id="operation" name="Sell">
          <bpmn:inMessageRef>message</bpmn:inMessageRef>
        </bpmn:operation>
      </bpmn:interface>
      <bpmn:process id="process">
        <bpmn:sendTask id="send" messageRef="message" operationRef="operation"/>
        <bpmn:task id="receive"/>
        <bpmn:sequenceFlow id="flow" sourceRef="send" targetRef="receive"/>
        <bpmn:supports>process</bpmn:supports>
      </bpmn:process>
    """)
    assert validate_bpmn_reference_integrity(xml) == ()


def test_declaration_qnames_accept_declared_xsd_types_but_not_unimported_namespaces() -> None:
    valid = _document('<bpmn:itemDefinition id="item" structureRef="xsd:string"/>')
    invalid = _document('<bpmn:itemDefinition id="item" structureRef="ext:ExternalType"/>')

    assert validate_bpmn_reference_integrity(valid) == ()
    assert "bpmn_external_reference_not_imported" in _codes(invalid)


def test_item_definition_references_reject_a_wrong_local_bpmn_type() -> None:
    xml = _document(
        '<bpmn:process id="process"/>'
        '<bpmn:message id="message" itemRef="process"/>'
    )
    assert "bpmn_reference_target_type" in _codes(xml)


def test_unicode_xml_ncname_ids_and_qname_local_parts_are_accepted() -> None:
    xml = _document(
        '<bpmn:process id="Återbetalning">'
        '<bpmn:supports>Återbetalning</bpmn:supports>'
        '</bpmn:process>'
    )
    assert validate_bpmn_reference_integrity(xml) == ()


def test_di_semantic_reference_kinds_are_narrower_than_xsd_base_element() -> None:
    invalid = _document(
        """
        <bpmn:message id="message"/>
        <bpmn:process id="process"><bpmn:task id="task"/></bpmn:process>
        <bpmndi:BPMNDiagram xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" id="diagram">
          <bpmndi:BPMNPlane id="plane" bpmnElement="task">
            <bpmndi:BPMNShape id="shape" bpmnElement="message"/>
          </bpmndi:BPMNPlane>
        </bpmndi:BPMNDiagram>
        """,
    )
    valid = _document(
        """
        <bpmn:process id="process"><bpmn:task id="task"/></bpmn:process>
        <bpmndi:BPMNDiagram xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" id="diagram">
          <bpmndi:BPMNPlane id="plane" bpmnElement="process">
            <bpmndi:BPMNShape id="shape" bpmnElement="task"/>
          </bpmndi:BPMNPlane>
        </bpmndi:BPMNDiagram>
        """,
    )

    assert _codes(invalid).count("bpmn_reference_target_type") == 2
    assert validate_bpmn_reference_integrity(valid) == ()


def test_excluded_choreography_types_cannot_enter_process_modeling_di() -> None:
    xml = _document(
        """
        <bpmn:choreography id="choreography"/>
        <bpmndi:BPMNDiagram xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" id="diagram">
          <bpmndi:BPMNPlane id="plane" bpmnElement="choreography">
            <bpmndi:BPMNShape id="shape" bpmnElement="choreography"/>
          </bpmndi:BPMNPlane>
        </bpmndi:BPMNDiagram>
        """,
    )
    assert _codes(xml).count("bpmn_reference_target_type") == 2


def test_prefixed_schema_namespace_cannot_alias_a_local_instance_id() -> None:
    invalid = _document(
        """
        <bpmn:process id="OtherProcess">
          <bpmn:supports xmlns:dc="http://www.omg.org/spec/DD/20100524/DC">dc:OtherProcess</bpmn:supports>
        </bpmn:process>
        """
    )
    valid = _document(
        """
        <bpmn:process id="OtherProcess">
          <bpmn:supports xmlns:tns="urn:local">tns:OtherProcess</bpmn:supports>
        </bpmn:process>
        """
    )

    assert "bpmn_reference_namespace_mismatch" in _codes(invalid)
    assert validate_bpmn_reference_integrity(valid) == ()


def test_imported_external_qname_wins_over_a_same_local_part_id() -> None:
    imports = (
        '<bpmn:import namespace="urn:external" location="external.bpmn" '
        'importType="http://www.omg.org/spec/BPMN/20100524/MODEL"/>'
    )
    xml = _document(
        '<bpmn:message id="Shared"/>'
        '<bpmn:process id="process"><bpmn:sendTask id="send" messageRef="ext:Shared"/></bpmn:process>',
        imports=imports,
    )
    external_xml = _external_bpmn('<bpmn:message id="Shared"/>')
    assert validate_bpmn_reference_integrity(xml, import_catalog=[{
        "namespace": "urn:external",
        "location": "external.bpmn",
        "xml": external_xml,
    }]) == ()
