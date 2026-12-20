from __future__ import annotations

from collections import Counter
from copy import deepcopy

import pytest

from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_evidence_registry import normative_applicability_projection
from app.bpmn import capability_stage_runner as stage_runner
from app.bpmn.capability_stage_runner import (
    CORE_NATIVE_RUNNER_ID,
    CORE_SEMANTIC_METADATA_RUNNER_ID,
    core_native_target_evidence_ids,
    core_semantic_metadata_target_evidence_ids,
    run_core_native_capability_evidence,
    run_core_semantic_metadata_capability_evidence,
)
from app.database import SessionLocal


EXPECTED_CORE_NATIVE_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-04c3f61d101f4b7c7fa8",
    "bpmn-2.0.2-capability-080cd56be97c4212858e",
    "bpmn-2.0.2-capability-1eeb023223691fa91506",
    "bpmn-2.0.2-capability-2a33891375e53a70f73e",
    "bpmn-2.0.2-capability-2a7793354e86f5ef7d77",
    "bpmn-2.0.2-capability-408a411dfb23b6a46d25",
    "bpmn-2.0.2-capability-671c79134c6643cefc26",
    "bpmn-2.0.2-capability-70c2ac530e2f6a5b52f1",
    "bpmn-2.0.2-capability-7f4993f1748c70493b5d",
    "bpmn-2.0.2-capability-817cad6fac0819e1ef3b",
    "bpmn-2.0.2-capability-8234257e4f23d24eb55a",
    "bpmn-2.0.2-capability-8c822784762890c88388",
    "bpmn-2.0.2-capability-ac4b853ad4714bf54d6e",
    "bpmn-2.0.2-capability-b8f60e6dbc3bc7560865",
    "bpmn-2.0.2-capability-cb9859696d1bfa31e3b9",
    "bpmn-2.0.2-capability-d82405f165c76bd93753",
    "bpmn-2.0.2-capability-e09bffa9133942c2b927",
    "bpmn-2.0.2-capability-e9bacb340dd18bf57568",
    "bpmn-2.0.2-capability-eb3a3e638e44bb889d54",
)

EXPECTED_CORE_SEMANTIC_METADATA_EVIDENCE_IDS = (
    "bpmn-2.0.2-capability-9b3430cab38f081dbfe8",
    "bpmn-2.0.2-capability-abad474e8635bb1a32cb",
    "bpmn-2.0.2-capability-d34e9daab93f22853c64",
)

EXPECTED_CORE_NATIVE_CLOSED_IDS = EXPECTED_CORE_NATIVE_EVIDENCE_IDS


def test_core_native_target_is_an_exact_manifest_identity_set() -> None:
    assert core_native_target_evidence_ids() == EXPECTED_CORE_NATIVE_EVIDENCE_IDS
    assert (
        core_semantic_metadata_target_evidence_ids()
        == EXPECTED_CORE_SEMANTIC_METADATA_EVIDENCE_IDS
    )


def test_public_author_fixture_requires_explicit_document_and_diagram_id_bindings() -> None:
    document = stage_runner._author_document()
    artifact = stage_runner._assert_public_author_binding_payload(document)

    assert artifact.label == "author:identity:typed-input-bindings"
    assert len(artifact.sha256) == 64
    assert {
        item["xml_id"] for item in document["xml_id_bindings"]
    } == {
        "Start_PublicAuthor_91",
        "Task_PublicAuthor_42",
        "End_PublicAuthor_73",
        "Flow_PublicAuthor_StartTask_17",
        "Flow_PublicAuthor_TaskEnd_29",
    }
    assert {
        item["xml_id"] for item in document["diagram"]["xml_id_bindings"]
    } == {
        "Shape_PublicAuthor_Start_31",
        "Shape_PublicAuthor_Task_47",
        "Shape_PublicAuthor_End_59",
        "Edge_PublicAuthor_StartTask_71",
        "Edge_PublicAuthor_TaskEnd_83",
    }

    tampered = deepcopy(document)
    tampered["xml_id_bindings"][0]["xml_id"] = "node_start_generated"
    with pytest.raises(AssertionError, match="document.xml_id_bindings"):
        stage_runner._assert_public_author_binding_payload(tampered)

    tampered = deepcopy(document)
    tampered["diagram"]["xml_id_bindings"] = []
    with pytest.raises(AssertionError, match="diagram.xml_id_bindings"):
        stage_runner._assert_public_author_binding_payload(tampered)


