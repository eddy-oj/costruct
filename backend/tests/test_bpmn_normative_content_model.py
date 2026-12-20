from __future__ import annotations

from dataclasses import replace
import json

import pytest

from app.bpmn.normative_content_model import (
    CONTENT_BINDING_FORMAT,
    NormativeContentBinding,
    NormativeContentModelError,
    resolve_content_binding,
    validate_content_binding,
    validate_sibling_content,
    wildcard_namespace_allows,
)
from app.bpmn.normative_document import (
    BpmnCompositorBindingV1,
    BpmnExpandedNameV1,
)
from app.bpmn.xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    BpmnNormativeXsdRegistry,
    clark,
    normative_xsd_registry,
    split_clark,
)


def _codes(report) -> set[str]:
    return {item.code for item in report.errors}


def _deferred_codes(report) -> set[str]:
    return {item.code for item in report.deferred_to_pinned_xsd}


def _expanded(qname: str) -> BpmnExpandedNameV1:
    namespace, local_name = split_clark(qname)
    return BpmnExpandedNameV1(namespace=namespace, local_name=local_name)


def test_exact_substitution_binding_is_checksum_pinned_and_json_serializable() -> None:
    registry = normative_xsd_registry()
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
        sibling_index=1,
        sibling_element_qnames=(
            clark(BPMN_MODEL_NS, "startEvent"),
            clark(BPMN_MODEL_NS, "task"),
        ),
    )

    assert binding is not None
    assert binding.format == CONTENT_BINDING_FORMAT
    assert binding.schema_bundle_sha256 == registry.bundle_sha256
    assert binding.registry_inventory_sha256 == registry.inventory_sha256
    assert binding.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
    assert binding.declaring_owner_type_qname == binding.owner_type_qname
    assert binding.element_qname == clark(BPMN_MODEL_NS, "task")
    assert binding.resolved_child_type_qname == clark(BPMN_MODEL_NS, "tTask")
    assert binding.particle_element_qname == clark(BPMN_MODEL_NS, "flowElement")
    assert binding.compositor_path == ("sequence[1]", "element[5]")
    assert (binding.min_occurs, binding.max_occurs) == ("0", "unbounded")
    assert binding.via_substitution is True
    assert binding.wildcard is False
    assert binding.source_schema == "Semantic.xsd"
    assert binding.source_line == 1190

    encoded = json.loads(json.dumps(binding.to_dict()))
    assert NormativeContentBinding.from_dict(encoded) == binding


def test_binding_maps_without_loss_to_the_normative_document_compositor_model() -> None:
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    )
    assert binding is not None and binding.particle_element_qname is not None

    stored = BpmnCompositorBindingV1(
        schema_bundle_sha256=binding.schema_bundle_sha256,
        registry_inventory_sha256=binding.registry_inventory_sha256,
        owner_type=_expanded(binding.owner_type_qname),
        declaring_owner_type=_expanded(binding.declaring_owner_type_qname),
        particle_element=_expanded(binding.particle_element_qname),
        compositor_path=list(binding.compositor_path),
        min_occurs=binding.min_occurs,
        max_occurs=binding.max_occurs,
        contextual_min_occurs=binding.contextual_min_occurs,
        contextual_max_occurs=binding.contextual_max_occurs,
        via_inheritance=binding.via_inheritance,
        via_substitution=binding.via_substitution,
        wildcard=binding.wildcard,
        wildcard_namespace=binding.wildcard_namespace,
        process_contents=binding.process_contents,
        element_abstract=binding.element_abstract,
        ordered_sequence_positions=list(binding.ordered_sequence_positions),
        exclusive_choice_branches=list(binding.exclusive_choice_branches),
        source_schema=binding.source_schema,
        source_line=binding.source_line,
    )

    assert stored.owner_type.clark_name == binding.owner_type_qname
    assert stored.declaring_owner_type.clark_name == binding.declaring_owner_type_qname
    assert stored.particle_element is not None
    assert stored.particle_element.clark_name == binding.particle_element_qname
    assert stored.compositor_path == list(binding.compositor_path)


