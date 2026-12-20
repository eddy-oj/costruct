from __future__ import annotations

"""Diagnostic-only census for the concrete Activity data-association lane.

This script deliberately lives outside ``app.bpmn`` so preparing the next
evidence runner cannot change the independently approved built-in coverage
fingerprints.  It never issues receipts and never changes the public
conformance ledger.  A successful census is only a prerequisite for a later,
registry-owned persistence/import/export/validation/DI runner.
"""

import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from typing import Iterable, Mapping

from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_fixture_emitter import emit_exact_schema_fixture
from app.bpmn.capability_fixture_probe import _probe_exact_fixture
from app.bpmn.capability_fixture_synthesis import (
    PositiveTokenBlueprint,
    SchemaAncestorStep,
    SchemaFixtureSynthesisPlan,
    minimal_owner_paths,
)
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.normative_codec import (
    normative_graph_equivalent,
    parse_bpmn_normative_document,
    serialize_bpmn_normative_document,
)
from app.bpmn.semantic_rules import (
    SEMANTIC_RULE_REGISTRY_SHA256,
    embedded_subprocess_direct_io_rule,
)
from app.bpmn.xml_validation import validate_bpmn_xml
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark, normative_xsd_registry


DIAGNOSTIC_SEMANTICS = (
    "activity_data_association_delta_non_gating_not_capability_evidence_v1"
)

CONCRETE_ACTIVITY_TYPE_LOCAL_NAMES = (
    "tAdHocSubProcess",
    "tBusinessRuleTask",
    "tCallActivity",
    "tManualTask",
    "tReceiveTask",
    "tScriptTask",
    "tSendTask",
    "tServiceTask",
    "tSubProcess",
    "tTask",
    "tTransaction",
    "tUserTask",
)
ACTIVITY_PLACEMENT_LOCAL_NAMES = (
    "ioSpecification",
    "property",
    "dataInputAssociation",
    "dataOutputAssociation",
)

