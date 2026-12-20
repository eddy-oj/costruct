from __future__ import annotations

from collections import Counter

from lxml import etree
import pytest

from app.bpmn.capability_evidence_registry import capability_evidence_registry
from app.bpmn.capability_fixture_emitter import (
    _FixtureBuilder,
    schema_fixture_emission_inventory,
)
from app.bpmn.capability_fixture_synthesis import (
    PositiveTokenBlueprint,
    SchemaFixtureSynthesisPlan,
)
from app.bpmn.capability_stage_runner import EXTENSION_FREE_CORE_NATIVE_XML
from app.bpmn.capability_fixture_probe import (
    _probe_exact_fixture,
    contextual_blocker_partition,
    production_schema_fixture_probe_inventory,
)
from app.bpmn.capability_manifest import capability_manifest
from app.bpmn.capability_occurrence_trace import trace_bpmn_capability_occurrences
from app.bpmn.xml_validation import validate_bpmn_xml
from app.bpmn.xsd_registry import BPMN_MODEL_NS, clark


def _static_fixture_builder() -> _FixtureBuilder:
    plan = SchemaFixtureSynthesisPlan(
        evidence_id="static-excluded-fallback-audit",
        row_kind="attribute_placement",
        classification="infrastructure",
        addressability="semantic_key",
        disposition="addressable_schema_probe_candidate",
        owner_type_qname=None,
        subject_qname=None,
        ancestor_steps=(),
        target_element_step=None,
        positive_token=PositiveTokenBlueprint(
            token_kind="attribute",
            owner_type_qname=None,
            subject_qname=None,
            compositor_path=(),
            value_strategy=None,
            exact_branch_ids=(),
        ),
        negative_mutation_codes=(),
        synthesis_requirement_codes=(),
        addressability_blocker_codes=(),
    )
    return _FixtureBuilder(plan)


def _emission_with_id_suffix(suffix: str):
    return next(
        item
        for item in schema_fixture_emission_inventory().emissions
        if item.evidence_id.endswith(suffix)
    )


def _validation_error_codes(suffix: str) -> set[str]:
    emission = _emission_with_id_suffix(suffix)
    return {
        finding.code
        for source in emission.source_xml_variants
        for finding in validate_bpmn_xml(source).report.findings
        if finding.severity == "error"
    }


def test_all_640_addressable_candidates_are_xsd_valid_and_exact_bound() -> None:
    inventory = schema_fixture_emission_inventory()

    assert inventory.inventory_sha256 == (
        "333459df6410365e91a49115bee8c40a476e40f8eec48f90f7efa49a227e822f"
    )
    assert inventory.candidate_rows == 640
    assert inventory.xsd_valid_target_bound_rows == 640
    assert inventory.xsd_valid_target_unbound_rows == 0
    assert inventory.xsd_invalid_rows == 0
    assert inventory.emission_blocked_rows == 0
    assert inventory.state_counts == {"xsd_valid_target_bound": 640}
    assert inventory.blocker_counts == {}
    assert Counter(item.row_kind for item in inventory.emissions) == {
        "attribute_placement": 180,
        "compositor": 140,
        "element_placement": 238,
        "global_element": 39,
        "wildcard": 43,
    }
    assert all(item.source_xml_variants for item in inventory.emissions)
    assert all(
        len(item.source_xml_variants) == len(item.source_sha256_variants)
        for item in inventory.emissions
    )
    assert {
        item.evidence_id: item.target_occurrence_facets
        for item in inventory.emissions
        if item.evidence_id.endswith((
            "8f655e96f7ea8c00ee80",
            "4f808a30bb59422d56b2",
        ))
    } == {
        "bpmn-2.0.2-capability-8f655e96f7ea8c00ee80": (
            "attribute_present_in_bpmn_edge_owner_and_waypoint_ordinal_context",
        ),
        "bpmn-2.0.2-capability-4f808a30bb59422d56b2": (
            "attribute_present_in_bpmn_edge_owner_and_waypoint_ordinal_context",
        ),
    }

    # An emission inventory is not implementation evidence and cannot mutate
    # the public/runtime receipt-free ledger.
    assert capability_evidence_registry().counts()["complete_evidence_rows"] == 0
    assert capability_evidence_registry().counts()["residual_gap_rows"] == 1_849