def test_unicode_long_fixture_binds_every_semantic_di_and_reference_identity() -> None:
    document = stage_runner._unicode_long_author_document()
    artifact = stage_runner._assert_public_author_binding_payload(
        document,
        expected_xml_ids=stage_runner._UNICODE_LONG_XML_IDS,
    )

    assert len(artifact.sha256) == 64
    assert all(
        len(value) > 160 and not value.isascii()
        for value in stage_runner._UNICODE_LONG_XML_IDS.values()
    )
    assert stage_runner._trace_exact_ids(
        stage_runner.UNICODE_LONG_EXTENSION_FREE_CORE_NATIVE_XML,
        set(EXPECTED_CORE_NATIVE_EVIDENCE_IDS),
    ) == frozenset(EXPECTED_CORE_NATIVE_EVIDENCE_IDS)


def test_post_core_batch_closure_map_partitions_every_remaining_exact_row() -> None:
    registry = capability_evidence_registry()
    abstract = set(
        normative_applicability_projection().abstract_validation_projection
    )
    core = set(core_native_target_evidence_ids())
    remaining = [
        item for item in registry.rows
        if item.normatively_applicable
        and item.classification not in {"excluded_choreography", "excluded_execution"}
        and item.evidence_id not in abstract | core
    ]

    assert len(abstract) == 47
    assert len(core) == 19
    assert len(remaining) == 1_783
    assert Counter((item.classification, item.addressability) for item in remaining) == {
        ("native_visual", "semantic_key"): 528,
        ("lossless_semantic_only", "semantic_key"): 90,
        ("native_visual", "generated_without_semantic_anchor"): 92,
        ("lossless_semantic_only", "generated_without_semantic_anchor"): 273,
        ("lossless_semantic_only", "schema_only"): 446,
        ("lossless_semantic_only", "normative_occurrence_key"): 21,
        ("native_visual", "owner_semantic_key_and_ordinal"): 2,
        ("infrastructure", "infrastructure_only"): 331,
    }