# This is the exact target set for the batch.  Nested Input/Output/Set rows,
# association IDs/IDREFs, global declarations, and BPMNDI/DC/DI rows are proof
# artifacts.  They are not silently credited as extra target rows.
EXPECTED_TARGET_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-15401a9c23a9c5310c3e",
    "bpmn-2.0.2-capability-17f4a45e365e8a58b2f9",
    "bpmn-2.0.2-capability-1880cdae1dc07e80cfdd",
    "bpmn-2.0.2-capability-1df70b576541cbd15569",
    "bpmn-2.0.2-capability-207fbf665cf5fead6015",
    "bpmn-2.0.2-capability-2462a1b1940db15e6dd2",
    "bpmn-2.0.2-capability-283ba154ef4be9d387d7",
    "bpmn-2.0.2-capability-29165e0a167ab86cb671",
    "bpmn-2.0.2-capability-2ba7eb22c34e2449b6a6",
    "bpmn-2.0.2-capability-2efc8af02e8e76bbf251",
    "bpmn-2.0.2-capability-35c7e7d6f7aa21fcbbc7",
    "bpmn-2.0.2-capability-3be68b778f834a2f4189",
    "bpmn-2.0.2-capability-3e219923c0e773131036",
    "bpmn-2.0.2-capability-443e66f1a8c33efa6038",
    "bpmn-2.0.2-capability-4c5a22415384cbc874e7",
    "bpmn-2.0.2-capability-4cd4aefc0a87e52c6aed",
    "bpmn-2.0.2-capability-53e6d8030918f5d583a2",
    "bpmn-2.0.2-capability-54008cf3c43867024303",
    "bpmn-2.0.2-capability-60258ba9026c04967b16",
    "bpmn-2.0.2-capability-6398eb3db389880579a0",
    "bpmn-2.0.2-capability-657eb709ec0165781e02",
    "bpmn-2.0.2-capability-6be3fd5e8dc7a3bd2e42",
    "bpmn-2.0.2-capability-70e0eae7957d30b6e518",
    "bpmn-2.0.2-capability-7462dbb875ed0b8b2404",
    "bpmn-2.0.2-capability-797322f0927ef801a9d7",
    "bpmn-2.0.2-capability-7b2b3115d31ef6825107",
    "bpmn-2.0.2-capability-87847aa22b614079b2d6",
    "bpmn-2.0.2-capability-8b87d0e5831fe31c40df",
    "bpmn-2.0.2-capability-90e84ec68daf9d7fff78",
    "bpmn-2.0.2-capability-96d9b936e66ef140d676",
    "bpmn-2.0.2-capability-9fddefee8748c9bda96f",
    "bpmn-2.0.2-capability-afedb594994bb8403659",
    "bpmn-2.0.2-capability-bcae485e2cec21354503",
    "bpmn-2.0.2-capability-c0a09341d4aaf96fe171",
    "bpmn-2.0.2-capability-c3f9eda672e55fdd6edb",
    "bpmn-2.0.2-capability-c431cc4b90521edfe085",
    "bpmn-2.0.2-capability-c53666af91b4ec5df21e",
    "bpmn-2.0.2-capability-c54b1f0ece88b919fa1d",
    "bpmn-2.0.2-capability-c697b32cd77a3cf53dba",
    "bpmn-2.0.2-capability-d15435a210a9fbc983a6",
    "bpmn-2.0.2-capability-d3c823e8687e9e53194c",
    "bpmn-2.0.2-capability-dc1d0c0b2d3d3cc2e738",
    "bpmn-2.0.2-capability-ddeec8ce86dc9300ade2",
    "bpmn-2.0.2-capability-df1d77158f7aa98d8890",
    "bpmn-2.0.2-capability-dfaadd42641c5b19cf6a",
    "bpmn-2.0.2-capability-e2bc3996e8439063bc64",
    "bpmn-2.0.2-capability-e70854f8935287337959",
    "bpmn-2.0.2-capability-f7cc2f6cf0b63a4cabae",
)
EXPECTED_TARGET_SET_SHA256 = (
    "7b93f3d8987b7bb53c6d4ce198895221b32ae3dd391a7ffa8754d44ba9b5366d"
)
EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-207fbf665cf5fead6015",
    "bpmn-2.0.2-capability-2462a1b1940db15e6dd2",
    "bpmn-2.0.2-capability-29165e0a167ab86cb671",
    "bpmn-2.0.2-capability-60258ba9026c04967b16",
    "bpmn-2.0.2-capability-8b87d0e5831fe31c40df",
    "bpmn-2.0.2-capability-9fddefee8748c9bda96f",
    "bpmn-2.0.2-capability-c3f9eda672e55fdd6edb",
    "bpmn-2.0.2-capability-c53666af91b4ec5df21e",
    "bpmn-2.0.2-capability-ddeec8ce86dc9300ade2",
)
EXPECTED_POSITIVE_EVIDENCE_IDS = tuple(
    evidence_id
    for evidence_id in EXPECTED_TARGET_EVIDENCE_IDS
    if evidence_id not in EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS
)
EXPECTED_POSITIVE_SET_SHA256 = (
    "3a6fbc02aed86297faadeeba695d68b36f018eb12d6d8d67125c1ef36deb7b58"
)
EXPECTED_SEMANTIC_PROHIBITION_SET_SHA256 = (
    "151e82412d0d9c9e6879cfe0e6daa4ec2a1c543828a34f43c417bebd4f59aba1"
)


