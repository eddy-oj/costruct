from __future__ import annotations

from collections import Counter

from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark, normative_xsd_registry
from scripts import probe_bpmn_activity_data_association_delta as lane


def test_activity_data_association_target_set_is_exact_concrete_12_by_4() -> None:
    rows = lane.exact_target_rows()

    assert len(rows) == 48
    assert tuple(item.evidence.evidence_id for item in rows) == (
        lane.EXPECTED_TARGET_EVIDENCE_IDS
    )
    assert lane._sha256(lane.EXPECTED_TARGET_EVIDENCE_IDS) == (
        lane.EXPECTED_TARGET_SET_SHA256
    )
    assert Counter(
        item.element_qname.rsplit("}", 1)[-1] for item in rows
    ) == {
        "ioSpecification": 12,
        "property": 12,
        "dataInputAssociation": 12,
        "dataOutputAssociation": 12,
    }
    assert {
        item.owner_type_qname.rsplit("}", 1)[-1] for item in rows
    } == set(lane.CONCRETE_ACTIVITY_TYPE_LOCAL_NAMES)
    assert all(
        item.compositor_path[0]
        == f"inherited[{clark(BPMN_MODEL_NS, 'tActivity')}]"
        for item in rows
    )

    registry = normative_xsd_registry()
    assert registry.types[clark(BPMN_MODEL_NS, "tActivity")].abstract is True
    assert all(
        not registry.types[item.owner_type_qname].abstract for item in rows
    )
    assert not any(
        marker in item.owner_type_qname
        for item in rows
        for marker in ("Event", "Catch", "Throw", "ImplicitThrow", "GlobalTask")
    )


def test_nested_io_reference_id_and_di_rows_are_artifacts_not_targets() -> None:
    target_ids = set(lane.EXPECTED_TARGET_EVIDENCE_IDS)
    manifest = capability_manifest()
    artifact_ids: set[str] = set()
    nested_owner_types = {
        clark(BPMN_MODEL_NS, "tInputOutputSpecification"),
        clark(BPMN_MODEL_NS, "tDataInputAssociation"),
        clark(BPMN_MODEL_NS, "tDataOutputAssociation"),
    }
    nested_elements = {
        clark(BPMN_MODEL_NS, "dataInput"),
        clark(BPMN_MODEL_NS, "dataOutput"),
        clark(BPMN_MODEL_NS, "inputSet"),
        clark(BPMN_MODEL_NS, "outputSet"),
        clark(BPMN_MODEL_NS, "sourceRef"),
        clark(BPMN_MODEL_NS, "targetRef"),
    }
    artifact_ids.update(
        item.evidence.evidence_id
        for item in manifest.element_placements
        if item.owner_type_qname in nested_owner_types
        and item.element_qname in nested_elements
    )
    artifact_ids.update(
        item.evidence.evidence_id
        for item in manifest.attribute_placements
        if item.owner_type_qname in nested_owner_types
        and item.attribute_qname == "id"
    )
    artifact_ids.update(
        item.evidence.evidence_id
        for item in manifest.global_elements
        if item.element_qname in {
            clark(BPMN_MODEL_NS, "dataInputAssociation"),
            clark(BPMN_MODEL_NS, "dataOutputAssociation"),
        }
    )

    assert len(artifact_ids) == 13
    assert target_ids.isdisjoint(artifact_ids)