def test_every_emitted_companion_graph_stays_out_of_excluded_families() -> None:
    manifest = capability_manifest()
    excluded_elements = {
        item.element_qname
        for item in manifest.global_elements
        if item.classification in {
            "excluded_choreography",
            "excluded_execution",
        }
    }
    excluded_types = {
        item.declared_type_qname
        for item in manifest.global_elements
        if (
            item.declared_type_qname is not None
            and item.classification in {
                "excluded_choreography",
                "excluded_execution",
            }
        )
    }
    for emission in schema_fixture_emission_inventory().emissions:
        for source in emission.source_xml_variants:
            root = etree.fromstring(source)
            assert not {
                element.tag
                for element in root.iter()
                if isinstance(element.tag, str)
            } & excluded_elements
            for element in root.iter():
                raw_xsi_type = element.get(
                    "{http://www.w3.org/2001/XMLSchema-instance}type",
                )
                if not raw_xsi_type:
                    continue
                prefix, local_name = raw_xsi_type.split(":", 1)
                expanded_type = f"{{{element.nsmap[prefix]}}}{local_name}"
                assert expanded_type not in excluded_types


def test_abstract_particle_fallback_never_selects_an_excluded_type() -> None:
    builder = _static_fixture_builder()
    assert builder._mixed_type_classifications == {}
    checked = 0
    for type_qname in builder.registry.types:
        for particle in builder.registry.type_particles(type_qname):
            declared = particle.declared_type_qname
            if (
                declared not in builder.registry.types
                or not builder.registry.types[declared].abstract
            ):
                continue
            checked += 1
            _element_qname, selected_type = (
                builder._concrete_particle_element(particle)
            )
            assert not builder._type_is_excluded(selected_type)
    assert checked == 46


def test_complete_companion_walk_rejects_excluded_element_and_xsi_type() -> None:
    builder = _static_fixture_builder()
    parser = etree.XMLParser(resolve_entities=False, no_network=True)

    literal_root = etree.fromstring(
        EXTENSION_FREE_CORE_NATIVE_XML.encode(),
        parser,
    )
    literal_root.insert(
        1,
        etree.Element(clark(BPMN_MODEL_NS, "choreography")),
    )
    with pytest.raises(ValueError, match="fixture_excluded_companion_element"):
        builder._assert_no_excluded_companion_graph(literal_root)

    typed_root = etree.fromstring(
        EXTENSION_FREE_CORE_NATIVE_XML.encode(),
        parser,
    )
    collaboration = etree.Element(clark(BPMN_MODEL_NS, "collaboration"))
    collaboration.set("id", "ExcludedTypedCompanion")
    collaboration.set(
        "{http://www.w3.org/2001/XMLSchema-instance}type",
        "bpmn:tChoreography",
    )
    typed_root.insert(1, collaboration)
    with pytest.raises(ValueError, match="fixture_excluded_companion_type"):
        builder._assert_no_excluded_companion_graph(typed_root)


def test_exact_probe_variant_arrays_have_one_entry_per_source(monkeypatch) -> None:
    sources = (b"<one/>", b"<two/>")

    def blocked_preview(_source: bytes) -> dict[str, object]:
        return {
            "supported_for_commit": False,
            "blocker_codes": ["unsupported_bpmn_xml_element"],
            "validation_report": {},
        }

    monkeypatch.setattr(
        "app.bpmn.capability_fixture_probe.preview_bpmn_xml_import",
        blocked_preview,
    )
    probe = _probe_exact_fixture("exact-row", "global_element", sources)

    assert probe.fixture_variant_count == 2
    assert len(probe.source_sha256_variants) == 2
    assert len(probe.canonical_sha256_variants) == 2
    assert len(probe.exact_token_equivalence_by_variant) == 2

    with pytest.raises(AssertionError, match="no source variants"):
        _probe_exact_fixture("empty-row", "global_element", ())


def test_compositor_choice_variants_and_wildcards_bind_the_exact_row() -> None:
    inventory = schema_fixture_emission_inventory()
    by_id = {item.evidence_id: item for item in inventory.emissions}
    manifest = capability_manifest()

    exclusive = next(
        item
        for item in manifest.compositors
        if item.kind == "choice" and item.evidence.evidence_id in by_id
    )
    emission = by_id[exclusive.evidence.evidence_id]
    assert len(emission.source_xml_variants) == len(exclusive.branches)
    facets = {
        facet
        for source in emission.source_xml_variants
        for facet in trace_bpmn_capability_occurrences(source).facets(
            emission.evidence_id,
        )
    }
    assert facets == {
        f"branch_exercised:{branch.branch_id}"
        for branch in exclusive.branches
    }

    wildcard = next(
        item
        for item in manifest.wildcards
        if item.kind == "attribute" and item.evidence.evidence_id in by_id
    )
    wildcard_emission = by_id[wildcard.evidence.evidence_id]
    assert wildcard_emission.target_occurrence_facets == (
        "wildcard_attribute_present_in_exact_owner_context",
    )