# Facets in addition to the exact registry row/stage facets.  These bind each
# target occurrence to the richer supporting graph without claiming those
# supporting rows themselves.
RUNNER_STAGE_FACETS: Mapping[str, tuple[str, ...]] = {
    "author": (
        "server_authoritative_owner_particle_placement_resolved",
        "public_checksum_bound_normative_occurrence_operation",
        "public_typed_data_association_projection_where_visual",
    ),
    "persist": (
        "atomic_definition_board_and_version_commit",
        "current_and_immutable_version_normative_graph_equal",
        "semantic_only_mutation_preserves_canvas_rows_exact",
    ),
    "export": (
        "current_and_version_canonical_standard_xml_emitted",
        "canonical_expanded_occurrence_identity_equal",
    ),
    "import": (
        "sidecar_free_extension_free_standard_xml_preview_and_commit",
        "current_and_version_export_reimport_equal",
        "fresh_reimport_occurrence_keys_are_usable",
    ),
    "validate": (
        "minimal_positive_fixture_accepted",
        "exact_owner_particle_negative_rejected",
        "event_owned_rows_remain_disjoint_and_residual",
        "call_activity_called_element_residual_is_explicit",
    ),
    "di": (
        "one_bpmn_edge_per_data_association_semantic_id",
        "real_owned_io_node_and_external_endpoint_exact",
        "semantic_io_owner_exact_and_canvas_scope_matches_owner",
        "bpmn_edge_reference_and_orthogonal_route_exact",
    ),
}

SEMANTIC_PROHIBITION_FACETS = (
    "exact_forbidden_child_occurrence_bound",
    "concrete_and_xsi_type_owner_forms_rejected",
    "shared_normative_rule_id_bound",
)

OCCURRENCE_BINDING_CONTRACT: Mapping[str, tuple[str, ...]] = {
    "ioSpecification": (
        "exact_concrete_activity_owner_occurrence_key",
        "checksum_bound_io_specification_particle",
        "minimal_required_input_set_and_output_set",
    ),
    "property": (
        "exact_concrete_activity_owner_occurrence_key",
        "checksum_bound_property_particle_and_ordinal",
        "property_xml_id",
    ),
    "dataInputAssociation": (
        "exact_concrete_activity_type_and_semantic_key",
        "association_direction_and_semantic_xml_id",
        "single_local_document_source_ref_and_target_ref",
        "external_to_activity_scope_and_owned_data_input_target",
        "activity_item_key_equals_owned_data_input_key",
        "owned_data_input_io_owner_key_equals_activity_key",
        "di_edge_xml_id_bpmn_element_and_waypoint_ordinals",
    ),
    "dataOutputAssociation": (
        "exact_concrete_activity_type_and_semantic_key",
        "association_direction_and_semantic_xml_id",
        "single_local_document_source_ref_and_target_ref",
        "owned_data_output_source_and_external_to_activity_scope",
        "activity_item_key_equals_owned_data_output_key",
        "owned_data_output_io_owner_key_equals_activity_key",
        "di_edge_xml_id_bpmn_element_and_waypoint_ordinals",
    ),
}

NEGATIVE_TEST_CASES: Mapping[str, tuple[str, ...]] = {
    "all_target_rows": (
        "exact_inherited_placement_under_wrong_owner_rejected",
        "duplicate_semantic_or_di_xml_id_rejected",
        "malformed_ncname_rejected",
        "event_owner_evidence_ids_remain_outside_target_set",
    ),
    "ioSpecification": (
        "duplicate_activity_io_specification_rejected",
        "missing_required_input_set_rejected",
        "missing_required_output_set_rejected",
        "io_specification_child_order_violation_rejected",
        "unresolved_or_wrong_kind_set_idref_rejected",
        "primary_set_reference_resolves_within_same_io_specification",
    ),
    "property": (
        "property_wrong_activity_owner_rejected",
        "property_item_subject_qname_unresolved_or_invalid_rejected",
        "property_graph_token_loss_detected",
    ),
    "dataInputAssociation": (
        "missing_or_duplicate_target_ref_rejected",
        "unresolved_source_or_target_ref_rejected",
        "target_not_activity_owned_data_input_rejected",
        "cross_activity_data_input_target_rejected",
        "input_output_direction_swap_rejected",
    ),
    "dataOutputAssociation": (
        "missing_or_duplicate_target_ref_rejected",
        "unresolved_source_or_target_ref_rejected",
        "source_not_activity_owned_data_output_rejected",
        "cross_activity_data_output_source_rejected",
        "input_output_direction_swap_rejected",
    ),
    "di": (
        "missing_duplicate_or_wrong_bpmn_edge_reference_rejected",
        "fewer_than_two_or_nonfinite_waypoints_rejected",
        "nonorthogonal_unanchored_intersecting_route_rejected",
    ),
    "semantic_prohibition": SEMANTIC_PROHIBITION_FACETS,
}


