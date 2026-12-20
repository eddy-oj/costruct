from __future__ import annotations

import json

import pytest

from app.bpmn.xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_FILES,
    XSD_NS,
    BpmnNormativeXsdRegistry,
    XsdRegistryDriftError,
    clark,
)


EXPECTED_BUNDLE_SHA256 = "69ad0e70b82a2ae1481ccb4b8448834bc9be43c4ec3c62fb09d48538864e0a87"
EXPECTED_INVENTORY_SHA256 = "aaaf7217fffd85ee020d776dca9d13cdbcf874d27345252e5d16ed5ccd0911a7"
EXPECTED_COUNTS = {
    "schema_documents": 5,
    "schema_references": 5,
    "global_elements": 154,
    "global_attributes": 0,
    "complex_types": 155,
    "named_complex_types": 154,
    "anonymous_complex_types": 1,
    "simple_types": 15,
    "named_simple_types": 13,
    "anonymous_simple_types": 2,
    "closed_enum_simple_types": 13,
    "direct_element_particles": 159,
    "required_direct_element_particles": 25,
    "defaulted_direct_element_particles": 0,
    "direct_attributes": 195,
    "required_direct_attributes": 36,
    "defaulted_direct_attributes": 41,
    "fixed_direct_attributes": 0,
    "element_wildcards": 5,
    "any_attributes": 4,
    "substitution_edges": 79,
    "effective_element_placements": 1266,
    "effective_substitution_placements": 462,
    "effective_inherited_element_placements": 896,
    "effective_attribute_placements": 456,
    "effective_inherited_attribute_placements": 261,
    "reachable_global_elements": 134,
    "reachable_complex_types": 155,
    "reachable_element_placements": 1151,
}


@pytest.fixture(scope="module")
def registry() -> BpmnNormativeXsdRegistry:
    return BpmnNormativeXsdRegistry()