async def test_core_native_runner_closes_all_19_exact_identity_bound_rows() -> None:
    report = await run_core_native_capability_evidence(SessionLocal)

    assert report.runner_id == CORE_NATIVE_RUNNER_ID
    assert report.target_evidence_ids == EXPECTED_CORE_NATIVE_EVIDENCE_IDS
    assert report.closed_evidence_ids == EXPECTED_CORE_NATIVE_CLOSED_IDS
    assert report.incomplete_evidence_facets == {}
    assert report.residual_gap_rows_before == 1_849
    assert report.verified_residual_gap_rows_after == 1_830
    assert len(report.transcript_sha256) == 64

    id_or_ref_rows = {
        "bpmn-2.0.2-capability-080cd56be97c4212858e",
        "bpmn-2.0.2-capability-408a411dfb23b6a46d25",
        "bpmn-2.0.2-capability-671c79134c6643cefc26",
        "bpmn-2.0.2-capability-817cad6fac0819e1ef3b",
        "bpmn-2.0.2-capability-b8f60e6dbc3bc7560865",
        "bpmn-2.0.2-capability-e9bacb340dd18bf57568",
    }
    id_rows = {
        "bpmn-2.0.2-capability-080cd56be97c4212858e",
        "bpmn-2.0.2-capability-671c79134c6643cefc26",
        "bpmn-2.0.2-capability-817cad6fac0819e1ef3b",
        "bpmn-2.0.2-capability-b8f60e6dbc3bc7560865",
    }
    assert report.bounded_evidence_limitations == {}

    baseline = capability_evidence_registry()
    rows = {item.evidence_id: item for item in baseline.rows}
    observations = {
        (item.evidence_id, item.stage): item for item in report.observations
    }
    for evidence_id in report.closed_evidence_ids:
        for requirement in rows[evidence_id].stages:
            if requirement.state == "not_applicable":
                assert (evidence_id, requirement.stage) not in observations
                continue
            observation = observations[(evidence_id, requirement.stage)]
            assert set(requirement.required_facets) <= set(observation.proven_facets)
            assert observation.artifacts
            assert observation.assertion_codes
            assert len(observation.observation_sha256) == 64

    # Exact @id/sourceRef/targetRef evidence is bound to non-generated values
    # at public authoring and compared token-for-token across both imports.
    for evidence_id in id_or_ref_rows:
        author_observation = observations[(evidence_id, "author")]
        assert {
            "explicit_document_and_diagram_xml_id_bindings_applied",
            "exact_source_target_refs_bound_to_authored_ids",
        } <= set(author_observation.assertion_codes)
        assert {
            item.label for item in author_observation.artifacts
        } >= {
            "fixture:ascii:author:identity:typed-input-bindings",
            "fixture:ascii:author:identity:database-reload",
            "fixture:ascii:author:identity:version-snapshot",
            "fixture:ascii:author:identity:current-export",
            "fixture:ascii:author:identity:version-export",
            "fixture:unicode-long:author:identity:typed-input-bindings",
            "fixture:unicode-long:author:identity:database-reload",
            "fixture:unicode-long:author:identity:version-snapshot",
            "fixture:unicode-long:author:identity:current-export",
            "fixture:unicode-long:author:identity:version-export",
        }
        import_observation = observations[(evidence_id, "import")]
        assert "source_first_second_token_values_equal" in (
            import_observation.assertion_codes
        )
        assert {
            item.label for item in import_observation.artifacts
        } >= {
            "fixture:ascii:tokens:source",
            "fixture:ascii:tokens:first-export",
            "fixture:ascii:tokens:second-export",
            "fixture:unicode-long:tokens:source",
            "fixture:unicode-long:tokens:first-export",
            "fixture:unicode-long:tokens:second-export",
        }
        if evidence_id in id_rows:
            assert "non_ascii_and_over_160_xml_id_preserved_exactly" in (
                import_observation.assertion_codes
            )
            assert "lexical_domain_exercised:unicode_xml_ncname_over_160" in (
                import_observation.proven_facets
            )
        else:
            assert (
                "non_ascii_and_over_160_source_target_refs_preserved_exactly"
                in import_observation.assertion_codes
            )
            assert (
                "reference_domain_exercised:unicode_xml_ncname_over_160"
                in import_observation.proven_facets
            )

    for observation in report.observations:
        if observation.stage == "di":
            assert (
                "di_identity_domain_exercised:unicode_xml_ncname_over_160"
                in observation.proven_facets
            )
            assert (
                "non_ascii_and_over_160_semantic_shape_edge_ids_preserved_exactly"
                in observation.assertion_codes
            )

    # Build evidence remains a report only.  It cannot be passed into the
    # cached runtime registry or reduce the public conformance gate.
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849


async def test_core_semantic_metadata_runner_closes_only_its_three_exact_rows() -> None:
    report = await run_core_semantic_metadata_capability_evidence(SessionLocal)

    assert report.runner_id == CORE_SEMANTIC_METADATA_RUNNER_ID
    assert report.target_evidence_ids == EXPECTED_CORE_SEMANTIC_METADATA_EVIDENCE_IDS
    assert report.closed_evidence_ids == EXPECTED_CORE_SEMANTIC_METADATA_EVIDENCE_IDS
    assert report.incomplete_evidence_facets == {}
    assert report.bounded_evidence_limitations == {}
    assert report.residual_gap_rows_before == 1_849
    assert report.verified_residual_gap_rows_after == 1_846
    assert all(item.stage != "di" for item in report.observations)
    assert set(EXPECTED_CORE_NATIVE_EVIDENCE_IDS).isdisjoint(report.closed_evidence_ids)
    assert len({*EXPECTED_CORE_NATIVE_CLOSED_IDS, *report.closed_evidence_ids}) == 22
    assert 1_849 - len(EXPECTED_CORE_NATIVE_CLOSED_IDS) - len(
        report.closed_evidence_ids
    ) == 1_827
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849