def test_inherited_effective_binding_preserves_declaring_owner_and_path() -> None:
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_DI_NS, "BPMNShape"),
        child_element_qname=clark(OMG_DC_NS, "Bounds"),
    )

    assert binding is not None
    assert binding.owner_type_qname == clark(BPMN_DI_NS, "BPMNShape")
    assert binding.declaring_owner_type_qname != binding.owner_type_qname
    assert binding.via_inheritance is True
    assert binding.via_substitution is False
    assert binding.compositor_path[0].startswith("inherited[")
    assert binding.resolved_child_type_qname == clark(OMG_DC_NS, "Bounds")
    assert (binding.contextual_min_occurs, binding.contextual_max_occurs) == ("1", "1")


def test_namespace_constraints_are_fail_closed_and_wildcards_are_exact() -> None:
    target = BPMN_MODEL_NS
    assert wildcard_namespace_allows(
        "##any", candidate_namespace="", target_namespace=target
    )
    assert wildcard_namespace_allows(
        "##other", candidate_namespace="urn:vendor", target_namespace=target
    )
    assert not wildcard_namespace_allows(
        "##other", candidate_namespace=target, target_namespace=target
    )
    assert not wildcard_namespace_allows(
        "##other", candidate_namespace="", target_namespace=target
    )
    assert wildcard_namespace_allows(
        "##targetNamespace ##local",
        candidate_namespace="",
        target_namespace=target,
    )
    assert not wildcard_namespace_allows(
        "##other urn:ambiguous",
        candidate_namespace="urn:ambiguous",
        target_namespace=target,
    )

    extension_type = clark(BPMN_MODEL_NS, "tExtensionElements")
    foreign = resolve_content_binding(
        parent_type_qname=extension_type,
        child_element_qname=clark("urn:vendor", "payload"),
    )
    assert foreign is not None
    assert foreign.wildcard is True
    assert foreign.particle_element_qname is None
    assert foreign.wildcard_namespace == "##other"
    assert foreign.process_contents == "lax"
    assert foreign.compositor_path == ("sequence[1]", "any[1]")
    assert foreign.resolved_child_type_qname is None

    assert resolve_content_binding(
        parent_type_qname=extension_type,
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    ) is None
    assert resolve_content_binding(
        parent_type_qname=extension_type,
        child_element_qname="unqualifiedPayload",
    ) is None


def test_exact_placement_precedes_an_any_namespace_wildcard() -> None:
    # tDocumentation has an ##any wildcard.  The occurrence is bound to that
    # particle while retaining the known global child type for downstream
    # attribute/content resolution.
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tDocumentation"),
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    )
    assert binding is not None and binding.wildcard
    assert binding.wildcard_namespace == "##any"
    assert binding.resolved_child_type_qname == clark(BPMN_MODEL_NS, "tTask")


def test_ordered_occurrence_coordinates_are_verified_before_matching() -> None:
    with pytest.raises(NormativeContentModelError, match="does not match"):
        resolve_content_binding(
            parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
            child_element_qname=clark(BPMN_MODEL_NS, "task"),
            sibling_index=0,
            sibling_element_qnames=(clark(BPMN_MODEL_NS, "startEvent"),),
        )
    with pytest.raises(NormativeContentModelError, match="required"):
        resolve_content_binding(
            parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
            child_element_qname=clark(BPMN_MODEL_NS, "task"),
            sibling_element_qnames=(clark(BPMN_MODEL_NS, "task"),),
        )


def test_supplied_binding_validation_rejects_stale_or_forged_authority() -> None:
    binding = resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    )
    assert binding is not None

    accepted = validate_content_binding(binding)
    assert accepted.valid is True
    assert accepted.fully_proven is False
    assert _codes(accepted) == set()
    assert "complete_content_model_validation_deferred_to_pinned_xsd" in _deferred_codes(
        accepted
    )

    forged = replace(binding, source_line=binding.source_line + 1)
    assert "content_binding_does_not_match_registry" in _codes(
        validate_content_binding(forged)
    )

    stale = replace(binding, schema_bundle_sha256="0" * 64)
    stale_codes = _codes(validate_content_binding(stale))
    assert "content_binding_schema_bundle_mismatch" in stale_codes
    assert "content_binding_does_not_match_registry" in stale_codes

    wrong_parent = validate_content_binding(
        binding,
        parent_element_qname=clark(BPMN_MODEL_NS, "definitions"),
    )
    assert "content_binding_has_no_xsd_placement" in _codes(wrong_parent)