def test_lane_contract_binds_all_six_stages_and_row_specific_negatives() -> None:
    assert lane.RUNNER_FACET_CONTRACT_SHA256 == (
        "ac963a953ca8eb2c9c347242d39b62f58df9b097ad6592a98ce65993f170663a"
    )
    assert lane.OCCURRENCE_BINDING_CONTRACT_SHA256 == (
        "303e45f401c35bd242794a0d2fe93b2583f9996744df7eb740606be4b56364a7"
    )
    assert lane.NEGATIVE_TEST_CONTRACT_SHA256 == (
        "9697d3d5026bceeece020fd959e39ab78fdff15a8c8deec08af013dd96f809b9"
    )
    assert lane.EVIDENCE_LANE_CONTRACT_SHA256 == (
        "c0e91debddc9058afc4799569b2a249a2dab459c7201827002a6a740cf6e3ab1"
    )
    assert set(lane.RUNNER_STAGE_FACETS) == {
        "author", "persist", "export", "import", "validate", "di",
    }
    assert set(lane.OCCURRENCE_BINDING_CONTRACT) == set(
        lane.ACTIVITY_PLACEMENT_LOCAL_NAMES
    )
    assert {
        "all_target_rows",
        "ioSpecification",
        "property",
        "dataInputAssociation",
        "dataOutputAssociation",
        "di",
        "semantic_prohibition",
    } == set(lane.NEGATIVE_TEST_CASES)
    assert "sidecar_free_extension_free_standard_xml_preview_and_commit" in (
        lane.RUNNER_STAGE_FACETS["import"]
    )
    assert "public_checksum_bound_normative_occurrence_operation" in (
        lane.RUNNER_STAGE_FACETS["author"]
    )
    assert "event_owner_evidence_ids_remain_outside_target_set" in (
        lane.NEGATIVE_TEST_CASES["all_target_rows"]
    )
    assert "activity_item_key_equals_owned_data_input_key" in (
        lane.OCCURRENCE_BINDING_CONTRACT["dataInputAssociation"]
    )
    assert "activity_item_key_equals_owned_data_output_key" in (
        lane.OCCURRENCE_BINDING_CONTRACT["dataOutputAssociation"]
    )
    assert "minimal_required_input_set_and_output_set" in (
        lane.OCCURRENCE_BINDING_CONTRACT["ioSpecification"]
    )

    evidence = {
        item.evidence_id: item for item in capability_evidence_registry().rows
    }
    target_rows = lane.exact_target_rows()
    assert lane._sha256(lane.EXPECTED_POSITIVE_EVIDENCE_IDS) == (
        lane.EXPECTED_POSITIVE_SET_SHA256
    )
    assert lane._sha256(lane.EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS) == (
        lane.EXPECTED_SEMANTIC_PROHIBITION_SET_SHA256
    )
    assert len(lane.EXPECTED_POSITIVE_EVIDENCE_IDS) == 39
    assert len(lane.EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS) == 9
    for row in target_rows:
        exact = evidence[row.evidence.evidence_id]
        assert exact.complete is False
        required = {
            stage.stage
            for stage in exact.stages
            if stage.state != "not_applicable"
        }
        if row.evidence.evidence_id in (
            lane.EXPECTED_SEMANTIC_PROHIBITION_EVIDENCE_IDS
        ):
            assert required == {"validate"}
            assert exact.normative_justification_code == (
                "semantic_prohibition:"
                "omg-bpmn-2.0.2-10.3.1-embedded-subprocess-direct-io"
            )
            continue
        if row.element_qname in {
            clark(BPMN_MODEL_NS, "dataInputAssociation"),
            clark(BPMN_MODEL_NS, "dataOutputAssociation"),
        }:
            assert required == {
                "author", "persist", "export", "import", "validate", "di",
            }
        else:
            assert required == {
                "author", "persist", "export", "import", "validate",
            }

    positive_semantic_only = [
        row for row in target_rows
        if row.evidence.evidence_id in lane.EXPECTED_POSITIVE_EVIDENCE_IDS
        and row.element_qname in {
            clark(BPMN_MODEL_NS, "ioSpecification"),
            clark(BPMN_MODEL_NS, "property"),
        }
    ]
    assert len(positive_semantic_only) == 21
    assert all(
        row.evidence.addressability == "normative_occurrence_key"
        for row in positive_semantic_only
    )


def test_event_owned_rows_remain_disjoint_instead_of_being_rejected() -> None:
    target_ids = set(lane.EXPECTED_TARGET_EVIDENCE_IDS)
    event_markers = ("Event", "Catch", "Throw", "ImplicitThrow")
    event_ids = {
        row.evidence.evidence_id
        for row in capability_manifest().element_placements
        if any(marker in row.owner_type_qname for marker in event_markers)
        and row.element_qname in {
            clark(BPMN_MODEL_NS, "dataInputAssociation"),
            clark(BPMN_MODEL_NS, "dataOutputAssociation"),
        }
    }
    assert event_ids
    assert target_ids.isdisjoint(event_ids)


def test_delta_only_census_is_non_gating_and_exactly_partitioned() -> None:
    census = lane.build_delta_census()

    assert census["diagnostic_semantics"] == lane.DIAGNOSTIC_SEMANTICS
    assert census["target_count"] == 48
    assert census["target_evidence_ids"] == lane.EXPECTED_TARGET_EVIDENCE_IDS
    assert census["target_set_sha256"] == lane.EXPECTED_TARGET_SET_SHA256
    assert census["positive_set_sha256"] == lane.EXPECTED_POSITIVE_SET_SHA256
    assert census["semantic_prohibition_set_sha256"] == (
        lane.EXPECTED_SEMANTIC_PROHIBITION_SET_SHA256
    )
    assert census["category_counts"] == {
        "dataInputAssociation": 12,
        "dataOutputAssociation": 12,
        "ioSpecification": 12,
        "property": 12,
    }
    assert census["emission_state_counts"] == {
        "xsd_valid_semantic_prohibition_bound": 9,
        "xsd_valid_target_bound": 39,
    }
    assert census["probe_state_counts"] == {
        "semantic_prohibition_exact_validation_passed": 9,
        "supported_exact_canonical_roundtrip": 39,
    }
    assert census["capability_evidence_issued"] is False
    assert census["public_activation_requested"] is False
    assert len(census["census_sha256"]) == 64
    assert set(census["exact_roundtrip_evidence_ids"]).issubset(
        lane.EXPECTED_TARGET_EVIDENCE_IDS
    )
    assert census["author_stage_executed"] is False
    assert census["registry_owned_stage_runner_executed"] is False
    assert census["evidence_lane_ready"] is False
    if census["strict_delta_preview_ready"]:
        assert census["emission_state_counts"] == {
            "xsd_valid_semantic_prohibition_bound": 9,
            "xsd_valid_target_bound": 39,
        }
        assert census["exact_roundtrip_evidence_ids"] == (
            lane.EXPECTED_POSITIVE_EVIDENCE_IDS
        )


def test_require_exact_roundtrip_cli_fails_closed(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        lane,
        "build_delta_census",
        lambda: {"strict_delta_preview_ready": False},
    )
    assert lane.main(["--require-exact-roundtrip"]) == 2
    assert "strict_delta_preview_ready" in capsys.readouterr().out

    monkeypatch.setattr(
        lane,
        "build_delta_census",
        lambda: {"strict_delta_preview_ready": True},
    )
    assert lane.main(["--require-exact-roundtrip"]) == 0
