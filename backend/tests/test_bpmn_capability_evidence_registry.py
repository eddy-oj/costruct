from __future__ import annotations

from collections import Counter

import pytest

from app.bpmn import capability_builtin_coverage as builtin
from app.bpmn.capability_evidence_registry import (
    capability_evidence_registry,
    normative_applicability_projection,
)
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.conformance import process_modeling_conformance_status
from app.bpmn.xsd_registry import (
    BPMN_MODEL_NS,
    OMG_DC_NS,
    clark,
    normative_xsd_registry,
)


def test_normative_applicability_is_an_exact_definitions_graph_projection() -> None:
    """Independently derive the target IDs rather than trusting row labels."""

    manifest = capability_manifest()
    xsd = normative_xsd_registry()
    reachable = xsd.reachable_inventory(clark(BPMN_MODEL_NS, "definitions"))
    reachable_placements = set(reachable.placement_identities)
    placement_by_identity = {
        item.identity: item for item in xsd.all_effective_element_placements()
    }
    directly_resolved_types = {
        item
        for item in (
            xsd.elements[reachable.root_element_qname].type_qname,
            *(
                placement_by_identity[identity].declared_type_qname
                for identity in reachable_placements
            ),
        )
        if item is not None
    }
    instantiable_types = {
        item
        for item in directly_resolved_types
        if item not in xsd.types or not xsd.types[item].abstract
    }
    excluded = {"excluded_choreography", "excluded_execution"}
    expected: set[str] = set()
    expected.update(
        item.evidence.evidence_id
        for item in manifest.global_elements
        if item.classification not in excluded
        and item.element_qname in set(reachable.global_element_qnames)
    )
    expected.update(
        item.evidence.evidence_id
        for item in manifest.element_placements
        if item.classification not in excluded
        and item.owner_type_qname in instantiable_types
        and (item.element_qname, item.owner_type_qname, item.compositor_path)
        in reachable_placements
    )
    for rows in (
        manifest.attribute_placements,
        manifest.compositors,
        manifest.wildcards,
    ):
        expected.update(
            item.evidence.evidence_id
            for item in rows
            if item.classification not in excluded
            and item.owner_type_qname in instantiable_types
        )

    projection = normative_applicability_projection()
    assert projection.proof_sha256 == "9815497ed5f1ed33e20fd30347e98643e5fc5bde91a7a4b09d7edeff2a3086a3"
    assert set(projection.applicable_evidence_ids) == expected
    assert len(expected) == 1_849
    assert {
        reason: len(ids)
        for reason, ids in projection.not_applicable_evidence_ids_by_reason.items()
    } == {
        "non_instantiable_effective_owner_context": 255,
        "outside_process_modeling_target": 251,
        "unreachable_global_declaration": 19,
    }


def test_abstract_owner_rows_project_to_exact_concrete_inherited_facets() -> None:
    """N/A base contexts cannot erase facets inherited by a concrete type."""

    projection = normative_applicability_projection()
    applicable = set(projection.applicable_evidence_ids)

    assert len(projection.concrete_inheritance_projection) == 255
    assert all(counterparts for counterparts in projection.concrete_inheritance_projection.values())
    assert all(
        counterpart in applicable
        for counterparts in projection.concrete_inheritance_projection.values()
        for counterpart in counterparts
    )
    assert not (
        set(projection.concrete_inheritance_projection) & applicable
    )
    assert len(projection.abstract_validation_projection) == 47
    assert all(projection.abstract_validation_projection.values())
    assert set(projection.abstract_validation_projection) <= applicable

    registry = capability_evidence_registry()
    by_id = {item.evidence_id: item for item in registry.rows}
    for evidence_id in projection.abstract_validation_projection:
        row = by_id[evidence_id]
        assert row.normatively_applicable is True
        assert {
            stage.stage: (stage.state, stage.required_facets)
            for stage in row.stages
        }["validate"] == (
            "missing",
            (
                "abstract_head_direct_instance_rejected",
                "concrete_substitution_or_xsi_type_accepted",
            ),
        )
        assert all(
            stage.state == "not_applicable"
            for stage in row.stages
            if stage.stage != "validate"
        )