def test_sibling_validation_proves_required_and_max_occurs_counts() -> None:
    shape_type = clark(BPMN_DI_NS, "BPMNShape")
    bounds = clark(OMG_DC_NS, "Bounds")

    missing = validate_sibling_content(
        parent_type_qname=shape_type,
        child_element_qnames=(),
    )
    assert "particle_min_occurs_not_met" in _codes(missing)

    accepted = validate_sibling_content(
        parent_type_qname=shape_type,
        child_element_qnames=(bounds,),
    )
    assert accepted.valid is True
    assert accepted.fully_proven is False

    duplicate = validate_sibling_content(
        parent_type_qname=shape_type,
        child_element_qnames=(bounds, bounds),
    )
    assert "particle_max_occurs_exceeded" in _codes(duplicate)


def test_substitution_members_share_one_particle_occurrence_ledger() -> None:
    owner = clark(BPMN_MODEL_NS, "tResourceAssignmentExpression")
    member = clark(BPMN_MODEL_NS, "formalExpression")

    missing = validate_sibling_content(
        parent_type_qname=owner,
        child_element_qnames=(),
    )
    assert [item.code for item in missing.errors].count("particle_min_occurs_not_met") == 1

    accepted = validate_sibling_content(
        parent_type_qname=owner,
        child_element_qnames=(member,),
    )
    assert accepted.valid is True

    duplicate = validate_sibling_content(
        parent_type_qname=owner,
        child_element_qnames=(member, member),
    )
    assert "particle_max_occurs_exceeded" in _codes(duplicate)


def test_sibling_validation_proves_only_nonrepeating_sequence_order() -> None:
    definitions_type = clark(BPMN_MODEL_NS, "tDefinitions")
    process = clark(BPMN_MODEL_NS, "process")
    diagram = clark(BPMN_DI_NS, "BPMNDiagram")

    accepted = validate_sibling_content(
        parent_type_qname=definitions_type,
        child_element_qnames=(process, diagram),
    )
    assert "sequence_branch_order_violation" not in _codes(accepted)

    reversed_order = validate_sibling_content(
        parent_type_qname=definitions_type,
        child_element_qnames=(diagram, process),
    )
    assert "sequence_branch_order_violation" in _codes(reversed_order)

    # Bounds belongs to an inherited base sequence and BPMNLabel to a derived
    # sequence.  Their cross-extension order is deliberately left to XSD.
    cross_extension = validate_sibling_content(
        parent_type_qname=clark(BPMN_DI_NS, "BPMNShape"),
        child_element_qnames=(
            clark(BPMN_DI_NS, "BPMNLabel"),
            clark(OMG_DC_NS, "Bounds"),
        ),
    )
    assert "sequence_branch_order_violation" not in _codes(cross_extension)
    assert "complete_content_model_validation_deferred_to_pinned_xsd" in _deferred_codes(
        cross_extension
    )


def test_strict_wildcard_declaration_is_explicitly_deferred_to_pinned_xsd() -> None:
    registry: BpmnNormativeXsdRegistry = normative_xsd_registry()
    anonymous_di_type = next(
        item.qname
        for item in registry.types.values()
        if item.anonymous and item.source_schema == "DI.xsd"
    )
    binding = resolve_content_binding(
        parent_type_qname=anonymous_di_type,
        child_element_qname=clark("urn:vendor", "payload"),
    )
    assert binding is not None
    assert binding.wildcard is True
    assert binding.process_contents == "strict"

    report = validate_content_binding(binding)
    assert report.valid is True
    assert "strict_wildcard_declaration_resolution_deferred_to_pinned_xsd" in _deferred_codes(
        report
    )


def test_unknown_parent_or_child_fails_closed() -> None:
    assert resolve_content_binding(
        parent_type_qname=clark("urn:unknown", "Parent"),
        child_element_qname=clark(BPMN_MODEL_NS, "task"),
    ) is None
    assert resolve_content_binding(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qname=clark("urn:unknown", "payload"),
    ) is None

    report = validate_sibling_content(
        parent_type_qname=clark(BPMN_MODEL_NS, "tProcess"),
        child_element_qnames=(clark("urn:unknown", "payload"),),
    )
    assert "child_has_no_effective_xsd_placement" in _codes(report)
