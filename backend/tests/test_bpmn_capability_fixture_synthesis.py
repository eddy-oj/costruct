from __future__ import annotations

from collections import Counter

from app.bpmn.capability_builtin_coverage import builtin_coverage_registry
from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_fixture_synthesis import (
    minimal_owner_paths,
    schema_fixture_synthesis_inventory,
)
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark, normative_xsd_registry


EXPECTED_SYNTHESIS_INVENTORY_SHA256 = (
    "592887eb751538a94c98f6b8cd46c216a9486c6e856cf38c6da27ffc47c2fed3"
)


def test_schema_fixture_inventory_partitions_every_exact_residual_row() -> None:
    inventory = schema_fixture_synthesis_inventory()

    assert inventory.inventory_sha256 == EXPECTED_SYNTHESIS_INVENTORY_SHA256
    assert inventory.residual_evidence_rows == 1_827
    assert inventory.concrete_positive_plan_rows == 1_780
    assert inventory.abstract_validation_only_rows == 47
    assert inventory.owner_path_count == 123
    assert inventory.owner_path_max_depth == 4
    assert inventory.disposition_counts == {
        "abstract_validation_only": 47,
        "addressable_schema_probe_candidate": 640,
        "blocked_generated_without_semantic_anchor": 365,
        "blocked_infrastructure_only": 330,
        "blocked_schema_only_codec": 445,
    }
    assert inventory.blocker_counts == {
        "missing_independent_generated_binding_anchor": 365,
        "missing_independently_addressable_infrastructure_anchor": 330,
        "missing_lossless_import_codec_addressability": 445,
    }
    assert Counter(
        (item.row_kind, item.disposition) for item in inventory.plans
    ) == {
        ("attribute_placement", "addressable_schema_probe_candidate"): 180,
        ("attribute_placement", "blocked_generated_without_semantic_anchor"): 99,
        ("attribute_placement", "blocked_infrastructure_only"): 14,
        ("attribute_placement", "blocked_schema_only_codec"): 83,
        ("compositor", "addressable_schema_probe_candidate"): 140,
        ("compositor", "blocked_generated_without_semantic_anchor"): 55,
        ("compositor", "blocked_infrastructure_only"): 8,
        ("compositor", "blocked_schema_only_codec"): 71,
        ("element_placement", "abstract_validation_only"): 39,
        ("element_placement", "addressable_schema_probe_candidate"): 238,
        ("element_placement", "blocked_generated_without_semantic_anchor"): 147,
        ("element_placement", "blocked_infrastructure_only"): 296,
        ("element_placement", "blocked_schema_only_codec"): 216,
        ("global_element", "abstract_validation_only"): 8,
        ("global_element", "addressable_schema_probe_candidate"): 39,
        ("global_element", "blocked_generated_without_semantic_anchor"): 34,
        ("global_element", "blocked_infrastructure_only"): 6,
        ("global_element", "blocked_schema_only_codec"): 38,
        ("wildcard", "addressable_schema_probe_candidate"): 43,
        ("wildcard", "blocked_generated_without_semantic_anchor"): 30,
        ("wildcard", "blocked_infrastructure_only"): 6,
        ("wildcard", "blocked_schema_only_codec"): 37,
    }

    plan_ids = {item.evidence_id for item in inventory.plans}
    assert plan_ids.isdisjoint(builtin_coverage_registry().covered_evidence_ids)
    assert len(plan_ids) == len(inventory.plans)
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849


def test_every_concrete_owner_has_a_minimal_non_choreography_schema_path() -> None:
    registry = normative_xsd_registry()
    manifest = capability_manifest()
    paths = minimal_owner_paths()
    root_type = registry.element_type(clark(BPMN_MODEL_NS, "definitions"))
    placement_classes = {
        (item.owner_type_qname, item.element_qname, item.compositor_path): (
            item.classification
        )
        for item in manifest.element_placements
    }
    type_classes = {
        item.declared_type_qname: item.classification
        for item in manifest.global_elements
        if item.declared_type_qname is not None
    }

    assert root_type is not None
    for target_type, steps in paths.items():
        current_type = root_type
        for step in steps:
            assert step.owner_type_qname == current_type
            placement = next(
                item
                for item in registry.effective_element_placements(current_type)
                if item.element_qname == step.element_qname
                and item.compositor_path == step.compositor_path
            )
            assert placement.abstract is False
            assert placement_classes[
                (current_type, step.element_qname, step.compositor_path)
            ] not in {"excluded_choreography", "excluded_execution"}
            assert type_classes.get(step.instance_type_qname) not in {
                "excluded_choreography",
                "excluded_execution",
            }
            if step.xsi_type_qname is None:
                assert step.instance_type_qname == placement.declared_type_qname
            else:
                cursor = registry.types[step.instance_type_qname]
                lineage = {cursor.qname}
                while cursor.base_type_qname in registry.types:
                    cursor = registry.types[cursor.base_type_qname]
                    lineage.add(cursor.qname)
                assert placement.declared_type_qname in lineage
            current_type = step.instance_type_qname
        assert current_type == target_type


def test_every_plan_has_an_exact_positive_token_and_row_derived_negatives() -> None:
    inventory = schema_fixture_synthesis_inventory()
    registry = normative_xsd_registry()

    for plan in inventory.plans:
        assert plan.positive_token.token_kind == plan.row_kind
        assert plan.negative_mutation_codes
        assert "source_first_second_exact_token_value_equivalence" in (
            plan.synthesis_requirement_codes
        )
        if plan.disposition == "abstract_validation_only":
            assert plan.target_element_step is None
            assert plan.addressability_blocker_codes == ()
            assert plan.negative_mutation_codes == (
                "direct_abstract_instance_rejected",
                "exact_concrete_substitution_or_xsi_type_accepted",
            )
            continue

        if plan.owner_type_qname is not None:
            terminal_type = (
                plan.ancestor_steps[-1].instance_type_qname
                if plan.ancestor_steps
                else registry.element_type(clark(BPMN_MODEL_NS, "definitions"))
            )
            assert terminal_type == plan.owner_type_qname
        if plan.row_kind == "element_placement":
            assert plan.target_element_step is not None
            assert (
                plan.target_element_step.owner_type_qname
                == plan.owner_type_qname
            )
            assert plan.target_element_step.element_qname == plan.subject_qname
        if plan.row_kind == "attribute_placement":
            assert plan.positive_token.value_strategy == (
                "fixed_then_enum_then_type_minimal"
            )
        if plan.row_kind == "compositor":
            assert plan.positive_token.exact_branch_ids

        if plan.addressability in {
            "semantic_key",
            "owner_semantic_key_and_ordinal",
            "normative_occurrence_key",
        }:
            assert plan.addressability_blocker_codes == ()
        else:
            assert len(plan.addressability_blocker_codes) == 1