def _sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


RUNNER_FACET_CONTRACT_SHA256 = _sha256(RUNNER_STAGE_FACETS)
OCCURRENCE_BINDING_CONTRACT_SHA256 = _sha256(OCCURRENCE_BINDING_CONTRACT)
NEGATIVE_TEST_CONTRACT_SHA256 = _sha256(NEGATIVE_TEST_CASES)
EVIDENCE_LANE_CONTRACT_SHA256 = _sha256({
    "target_set_sha256": EXPECTED_TARGET_SET_SHA256,
    "positive_set_sha256": EXPECTED_POSITIVE_SET_SHA256,
    "semantic_prohibition_set_sha256": (
        EXPECTED_SEMANTIC_PROHIBITION_SET_SHA256
    ),
    "semantic_rule_registry_sha256": SEMANTIC_RULE_REGISTRY_SHA256,
    "runner_facet_contract_sha256": RUNNER_FACET_CONTRACT_SHA256,
    "occurrence_binding_contract_sha256": OCCURRENCE_BINDING_CONTRACT_SHA256,
    "negative_test_contract_sha256": NEGATIVE_TEST_CONTRACT_SHA256,
})


def _target_category(owner_type_qname: str, element_qname: str) -> str:
    return element_qname.rsplit("}", 1)[-1]


def exact_target_rows() -> tuple[object, ...]:
    """Return the exact 12-by-4 manifest slice, rejecting selector drift."""

    owner_qnames = {
        clark(BPMN_MODEL_NS, name)
        for name in CONCRETE_ACTIVITY_TYPE_LOCAL_NAMES
    }
    element_qnames = {
        clark(BPMN_MODEL_NS, name)
        for name in ACTIVITY_PLACEMENT_LOCAL_NAMES
    }
    rows = tuple(sorted(
        (
            item
            for item in capability_manifest().element_placements
            if item.owner_type_qname in owner_qnames
            and item.element_qname in element_qnames
        ),
        key=lambda item: item.evidence.evidence_id,
    ))
    ids = tuple(item.evidence.evidence_id for item in rows)
    if ids != EXPECTED_TARGET_EVIDENCE_IDS:
        missing = tuple(sorted(set(EXPECTED_TARGET_EVIDENCE_IDS) - set(ids)))
        unexpected = tuple(sorted(set(ids) - set(EXPECTED_TARGET_EVIDENCE_IDS)))
        raise AssertionError(
            "Concrete Activity data-association target-set drift: "
            f"missing={missing!r}, unexpected={unexpected!r}"
        )
    if _sha256(ids) != EXPECTED_TARGET_SET_SHA256:
        raise AssertionError("Concrete Activity target-set fingerprint drift")
    return rows


def _assert_schema_scope(rows: Iterable[object]) -> None:
    registry = normative_xsd_registry()
    activity_type = clark(BPMN_MODEL_NS, "tActivity")
    event_markers = ("Event", "Catch", "Throw", "ImplicitThrow")
    owner_qnames = {
        str(getattr(item, "owner_type_qname")) for item in rows
    }
    assert len(owner_qnames) == 12
    for owner_qname in owner_qnames:
        definition = registry.types[owner_qname]
        assert definition.abstract is False
        assert not any(marker in owner_qname for marker in event_markers)
        lineage = {owner_qname}
        cursor = definition
        while cursor.base_type_qname in registry.types:
            cursor = registry.types[cursor.base_type_qname]
            lineage.add(cursor.qname)
        assert activity_type in lineage