def test_checksum_bound_inventory_matches_the_reviewed_baseline(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    assert tuple(registry.schemas) == XSD_FILES
    assert registry.bundle_sha256 == EXPECTED_BUNDLE_SHA256
    assert registry.inventory_counts() == EXPECTED_COUNTS
    assert registry.inventory_sha256 == EXPECTED_INVENTORY_SHA256
    registry.assert_inventory_baseline(
        bundle_sha256=EXPECTED_BUNDLE_SHA256,
        inventory_sha256=EXPECTED_INVENTORY_SHA256,
        counts=EXPECTED_COUNTS,
    )


def test_qnames_are_resolved_at_each_declaration_site(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    definitions_type = clark(BPMN_MODEL_NS, "tDefinitions")
    bpmn_diagram = clark(BPMN_DI_NS, "BPMNDiagram")
    diagram_particle = next(
        item for item in registry.types[definitions_type].particles if item.element_qname == bpmn_diagram
    )
    assert diagram_particle.declaration_kind == "ref"
    assert diagram_particle.declared_type_qname == clark(BPMN_DI_NS, "BPMNDiagram")

    shape_type = clark(BPMN_DI_NS, "BPMNShape")
    bounds = next(
        item
        for item in registry.effective_element_placements(shape_type)
        if item.element_qname == clark(OMG_DC_NS, "Bounds")
    )
    assert bounds.declared_type_qname == clark(OMG_DC_NS, "Bounds")
    assert bounds.via_inheritance is True

    plane_type = clark(OMG_DI_NS, "Plane")
    substituted_shape = next(
        item
        for item in registry.effective_element_placements(plane_type)
        if item.element_qname == clark(BPMN_DI_NS, "BPMNShape")
    )
    assert substituted_shape.particle_element_qname == clark(OMG_DI_NS, "DiagramElement")
    assert substituted_shape.declared_type_qname == shape_type
    assert substituted_shape.via_substitution is True


def test_effective_placements_preserve_owner_path_inheritance_and_substitution(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    process_type = clark(BPMN_MODEL_NS, "tProcess")
    placements = registry.effective_element_placements(process_type)
    identities = [item.identity for item in placements]
    assert len(identities) == len(set(identities))
    assert all(identity[1] == process_type and identity[2] for identity in identities)

    task = next(
        item
        for item in placements
        if item.element_qname == clark(BPMN_MODEL_NS, "task")
    )
    assert task.particle_element_qname == clark(BPMN_MODEL_NS, "flowElement")
    assert task.declared_type_qname == clark(BPMN_MODEL_NS, "tTask")
    assert task.via_substitution is True
    assert task.via_inheritance is False

    documentation = next(
        item
        for item in placements
        if item.element_qname == clark(BPMN_MODEL_NS, "documentation")
    )
    assert documentation.declaring_owner_type_qname == clark(BPMN_MODEL_NS, "tBaseElement")
    assert documentation.compositor_path[0].startswith("inherited[")

    resolved = registry.resolve_child(
        parent_type_qname=process_type,
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    )
    assert resolved is not None
    assert resolved.effective_placement == task


def test_local_name_collision_does_not_become_a_global_abstract_element(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    # Semantic.xsd has both an abstract global model:event declaration and a
    # concrete local model:event particle on tComplexBehaviorDefinition.
    resolved = registry.resolve_child(
        parent_type_qname=clark(BPMN_MODEL_NS, "tComplexBehaviorDefinition"),
        child_element_qname=clark(BPMN_MODEL_NS, "event"),
    )
    assert resolved is not None
    assert resolved.particle.declaration_kind == "name"
    assert resolved.type_qname == clark(BPMN_MODEL_NS, "tImplicitThrowEvent")
    assert resolved.via_substitution is False
    assert resolved.abstract is False


def test_attributes_enums_defaults_and_wildcards_are_explicit(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    boundary_type = clark(BPMN_MODEL_NS, "tBoundaryEvent")
    attached_to = registry.attribute_rule(
        type_qname=boundary_type,
        namespace="",
        local_name="attachedToRef",
    )
    cancel_activity = registry.attribute_rule(
        type_qname=boundary_type,
        namespace="",
        local_name="cancelActivity",
    )
    assert attached_to is not None and attached_to.required
    assert attached_to.type_qname == clark(XSD_NS, "QName")
    assert cancel_activity is not None and cancel_activity.default == "true"
    assert cancel_activity.type_qname == clark(XSD_NS, "boolean")

    gateway_direction = registry.attribute_rule(
        type_qname=clark(BPMN_MODEL_NS, "tGateway"),
        namespace="",
        local_name="gatewayDirection",
    )
    assert gateway_direction is not None
    assert gateway_direction.enum_values == ("Unspecified", "Converging", "Diverging", "Mixed")
    assert gateway_direction.enum_is_exhaustive is True
    assert registry.attribute_value_error(gateway_direction, "sideways") is not None

    implementation = registry.attribute_rule(
        type_qname=clark(BPMN_MODEL_NS, "tServiceTask"),
        namespace="",
        local_name="implementation",
    )
    assert implementation is not None
    assert implementation.enum_values == ("##unspecified", "##WebService")
    assert implementation.enum_is_exhaustive is False
    assert registry.attribute_value_error(implementation, "https://example.test/worker") is None

    definitions_any_attribute = registry.type_any_attributes(
        clark(BPMN_MODEL_NS, "tDefinitions")
    )
    assert [(item.namespace_constraint, item.process_contents) for item in definitions_any_attribute] == [
        ("##other", "lax")
    ]
    extension_any = registry.type_element_wildcards(
        clark(BPMN_MODEL_NS, "tExtensionElements")
    )
    assert [
        (item.namespace_constraint, item.process_contents, item.min_occurs, item.max_occurs)
        for item in extension_any
    ] == [("##other", "lax", "0", "unbounded")]
    anonymous_di_type = next(item for item in registry.types.values() if item.anonymous)
    assert anonymous_di_type.source_schema == "DI.xsd"
    assert len(anonymous_di_type.element_wildcards) == 1
    assert anonymous_di_type.element_wildcards[0].process_contents == "strict"


def test_reachability_and_unknowns_do_not_imply_implementation_support(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    reachable = registry.reachable_inventory()
    assert clark(BPMN_MODEL_NS, "definitions") in reachable.global_element_qnames
    assert clark(BPMN_MODEL_NS, "choreography") in reachable.global_element_qnames
    # dc:Point is used as a local element's type; that does not make the
    # separate global dc:Point declaration a reachable element placement.
    assert clark(OMG_DC_NS, "Point") not in reachable.global_element_qnames
    assert clark(BPMN_MODEL_NS, "callableElement") not in reachable.global_element_qnames
    assert clark(BPMN_MODEL_NS, "dataAssociation") not in reachable.global_element_qnames
    # Concrete BPMNDI elements derive through the abstract DI hierarchy.  A
    # reachability inventory that omits these bases cannot classify inherited
    # particles/attributes or visual-interchange coverage honestly.
    assert clark(OMG_DI_NS, "Diagram") in reachable.type_qnames
    assert clark(OMG_DI_NS, "DiagramElement") in reachable.type_qnames
    assert clark(OMG_DI_NS, "Shape") in reachable.type_qnames
    assert clark(OMG_DI_NS, "Edge") in reachable.type_qnames

    assert registry.resolve_child(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=clark("urn:not-bpmn", "unknown"),
    ) is None
    assert registry.attribute_rule(
        type_qname=clark(BPMN_MODEL_NS, "tTask"),
        namespace="",
        local_name="unknown",
    ) is None

    manifest = registry.inventory_manifest()
    assert set(manifest) == {
        "standard",
        "registry_format_version",
        "schema_bundle_sha256",
        "inventory_sha256",
        "counts",
    }
    serialized = json.dumps(manifest)
    assert "ready" not in serialized
    assert "support" not in serialized
    assert "classification" not in serialized


def test_baseline_assertion_reports_inventory_drift(
    registry: BpmnNormativeXsdRegistry,
) -> None:
    changed_counts = dict(EXPECTED_COUNTS)
    changed_counts["global_elements"] += 1
    with pytest.raises(XsdRegistryDriftError, match="inventory_sha256 expected.*counts changed"):
        registry.assert_inventory_baseline(
            bundle_sha256=EXPECTED_BUNDLE_SHA256,
            inventory_sha256="0" * 64,
            counts=changed_counts,
        )