def test_schema_scaffolds_remove_reference_interaction_and_di_false_blockers() -> None:
    # Nested Conversation semantics receive two Participants and a
    # Collaboration-scoped plane.
    assert _validation_error_codes("05e84bbda6b0a1c6c0ba") == set()
    # Boundary Event DI is centred on the attached Activity perimeter without
    # intersecting the Activity's SequenceFlow.
    assert _validation_error_codes("1784d101920b90f68676") == set()
    # Activity DataAssociations receive a valid InputOutputSpecification,
    # ItemAware endpoints, and independently anchored routes.
    assert _validation_error_codes("15401a9c23a9c5310c3e") == set()
    # Inherited tFlowNode incoming/outgoing sites resolve through the exact
    # base-type reference rule rather than remaining placeholder QNames.
    assert _validation_error_codes("17ea93a10da99f2e4dc5") == set()
    # Nested FlowElements stay in the same immediate container and their DI is
    # contained by the expanded Transaction.
    assert _validation_error_codes("2411ff0591db1c8085b4") == set()


def test_xsd_legal_product_limitations_are_not_misreported_as_scaffold_gaps() -> None:
    event_association = _emission_with_id_suffix("4fa1cba2356b23538d21")
    event_codes = tuple(sorted(_validation_error_codes(
        "4fa1cba2356b23538d21",
    )))
    assert event_codes == ("unsupported_bpmn_xml_element",)
    assert contextual_blocker_partition(
        event_codes,
        event_association.source_xml_variants,
    ) == (event_codes, (), ())

    global_conversation = _emission_with_id_suffix("50aeadbd30125e692958")
    global_codes = tuple(sorted(_validation_error_codes(
        "50aeadbd30125e692958",
    )))
    assert global_codes == ("unsupported_bpmn_xml_element",)
    assert contextual_blocker_partition(
        global_codes,
        global_conversation.source_xml_variants,
    ) == (global_codes, (), ())


def test_semantic_negative_partition_never_invents_a_wrapper_diagnostic() -> None:
    source = (
        b'<bpmn:startEvent xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL">'
        b'<bpmn:incoming>F</bpmn:incoming></bpmn:startEvent>'
    )

    assert contextual_blocker_partition(
        ("start_has_incoming_sequence",),
        (source,),
    ) == ((), ("start_has_incoming_sequence",), ())
    assert contextual_blocker_partition(
        ("bpmn_import_not_lossless", "start_has_incoming_sequence"),
        (source,),
    ) == (
        (),
        ("bpmn_import_not_lossless", "start_has_incoming_sequence"),
        (),
    )