def _semantic_prohibition_xml_variants(item: object) -> tuple[str, str]:
    owner_type = str(getattr(item, "owner_type_qname")).rsplit("}", 1)[-1]
    child = str(getattr(item, "element_qname")).rsplit("}", 1)[-1]
    owner_element = {
        "tAdHocSubProcess": "adHocSubProcess",
        "tSubProcess": "subProcess",
        "tTransaction": "transaction",
    }[owner_type]
    child_xml = {
        "ioSpecification": (
            '<bpmn:ioSpecification id="Target">'
            '<bpmn:inputSet id="InputSet"/>'
            '<bpmn:outputSet id="OutputSet"/>'
            '</bpmn:ioSpecification>'
        ),
        "dataInputAssociation": (
            '<bpmn:dataInputAssociation id="Target">'
            '<bpmn:sourceRef>ExternalA</bpmn:sourceRef>'
            '<bpmn:targetRef>ExternalB</bpmn:targetRef>'
            '</bpmn:dataInputAssociation>'
        ),
        "dataOutputAssociation": (
            '<bpmn:dataOutputAssociation id="Target">'
            '<bpmn:sourceRef>ExternalA</bpmn:sourceRef>'
            '<bpmn:targetRef>ExternalB</bpmn:targetRef>'
            '</bpmn:dataOutputAssociation>'
        ),
    }[child]
    prefix = (
        f'<bpmn:definitions xmlns:bpmn="{BPMN_MODEL_NS}" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'targetNamespace="urn:costruct:evidence:semantic-prohibition">'
        '<bpmn:process id="Process">'
        '<bpmn:property id="ExternalA"/>'
        '<bpmn:property id="ExternalB"/>'
    )
    suffix = '</bpmn:process></bpmn:definitions>'
    concrete = (
        prefix
        + f'<bpmn:{owner_element} id="Owner">{child_xml}'
        + f'</bpmn:{owner_element}>'
        + suffix
    )
    abstract_typed = (
        prefix
        + f'<bpmn:flowElement id="Owner" xsi:type="bpmn:{owner_type}">'
        + child_xml
        + '</bpmn:flowElement>'
        + suffix
    )
    return concrete, abstract_typed


def _semantic_prohibition_payload(item: object) -> dict[str, object]:
    rule = embedded_subprocess_direct_io_rule()
    variants = _semantic_prohibition_xml_variants(item)
    variant_results: list[dict[str, object]] = []
    for source_xml in variants:
        source = parse_bpmn_normative_document(source_xml)
        serialized = serialize_bpmn_normative_document(source)
        reparsed = parse_bpmn_normative_document(serialized)
        equivalent = normative_graph_equivalent(source, reparsed)
        validation = validate_bpmn_xml(
            source_xml,
            normative_authority=True,
        )
        findings = [
            finding
            for finding in validation.report.findings
            if finding.code == "xml_embedded_subprocess_direct_io_forbidden"
        ]
        exact = (
            equivalent
            and len(findings) == 1
            and findings[0].element_refs == ["xml:Target", "xml:Owner"]
            and findings[0].data.get("normative_rule_id") == rule.rule_id
            and "normative_xsd_validation_failed" not in {
                finding.code for finding in validation.report.findings
            }
        )
        variant_results.append({
            "source_sha256": hashlib.sha256(source_xml.encode()).hexdigest(),
            "normative_graph_roundtrip_equal": equivalent,
            "shared_rule_finding_exact": exact,
            "finding_refs": (
                tuple(findings[0].element_refs) if len(findings) == 1 else ()
            ),
            "normative_rule_id": (
                findings[0].data.get("normative_rule_id")
                if len(findings) == 1 else None
            ),
        })
    passed = all(
        result["normative_graph_roundtrip_equal"]
        and result["shared_rule_finding_exact"]
        for result in variant_results
    )
    return {
        "emission_state": "xsd_valid_semantic_prohibition_bound",
        "emission_sha256_variants": tuple(
            result["source_sha256"] for result in variant_results
        ),
        "occurrence_facets": SEMANTIC_PROHIBITION_FACETS,
        "probe_state": (
            "semantic_prohibition_exact_validation_passed"
            if passed else "semantic_prohibition_validation_failed"
        ),
        "probe_sha256": _sha256(variant_results),
        "probe_blocker_codes": (
            () if passed else ("semantic_prohibition_proof_incomplete",)
        ),
        "exact_token_equivalence_by_variant": tuple(
            bool(result["normative_graph_roundtrip_equal"])
            for result in variant_results
        ),
        "semantic_prohibition_variant_results": tuple(variant_results),
    }