def test_abstract_validation_targets_are_exact_substitutions_or_legal_xsi_types() -> None:
    """Derived sibling types cannot masquerade as substitution-group members."""

    manifest = capability_manifest()
    xsd = normative_xsd_registry()
    excluded = {"excluded_choreography", "excluded_execution"}
    rows_by_id = {
        item.evidence.evidence_id: item
        for group in (manifest.global_elements, manifest.element_placements)
        for item in group
    }
    placement_ids = {
        item.evidence.evidence_id for item in manifest.element_placements
    }
    projection = normative_applicability_projection().abstract_validation_projection

    def derives_from(candidate: str, declared: str) -> bool:
        seen: set[str] = set()
        current: str | None = candidate
        while current and current in xsd.types and current not in seen:
            if current == declared:
                return True
            seen.add(current)
            current = xsd.types[current].base_type_qname
        return False

    for source_id, target_ids in projection.items():
        source = rows_by_id[source_id]
        for target_id in target_ids:
            if target_id.startswith("xsi-type:"):
                target_type = target_id.removeprefix("xsi-type:")
                assert source.declared_type_qname is not None
                assert target_type in xsd.types
                assert xsd.types[target_type].abstract is False
                assert derives_from(target_type, source.declared_type_qname)
                continue
            target = rows_by_id[target_id]
            assert target.classification not in excluded
            assert source.element_qname in xsd.substitution_chain(target.element_qname)
            if source_id in placement_ids:
                assert target in manifest.element_placements
                assert target.owner_type_qname == source.owner_type_qname
                assert target.source_schema == source.source_schema
                assert target.source_line == source.source_line

    diagram_head = clark("http://www.omg.org/spec/DD/20100524/DI", "DiagramElement")
    diagram_source = next(
        item for item in manifest.global_elements if item.element_qname == diagram_head
    )
    assert {
        rows_by_id[target_id].element_qname
        for target_id in projection[diagram_source.evidence.evidence_id]
    } == {
        clark("http://www.omg.org/spec/BPMN/20100524/DI", "BPMNEdge"),
        clark("http://www.omg.org/spec/BPMN/20100524/DI", "BPMNShape"),
    }

    event_head = clark(BPMN_MODEL_NS, "eventDefinition")
    definitions_type = clark(BPMN_MODEL_NS, "tDefinitions")
    event_source = next(
        item
        for item in manifest.element_placements
        if item.element_qname == event_head and item.owner_type_qname == definitions_type
    )
    assert {
        rows_by_id[target_id].element_qname
        for target_id in projection[event_source.evidence.evidence_id]
    } == {
        clark(BPMN_MODEL_NS, local_name)
        for local_name in (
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
    }


def test_immutable_baseline_and_normative_projection_are_cached() -> None:
    assert capability_evidence_registry() is capability_evidence_registry()
    assert normative_applicability_projection() is normative_applicability_projection()


def test_baseline_closes_only_machine_verifiable_normative_na_rows() -> None:
    registry = capability_evidence_registry()

    assert registry.registry_sha256 == "9791f3c200a733a6d4620c2f865f34ebdf0fc3e96cef6fdb082723b8050594dc"
    assert registry.counts() == {
        "manifest_rows": 2_374,
        "target_excluded_rows": 251,
        "in_scope_rows": 2_123,
        "normative_not_applicable_rows": 274,
        "evidence_required_rows": 1_849,
        "complete_evidence_rows": 0,
        "residual_gap_rows": 1_849,
    }
    assert registry.stage_counts() == {
        "author": {"proven": 0, "missing": 1_793, "not_applicable": 330},
        "persist": {"proven": 0, "missing": 1_793, "not_applicable": 330},
        "export": {"proven": 0, "missing": 1_793, "not_applicable": 330},
        "import": {"proven": 0, "missing": 1_793, "not_applicable": 330},
        "validate": {"proven": 0, "missing": 1_849, "not_applicable": 274},
        "di": {"proven": 0, "missing": 440, "not_applicable": 1_683},
    }
    n_a_rows = [
        item for item in registry.rows
        if item.classification not in {"excluded_choreography", "excluded_execution"}
        and not item.normatively_applicable
    ]
    assert len(n_a_rows) == 274
    assert all(item.complete for item in n_a_rows)
    assert all(
        result.state == "not_applicable" and result.justification_code
        for item in n_a_rows
        for result in item.stages
    )
    assert registry.conformance_ready is False


def test_residuals_keep_opaque_semantics_native_canvas_and_di_distinct() -> None:
    registry = capability_evidence_registry()

    assert registry.residual_counts_by_classification_and_stage() == {
        "infrastructure": {
            "complete_rows": 0,
            "missing_author": 331,
            "missing_di": 4,
            "missing_export": 331,
            "missing_import": 331,
            "missing_persist": 331,
            "missing_validate": 377,
            "rows": 377,
        },
        "lossless_semantic_only": {
            "complete_rows": 0,
                "missing_author": 827,
            "missing_di": 113,
                "missing_export": 827,
                "missing_import": 827,
                "missing_persist": 827,
            "missing_validate": 831,
            "rows": 831,
        },
        "native_visual": {
            "complete_rows": 0,
                "missing_author": 635,
                "missing_di": 323,
                "missing_export": 635,
                "missing_import": 635,
                "missing_persist": 635,
            "missing_validate": 641,
            "rows": 641,
        },
    }
    assert Counter(
        item.classification
        for item in registry.rows
        if item.normatively_applicable
        and item.classification not in {"excluded_choreography", "excluded_execution"}
    ) == {
        "infrastructure": 377,
        "lossless_semantic_only": 831,
        "native_visual": 641,
    }


def test_fully_populated_fabricated_receipts_have_no_public_ingestion_path() -> None:
    fabricated_receipts = ({
        "evidence_id": "bpmn-2.0.2-capability-forged",
        "stage": "author",
        "runner_id": "costruct.bpmn.native-fixture-pipeline.v1",
        "all_facets_passed": True,
        "input_sha256": "1" * 64,
        "output_sha256": "1" * 64,
    },)

    with pytest.raises(TypeError):
        capability_evidence_registry(fabricated_receipts)  # type: ignore[call-arg]


def test_native_dc_point_coordinates_require_owner_ordinal_and_di_evidence() -> None:
    registry = capability_evidence_registry()
    rows = {
        row.subject_qname: row
        for row in registry.rows
        if row.owner_type_qname == clark(OMG_DC_NS, "Point")
        and row.row_kind == "attribute_placement"
    }

    assert registry.audit_findings == ()
    assert set(rows) == {"x", "y"}
    for row in rows.values():
        assert row.addressability == "owner_semantic_key_and_ordinal"
        assert row.normatively_applicable is True
        assert {stage.stage for stage in row.stages if stage.state == "missing"} == {
            "author", "persist", "export", "import", "validate", "di",
        }
        assert all(
            "bpmn_edge_semantic_key_and_waypoint_ordinal_bound"
            in stage.required_facets
            for stage in row.stages
        )
    assert registry.conformance_ready is False


def test_public_conformance_activates_only_approved_rows_without_claiming_ready(
    monkeypatch,
) -> None:
    registry = builtin.builtin_coverage_registry()
    monkeypatch.setattr(
        builtin,
        "_PUBLIC_ACTIVATION_AUDIT_APPROVAL",
        (
            registry.registry_sha256,
            registry.execution_dependency_closure_sha256,
            registry.self_verifier_projection_sha256,
        ),
    )
    builtin.clear_activated_builtin_coverage_status_cache()
    status = process_modeling_conformance_status()
    evidence = status["executable_evidence"]

    assert status["ready"] is False
    assert status["formal_conformance_claimed"] is False
    assert status["gap_evidence_count"] == 2_123
    assert status["residual_executable_evidence_count"] == 1_827
    assert "bpmn_capability_evidence_incomplete" in status["gap_codes"]
    assert "bpmn_executable_capability_evidence_incomplete" in status["gap_codes"]
    assert evidence["runtime_receipts_accepted"] is False
    assert evidence["ready"] is False
    assert evidence["counts"]["complete_evidence_rows"] == 22
    assert evidence["counts"]["residual_gap_rows"] == 1_827
    activation = evidence["builtin_coverage_activation"]
    assert activation["state"] == "active"
    assert activation["activated_evidence_count"] == 22
    assert len(activation["activated_evidence_ids"]) == 22
    assert activation["provenance"]["zero_input"] is True
    assert activation["provenance"][
        "database_or_network_runner_executed_at_runtime"
    ] is False
    assert evidence["counts"]["normative_not_applicable_rows"] == 274
    builtin.clear_activated_builtin_coverage_status_cache()