def test_production_preview_probe_partitions_candidates_without_claiming_rows() -> None:
    probe = production_schema_fixture_probe_inventory()
    source_variant_counts = {
        item.evidence_id: len(item.source_xml_variants)
        for item in schema_fixture_emission_inventory().emissions
    }

    assert probe.inventory_sha256 == (
        "c4e36ec87f79fe5fe70a015f3943384f93f892e2a8610005a82dacb2e254a624"
    )
    assert probe.product_census_sha256 == (
        "269df5b2ec6b92cff1feedbd5c24de6e062d40579f2ac0f8e3da80078b962357"
    )
    assert probe.candidate_rows == 640
    assert all(
        item.fixture_variant_count
        == source_variant_counts[item.evidence_id]
        == len(item.source_sha256_variants)
        == len(item.canonical_sha256_variants)
        == len(item.exact_token_equivalence_by_variant)
        for item in probe.probes
    )
    assert (
        probe.supported_exact_canonical_roundtrip_rows
        + probe.supported_but_target_token_changed_rows
        + probe.production_preview_blocked_rows
    ) == 640
    assert probe.supported_exact_canonical_roundtrip_rows == 612
    assert probe.supported_but_target_token_changed_rows == 0
    assert probe.production_preview_blocked_rows == 28
    assert probe.product_only_blocked_rows == 0
    assert probe.scaffold_only_blocked_rows == 28
    assert probe.mixed_product_and_scaffold_blocked_rows == 0
    assert probe.unclassified_blocked_rows == 0
    assert probe.product_blocker_counts == {}
    assert probe.unclassified_blocker_counts == {}
    assert probe.blocker_counts == {
        "boundary_event_has_incoming": 1,
        "cancel_event_context_invalid": 5,
        "end_has_outgoing_sequence": 1,
        "lane_header_clearance_invalid": 1,
        "start_has_incoming_sequence": 1,
        "xml_embedded_subprocess_direct_io_forbidden": 19,
    }
    assert probe.scaffold_blocker_counts == {
        "boundary_event_has_incoming": 1,
        "cancel_event_context_invalid": 5,
        "end_has_outgoing_sequence": 1,
        "lane_header_clearance_invalid": 1,
        "start_has_incoming_sequence": 1,
        "xml_embedded_subprocess_direct_io_forbidden": 19,
    }
    assert probe.contextual_product_blocked_evidence_ids == ()
    assert (
        probe.contextual_product_only_blocked_evidence_ids
        == probe.contextual_product_blocked_evidence_ids
    )
    assert probe.contextual_fixture_only_blocked_evidence_ids == (
        "bpmn-2.0.2-capability-197b2141e579587196b1",
        "bpmn-2.0.2-capability-207fbf665cf5fead6015",
        "bpmn-2.0.2-capability-2462a1b1940db15e6dd2",
        "bpmn-2.0.2-capability-29165e0a167ab86cb671",
        "bpmn-2.0.2-capability-3348f1839340092bf7b5",
        "bpmn-2.0.2-capability-41ef50f9982e626fa55f",
        "bpmn-2.0.2-capability-4e6fc9a1bd1b407fb73b",
        "bpmn-2.0.2-capability-55f1585a6771763354df",
        "bpmn-2.0.2-capability-61d8b1a728fd92b8b6c0",
        "bpmn-2.0.2-capability-659e7f300250cc966499",
        "bpmn-2.0.2-capability-65afa1b3efa9a07c51ec",
        "bpmn-2.0.2-capability-6c46618098ecadd85fdc",
        "bpmn-2.0.2-capability-6e1a2507f9dbe2435183",
        "bpmn-2.0.2-capability-6f0a68dd1bea4b59cc58",
        "bpmn-2.0.2-capability-79d02845165b3d02fea2",
        "bpmn-2.0.2-capability-89b0829d762e8ecd226f",
        "bpmn-2.0.2-capability-8d46ee194ce3ab14d5b8",
        "bpmn-2.0.2-capability-8dd3d2c35ad91bf8d613",
        "bpmn-2.0.2-capability-a094ce1786e93c56d230",
        "bpmn-2.0.2-capability-b6c10f7184ac5f76074b",
        "bpmn-2.0.2-capability-c3f9eda672e55fdd6edb",
        "bpmn-2.0.2-capability-c53666af91b4ec5df21e",
        "bpmn-2.0.2-capability-cde222027f614d109f30",
        "bpmn-2.0.2-capability-cfe36f15ef8d34861e2b",
        "bpmn-2.0.2-capability-ddeec8ce86dc9300ade2",
        "bpmn-2.0.2-capability-f630de0499e28f8b0cf1",
        "bpmn-2.0.2-capability-f908a058bd7fd65a672c",
        "bpmn-2.0.2-capability-f99518fa4e52d697bc0e",
    )
    assert {
        code: len(evidence_ids)
        for code, evidence_ids in (
            probe.product_blocker_evidence_ids_by_code.items()
        )
    } == probe.product_blocker_counts
    assert probe.evidence_id_set_sha256s == {
        "contextual_fixture_only_blocked_evidence_ids": (
            "6d2de4c616646358395dc62469c03e78bd05da9139b809b0332edc7739071310"
        ),
        "contextual_product_blocked_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "contextual_product_only_blocked_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "event_data_association_product_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "global_conversation_di_flow_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "global_conversation_di_shape_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "required_element_gated_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "scaffold_blocked_evidence_ids": (
            "6d2de4c616646358395dc62469c03e78bd05da9139b809b0332edc7739071310"
        ),
        "unclassified_blocked_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "unsupported_and_gated_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
        "unsupported_element_evidence_ids": (
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        ),
    }
    assert capability_evidence_registry().counts()["complete_evidence_rows"] == 0