def _row_payload(
    item: object,
    plan: SchemaFixtureSynthesisPlan | None,
    evidence_row: object,
) -> dict[str, object]:
    owner = str(getattr(item, "owner_type_qname"))
    subject = str(getattr(item, "element_qname"))
    payload: dict[str, object] = {
        "evidence_id": item.evidence.evidence_id,
        "owner_type_qname": owner,
        "element_qname": subject,
        "category": _target_category(owner, subject),
        "classification": item.classification,
        "addressability": item.evidence.addressability,
        "plan_disposition": plan.disposition if plan else None,
        "plan_blocker_codes": (
            plan.addressability_blocker_codes if plan else ()
        ),
        "emission_state": "not_emitted",
        "emission_sha256_variants": (),
        "occurrence_facets": (),
        "probe_state": "not_probed",
        "probe_sha256": None,
        "probe_blocker_codes": (),
        "exact_token_equivalence_by_variant": (),
    }
    if str(getattr(evidence_row, "normative_justification_code", "")).startswith(
        "semantic_prohibition:"
    ):
        payload.update(_semantic_prohibition_payload(item))
        return payload
    if plan is None or plan.disposition != "addressable_schema_probe_candidate":
        return payload
    emission = emit_exact_schema_fixture(plan)
    payload.update({
        "emission_state": emission.state,
        "emission_sha256_variants": emission.source_sha256_variants,
        "occurrence_facets": emission.target_occurrence_facets,
        "emission_blocker_codes": emission.blocker_codes,
    })
    if emission.state != "xsd_valid_target_bound":
        return payload
    probe = _probe_exact_fixture(
        emission.evidence_id,
        emission.row_kind,
        emission.source_xml_variants,
    )
    payload.update({
        "probe_state": probe.state,
        "probe_sha256": probe.probe_sha256,
        "probe_blocker_codes": probe.blocker_codes,
        "exact_token_equivalence_by_variant": (
            probe.exact_token_equivalence_by_variant
        ),
    })
    return payload


def _exact_delta_plan(item: object, evidence_row: object) -> SchemaFixtureSynthesisPlan:
    """Build this lane's plan without consulting built-in coverage pins.

    The approved built-in registry intentionally fails closed while production
    sources move.  A delta probe still needs to run during that interval, so it
    derives only these 48 concrete element-placement plans directly from the
    current pinned XSD/manifest/evidence registry.  The result remains
    diagnostic and cannot enter the public coverage registry.
    """

    owner_type = str(getattr(item, "owner_type_qname"))
    element_qname = str(getattr(item, "element_qname"))
    placement = next(
        candidate
        for candidate in normative_xsd_registry().effective_element_placements(
            owner_type
        )
        if candidate.element_qname == element_qname
        and candidate.compositor_path == getattr(item, "compositor_path")
    )
    addressability = str(item.evidence.addressability)
    disposition = {
        "semantic_key": "addressable_schema_probe_candidate",
        "owner_semantic_key_and_ordinal": "addressable_schema_probe_candidate",
        "normative_occurrence_key": "addressable_schema_probe_candidate",
        "generated_without_semantic_anchor": (
            "blocked_generated_without_semantic_anchor"
        ),
        "schema_only": "blocked_schema_only_codec",
        "infrastructure_only": "blocked_infrastructure_only",
    }[addressability]
    blocker_codes = {
        "semantic_key": (),
        "owner_semantic_key_and_ordinal": (),
        "normative_occurrence_key": (),
        "generated_without_semantic_anchor": (
            "missing_independent_generated_binding_anchor",
        ),
        "schema_only": ("missing_lossless_import_codec_addressability",),
        "infrastructure_only": (
            "missing_independently_addressable_infrastructure_anchor",
        ),
    }[addressability]
    negative_codes = ["exact_element_wrong_owner_rejected"]
    if str(getattr(item, "contextual_max_occurs")) != "unbounded":
        negative_codes.append("exact_maximum_cardinality_plus_one_rejected")
    if bool(getattr(item, "context_required")):
        negative_codes.append("exact_required_occurrence_omission_rejected")
    required_stages = {
        stage.stage
        for stage in evidence_row.stages
        if stage.state != "not_applicable"
    }
    requirements = [
        "exact_owner_particle_emission",
        "minimal_required_descendant_completion",
    ]
    if "di" in required_stages:
        requirements.append("semantic_to_di_fixture_derivation")
    requirements.extend((
        "public_database_version_export_import_reload_pipeline",
        "source_first_second_exact_token_value_equivalence",
    ))
    return SchemaFixtureSynthesisPlan(
        evidence_id=item.evidence.evidence_id,
        row_kind="element_placement",
        classification=item.classification,
        addressability=addressability,
        disposition=disposition,  # type: ignore[arg-type]
        owner_type_qname=owner_type,
        subject_qname=element_qname,
        ancestor_steps=minimal_owner_paths()[owner_type],
        target_element_step=SchemaAncestorStep(
            owner_type_qname=owner_type,
            element_qname=element_qname,
            declared_type_qname=placement.declared_type_qname,
            instance_type_qname=placement.declared_type_qname,
            compositor_path=placement.compositor_path,
            via_substitution=placement.via_substitution,
            xsi_type_qname=None,
        ),
        positive_token=PositiveTokenBlueprint(
            token_kind="element_placement",
            owner_type_qname=owner_type,
            subject_qname=element_qname,
            compositor_path=tuple(getattr(item, "compositor_path")),
            value_strategy=None,
            exact_branch_ids=(),
        ),
        negative_mutation_codes=tuple(negative_codes),
        synthesis_requirement_codes=tuple(requirements),
        addressability_blocker_codes=blocker_codes,
    )


def build_delta_census() -> dict[str, object]:
    """Run only the exact 48-row emission/preview delta, without receipts."""

    rows = exact_target_rows()
    _assert_schema_scope(rows)
    evidence = capability_evidence_registry()
    evidence_by_id = {item.evidence_id: item for item in evidence.rows}
    plans_by_id = {
        item.evidence.evidence_id: _exact_delta_plan(
            item,
            evidence_by_id[item.evidence.evidence_id],
        )
        for item in rows
        if item.evidence.evidence_id in EXPECTED_POSITIVE_EVIDENCE_IDS
    }
    plan_inventory_sha256 = _sha256(tuple(
        asdict(plans_by_id[evidence_id])
        for evidence_id in EXPECTED_POSITIVE_EVIDENCE_IDS
    ))
    row_payloads = tuple(
        _row_payload(
            item,
            plans_by_id.get(item.evidence.evidence_id),
            evidence_by_id[item.evidence.evidence_id],
        )
        for item in rows
    )
    categories = Counter(str(item["category"]) for item in row_payloads)
    dispositions = Counter(
        str(item["plan_disposition"]) for item in row_payloads
    )
    emission_states = Counter(
        str(item["emission_state"]) for item in row_payloads
    )
    probe_states = Counter(str(item["probe_state"]) for item in row_payloads)
    exact_roundtrip_ids = tuple(
        str(item["evidence_id"])
        for item in row_payloads
        if item["probe_state"] == "supported_exact_canonical_roundtrip"
        and all(item["exact_token_equivalence_by_variant"])
    )
    missing_positive_plan_ids = tuple(
        str(item["evidence_id"])
        for item in row_payloads
        if (
            item["evidence_id"] in EXPECTED_POSITIVE_EVIDENCE_IDS
            and item["plan_disposition"] is None
        )
    )
    non_residual_ids = tuple(
        evidence_id
        for evidence_id in EXPECTED_TARGET_EVIDENCE_IDS
        if (
            evidence_id not in evidence_by_id
            or evidence_by_id[evidence_id].complete
            or not evidence_by_id[evidence_id].normatively_applicable
        )
    )
    positive_payloads = tuple(
        item for item in row_payloads
        if item["evidence_id"] in EXPECTED_POSITIVE_EVIDENCE_IDS
    )
    prohibition_payloads = tuple(
        item for item in row_payloads
        if item["evidence_id"] in EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS
    )
    strict_preview_ready = (
        len(row_payloads) == 48
        and len(positive_payloads) == 39
        and len(prohibition_payloads) == 9
        and not missing_positive_plan_ids
        and not non_residual_ids
        and all(
            item["emission_state"] == "xsd_valid_target_bound"
            and item["probe_state"] == "supported_exact_canonical_roundtrip"
            and all(item["exact_token_equivalence_by_variant"])
            for item in positive_payloads
        )
        and all(
            item["emission_state"]
            == "xsd_valid_semantic_prohibition_bound"
            and item["probe_state"]
            == "semantic_prohibition_exact_validation_passed"
            and all(item["exact_token_equivalence_by_variant"])
            for item in prohibition_payloads
        )
        and exact_roundtrip_ids == EXPECTED_POSITIVE_EVIDENCE_IDS
    )
    census_payload = {
        "diagnostic_semantics": DIAGNOSTIC_SEMANTICS,
        "target_set_sha256": EXPECTED_TARGET_SET_SHA256,
        "positive_set_sha256": EXPECTED_POSITIVE_SET_SHA256,
        "semantic_prohibition_set_sha256": (
            EXPECTED_SEMANTIC_PROHIBITION_SET_SHA256
        ),
        "evidence_lane_contract_sha256": EVIDENCE_LANE_CONTRACT_SHA256,
        "manifest_sha256": capability_manifest().manifest_sha256,
        "evidence_registry_sha256": evidence.registry_sha256,
        "delta_plan_inventory_sha256": plan_inventory_sha256,
        "category_counts": dict(sorted(categories.items())),
        "plan_disposition_counts": dict(sorted(dispositions.items())),
        "emission_state_counts": dict(sorted(emission_states.items())),
        "probe_state_counts": dict(sorted(probe_states.items())),
        "exact_roundtrip_evidence_ids": exact_roundtrip_ids,
        "missing_positive_plan_evidence_ids": missing_positive_plan_ids,
        "non_residual_evidence_ids": non_residual_ids,
        "rows": row_payloads,
    }
    return {
        **census_payload,
        "target_count": len(row_payloads),
        "target_evidence_ids": EXPECTED_TARGET_EVIDENCE_IDS,
        "positive_evidence_ids": EXPECTED_POSITIVE_EVIDENCE_IDS,
        "semantic_prohibition_evidence_ids": (
            EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS
        ),
        "runner_facet_contract_sha256": RUNNER_FACET_CONTRACT_SHA256,
        "occurrence_binding_contract_sha256": (
            OCCURRENCE_BINDING_CONTRACT_SHA256
        ),
        "negative_test_contract_sha256": NEGATIVE_TEST_CONTRACT_SHA256,
        "strict_delta_preview_ready": strict_preview_ready,
        "author_stage_executed": False,
        "registry_owned_stage_runner_executed": False,
        "evidence_lane_ready": False,
        "capability_evidence_issued": False,
        "public_activation_requested": False,
        "census_sha256": _sha256(census_payload),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-exact-roundtrip",
        action="store_true",
        help=(
            "Exit 2 unless all 39 positive rows preview losslessly and all "
            "9 semantic-prohibition rows bind the shared rule exactly."
        ),
    )
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args(argv)
    census = build_delta_census()
    print(json.dumps(
        census,
        sort_keys=True,
        ensure_ascii=False,
        indent=2 if args.pretty else None,
        separators=None if args.pretty else (",", ":"),
    ))
    if args.require_exact_roundtrip and not census["strict_delta_preview_ready"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
