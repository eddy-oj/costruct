from __future__ import annotations

"""Production import probes for schema-generated exact BPMN fixtures.

The probe executes the same preview/parser/canonicalizer used by an uploaded
BPMN document.  It is diagnostic only: a successful preview is a candidate
for later registry-owned persistence/version/export/import/DI runners, never a
coverage receipt and never a public-gate input.

The product/scaffold vocabulary below is retained for the checked diagnostic
API, but it is only a validator-code partition.  A code that often identifies
an incomplete generated companion can also reveal a production-profile gap
for an otherwise valid witness.  Consequently none of these buckets is proof
of implementation coverage (or proof that production is at fault) without a
row/fixture-specific semantic assertion.
"""

from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from types import MappingProxyType
from typing import Literal, Mapping

from lxml import etree

from .capability_fixture_emitter import schema_fixture_emission_inventory
from .capability_occurrence_trace import trace_bpmn_capability_occurrences
from .io_service import preview_bpmn_xml_import
from .xsd_registry import BPMN_MODEL_NS, clark


ProductionProbeState = Literal[
    "supported_exact_canonical_roundtrip",
    "supported_but_target_token_changed",
    "production_preview_blocked",
]
DIAGNOSTIC_PARTITION_SEMANTICS = (
    "validator_code_partition_non_gating_not_capability_evidence_v1"
)


@dataclass(frozen=True, slots=True)
class ExactProductionFixtureProbe:
    evidence_id: str
    row_kind: str
    state: ProductionProbeState
    fixture_variant_count: int
    source_sha256_variants: tuple[str, ...]
    canonical_sha256_variants: tuple[str, ...]
    exact_token_equivalence_by_variant: tuple[bool, ...]
    blocker_codes: tuple[str, ...]
    contextual_product_blocker_codes: tuple[str, ...]
    contextual_scaffold_blocker_codes: tuple[str, ...]
    unclassified_blocker_codes: tuple[str, ...]
    parse_error_sha256s: tuple[str, ...]
    probe_sha256: str


@dataclass(frozen=True, slots=True)
class ProductionFixtureProbeInventory:
    diagnostic_partition_semantics: str
    emission_inventory_sha256: str
    candidate_rows: int
    supported_exact_canonical_roundtrip_rows: int
    supported_but_target_token_changed_rows: int
    production_preview_blocked_rows: int
    product_only_blocked_rows: int
    scaffold_only_blocked_rows: int
    mixed_product_and_scaffold_blocked_rows: int
    unclassified_blocked_rows: int
    state_counts: Mapping[str, int]
    blocker_counts: Mapping[str, int]
    scaffold_blocker_counts: Mapping[str, int]
    product_blocker_counts: Mapping[str, int]
    unclassified_blocker_counts: Mapping[str, int]
    unsupported_element_evidence_ids: tuple[str, ...]
    required_element_gated_evidence_ids: tuple[str, ...]
    unsupported_and_gated_evidence_ids: tuple[str, ...]
    event_data_association_product_evidence_ids: tuple[str, ...]
    global_conversation_di_shape_evidence_ids: tuple[str, ...]
    global_conversation_di_flow_evidence_ids: tuple[str, ...]
    contextual_product_blocked_evidence_ids: tuple[str, ...]
    contextual_product_only_blocked_evidence_ids: tuple[str, ...]
    contextual_fixture_only_blocked_evidence_ids: tuple[str, ...]
    product_blocker_evidence_ids_by_code: Mapping[str, tuple[str, ...]]
    scaffold_blocked_evidence_ids: tuple[str, ...]
    unclassified_blocked_evidence_ids: tuple[str, ...]
    evidence_id_set_sha256s: Mapping[str, str]
    product_census_sha256: str
    probes: tuple[ExactProductionFixtureProbe, ...]
    inventory_sha256: str


_PRODUCT_BLOCKER_CODES = frozenset({
    "bpmn_import_not_lossless",
    "required_process_modeling_xml_element_gated",
    "unsupported_bpmn_xml_element",
})
# Diagnostic codes commonly caused by an incomplete synthesized companion.
# Membership is deliberately non-gating and must never be consumed as closure
# evidence.  Row-specific exceptions belong in ``contextual_blocker_partition``
# only after an executable test establishes the witness's BPMN semantics.
_SCAFFOLD_BLOCKER_CODES = frozenset({
    "boundary_attachment_ref_missing",
    "bpmn_reference_target_type",
    "bpmn_reference_unresolved",
    "conversation_link_endpoint_kinds_invalid",
    "conversation_participant_refs_invalid",
    "di_boundary_event_detached",
    "di_boundary_event_not_on_perimeter",
    "di_boundary_event_overlap_invalid",
    "di_edge_endpoint_shape_missing",
    "di_edge_intersects_shape",
    "di_edge_source_not_anchored",
    "di_edge_target_not_anchored",
    "di_element_outside_container",
    "di_participant_label_space_invalid",
    "di_shape_missing",
    "di_shape_outside_plane_scope",
    "flow_di_missing",
    "lane_flow_node_ref_missing",
    "lane_header_clearance_invalid",
    "lane_partition_element_target_unverifiable",
    "participant_process_ref_missing",
    "performer_resource_ref_missing",
    "xml_data_association_endpoint_missing",
    "xml_data_association_itemaware_invalid",
    "xml_default_flow_source_mismatch",
    "xml_embedded_subprocess_direct_io_forbidden",
    "xml_flow_endpoint_missing",
    "xml_message_flow_event_direction_invalid",
    "xml_message_flow_participant_unresolved",
    "xml_sequence_flow_container_mismatch",
    "xml_typed_reference_unresolved",
    "cancel_event_context_invalid",
})


def _sha256(value: object) -> str:
    if isinstance(value, bytes):
        raw = value
    else:
        raw = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    return hashlib.sha256(raw).hexdigest()


def _fixture_context_flags(
    sources: tuple[bytes, ...],
) -> tuple[bool, bool, tuple[str, ...]]:
    """Return exact contexts that refine generic validator diagnostics."""

    event_names = {
        "boundaryEvent",
        "endEvent",
        "implicitThrowEvent",
        "intermediateCatchEvent",
        "intermediateThrowEvent",
        "startEvent",
    }
    association_tags = {
        clark(BPMN_MODEL_NS, "dataInputAssociation"),
        clark(BPMN_MODEL_NS, "dataOutputAssociation"),
    }
    event_data_association = False
    global_conversation = False
    semantic_negative_codes: set[str] = set()
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        recover=False,
    )
    for source in sources:
        root = etree.fromstring(source, parser=parser)
        global_conversation = global_conversation or any(
            element.tag == clark(BPMN_MODEL_NS, "globalConversation")
            for element in root.iter()
            if isinstance(element.tag, str)
        )
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            local_name = element.tag.rsplit("}", 1)[-1]
            if (
                local_name == "startEvent"
                and element.find(clark(BPMN_MODEL_NS, "incoming")) is not None
            ):
                semantic_negative_codes.add("start_has_incoming_sequence")
            if (
                local_name == "endEvent"
                and element.find(clark(BPMN_MODEL_NS, "outgoing")) is not None
            ):
                semantic_negative_codes.add("end_has_outgoing_sequence")
            if (
                local_name == "boundaryEvent"
                and element.find(clark(BPMN_MODEL_NS, "incoming")) is not None
            ):
                semantic_negative_codes.add("boundary_event_has_incoming")
        parent_by_element = {
            child: parent
            for parent in root.iter()
            for child in parent
            if isinstance(child.tag, str)
        }
        for association in root.iter():
            if not isinstance(association.tag, str) or association.tag not in association_tags:
                continue
            owner = parent_by_element.get(association)
            if (
                owner is not None
                and owner.tag.rsplit("}", 1)[-1] in event_names
            ):
                event_data_association = True
    return (
        event_data_association,
        global_conversation,
        tuple(sorted(semantic_negative_codes)),
    )


def contextual_blocker_partition(
    blocker_codes: tuple[str, ...],
    sources: tuple[bytes, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return a non-gating, contextual validator-code diagnostic partition.

    The second result means "fixture-attributed diagnostic", not a normative
    finding that the fixture is invalid.  Callers must retain unknown codes and
    must not use any bucket to issue capability evidence.
    """

    product = set(blocker_codes) & _PRODUCT_BLOCKER_CODES
    scaffold = set(blocker_codes) & _SCAFFOLD_BLOCKER_CODES
    (
        event_data_association,
        global_conversation,
        semantic_negative_codes,
    ) = _fixture_context_flags(sources)
    if event_data_association:
        code = "xml_data_association_itemaware_invalid"
        if code in scaffold:
            scaffold.remove(code)
            product.add(code)
    if global_conversation:
        # GlobalConversation is a concrete tCollaboration subtype in the
        # official XSD.  Production currently accepts only the literal
        # collaboration element as a BPMNPlane scope, so its otherwise-valid
        # visual children and flows cannot receive DI without a codec change.
        for code in ("di_shape_missing", "flow_di_missing"):
            if code in scaffold:
                scaffold.remove(code)
                product.add(code)
    # These exact compositor variants intentionally exercise an inherited XSD
    # branch that BPMN semantics prohibit for the concrete Event type.  Their
    # rejection is positive validation evidence, not a production import gap.
    # Reclassify the generic lossless-parser wrapper only when no unrelated
    # blocker accompanies the row-derived semantic finding.
    semantic_negative = set(semantic_negative_codes) & set(blocker_codes)
    if semantic_negative:
        scaffold.update(semantic_negative)
        if set(blocker_codes) <= {
            *semantic_negative,
            "bpmn_import_not_lossless",
        }:
            if "bpmn_import_not_lossless" in product:
                product.remove("bpmn_import_not_lossless")
                scaffold.add("bpmn_import_not_lossless")
    unknown = set(blocker_codes) - product - scaffold
    return tuple(sorted(product)), tuple(sorted(scaffold)), tuple(sorted(unknown))


def _probe_exact_fixture(
    evidence_id: str,
    row_kind: str,
    sources: tuple[bytes, ...],
) -> ExactProductionFixtureProbe:
    if not sources:
        raise AssertionError(
            f"Exact production probe has no source variants: {evidence_id}"
        )
    blocker_codes: set[str] = set()
    canonical_hashes: list[str] = []
    equivalence: list[bool] = []
    parse_error_hashes: list[str] = []
    supported = True
    for source in sources:
        preview = preview_bpmn_xml_import(source)
        blockers = preview.get("blocker_codes")
        if isinstance(blockers, list):
            blocker_codes.update(
                value for value in blockers if isinstance(value, str)
            )
        parse_error = (
            preview.get("validation_report", {}).get("parse_error")
            if isinstance(preview.get("validation_report"), dict)
            else None
        )
        if isinstance(parse_error, str):
            parse_error_hashes.append(_sha256(parse_error))
        if not preview.get("supported_for_commit"):
            supported = False
            canonical_hashes.append("")
            equivalence.append(False)
            continue
        canonical = preview.get("canonical_xml")
        if not isinstance(canonical, str):
            supported = False
            blocker_codes.add("production_preview_canonical_xml_missing")
            canonical_hashes.append("")
            equivalence.append(False)
            continue
        canonical_hashes.append(_sha256(canonical))
        source_tokens = trace_bpmn_capability_occurrences(source).tokens(
            evidence_id,
        )
        canonical_tokens = trace_bpmn_capability_occurrences(canonical).tokens(
            evidence_id,
        )
        equivalence.append(source_tokens == canonical_tokens)

    if not supported:
        state: ProductionProbeState = "production_preview_blocked"
    elif all(equivalence):
        state = "supported_exact_canonical_roundtrip"
    else:
        state = "supported_but_target_token_changed"
        blocker_codes.add("production_canonical_target_token_mismatch")
    source_hashes = tuple(_sha256(source) for source in sources)
    variant_count = len(sources)
    variant_lengths = {
        "source_sha256_variants": len(source_hashes),
        "canonical_sha256_variants": len(canonical_hashes),
        "exact_token_equivalence_by_variant": len(equivalence),
    }
    if any(length != variant_count for length in variant_lengths.values()):
        raise AssertionError(
            "Exact production probe variant cardinality drift: "
            f"expected={variant_count}, observed={variant_lengths!r}"
        )
    sorted_blockers = tuple(sorted(blocker_codes))
    product_blockers, scaffold_blockers, unknown_blockers = (
        contextual_blocker_partition(sorted_blockers, sources)
    )
    sorted_parse_error_hashes = tuple(sorted(parse_error_hashes))
    payload = {
        "evidence_id": evidence_id,
        "row_kind": row_kind,
        "state": state,
        "fixture_variant_count": variant_count,
        "source_sha256_variants": source_hashes,
        "canonical_sha256_variants": canonical_hashes,
        "exact_token_equivalence_by_variant": equivalence,
        "blocker_codes": sorted_blockers,
        "contextual_product_blocker_codes": product_blockers,
        "contextual_scaffold_blocker_codes": scaffold_blockers,
        "unclassified_blocker_codes": unknown_blockers,
        "parse_error_sha256s": sorted_parse_error_hashes,
    }
    return ExactProductionFixtureProbe(
        evidence_id=evidence_id,
        row_kind=row_kind,
        state=state,
        fixture_variant_count=variant_count,
        source_sha256_variants=source_hashes,
        canonical_sha256_variants=tuple(canonical_hashes),
        exact_token_equivalence_by_variant=tuple(equivalence),
        blocker_codes=sorted_blockers,
        contextual_product_blocker_codes=product_blockers,
        contextual_scaffold_blocker_codes=scaffold_blockers,
        unclassified_blocker_codes=unknown_blockers,
        parse_error_sha256s=sorted_parse_error_hashes,
        probe_sha256=_sha256(payload),
    )


@lru_cache(maxsize=1)
def production_schema_fixture_probe_inventory() -> ProductionFixtureProbeInventory:
    emission = schema_fixture_emission_inventory()
    if emission.xsd_valid_target_bound_rows != emission.candidate_rows:
        raise AssertionError(
            "Production probes require every candidate to be XSD-valid and exact-bound"
        )
    probes = tuple(
        _probe_exact_fixture(
            item.evidence_id,
            item.row_kind,
            item.source_xml_variants,
        )
        for item in emission.emissions
    )
    state_counts = dict(sorted(Counter(item.state for item in probes).items()))
    blocker_counts = dict(sorted(Counter(
        blocker for item in probes for blocker in item.blocker_codes
    ).items()))
    scaffold_blocker_counts = dict(sorted(Counter(
        blocker
        for item in probes
        for blocker in item.contextual_scaffold_blocker_codes
    ).items()))
    product_blocker_counts = dict(sorted(Counter(
        blocker
        for item in probes
        for blocker in item.contextual_product_blocker_codes
    ).items()))
    unclassified_blocker_counts = dict(sorted(Counter(
        blocker
        for item in probes
        for blocker in item.unclassified_blocker_codes
    ).items()))
    product_only_rows = scaffold_only_rows = mixed_rows = unclassified_rows = 0
    for item in probes:
        product = set(item.contextual_product_blocker_codes)
        scaffold = set(item.contextual_scaffold_blocker_codes)
        unknown = set(item.unclassified_blocker_codes)
        if unknown:
            unclassified_rows += 1
        elif product and scaffold:
            mixed_rows += 1
        elif product:
            product_only_rows += 1
        elif scaffold:
            scaffold_only_rows += 1
    unsupported_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if "unsupported_bpmn_xml_element" in item.blocker_codes
    ))
    gated_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if "required_process_modeling_xml_element_gated" in item.blocker_codes
    ))
    unsupported_and_gated_ids = tuple(sorted(
        set(unsupported_ids) & set(gated_ids)
    ))
    event_data_association_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if (
            "xml_data_association_itemaware_invalid"
            in item.contextual_product_blocker_codes
        )
    ))
    global_conversation_shape_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if "di_shape_missing" in item.contextual_product_blocker_codes
    ))
    global_conversation_flow_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if "flow_di_missing" in item.contextual_product_blocker_codes
    ))
    contextual_product_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if item.contextual_product_blocker_codes
    ))
    contextual_product_only_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if (
            item.contextual_product_blocker_codes
            and not item.contextual_scaffold_blocker_codes
            and not item.unclassified_blocker_codes
        )
    ))
    contextual_fixture_only_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if (
            item.contextual_scaffold_blocker_codes
            and not item.contextual_product_blocker_codes
            and not item.unclassified_blocker_codes
        )
    ))
    product_blocker_evidence_ids_by_code = {
        blocker: tuple(sorted(
            item.evidence_id
            for item in probes
            if blocker in item.contextual_product_blocker_codes
        ))
        for blocker in sorted(product_blocker_counts)
    }
    scaffold_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if item.contextual_scaffold_blocker_codes
    ))
    unclassified_ids = tuple(sorted(
        item.evidence_id
        for item in probes
        if item.unclassified_blocker_codes
    ))
    exact_evidence_id_sets = {
        "unsupported_element_evidence_ids": unsupported_ids,
        "required_element_gated_evidence_ids": gated_ids,
        "unsupported_and_gated_evidence_ids": unsupported_and_gated_ids,
        "event_data_association_product_evidence_ids": (
            event_data_association_ids
        ),
        "global_conversation_di_shape_evidence_ids": (
            global_conversation_shape_ids
        ),
        "global_conversation_di_flow_evidence_ids": (
            global_conversation_flow_ids
        ),
        "contextual_product_blocked_evidence_ids": contextual_product_ids,
        "contextual_product_only_blocked_evidence_ids": (
            contextual_product_only_ids
        ),
        "contextual_fixture_only_blocked_evidence_ids": (
            contextual_fixture_only_ids
        ),
        "scaffold_blocked_evidence_ids": scaffold_ids,
        "unclassified_blocked_evidence_ids": unclassified_ids,
    }
    evidence_id_set_sha256s = {
        name: _sha256(values)
        for name, values in sorted(exact_evidence_id_sets.items())
    }
    product_census_payload = {
        "diagnostic_partition_semantics": DIAGNOSTIC_PARTITION_SEMANTICS,
        "emission_inventory_sha256": emission.inventory_sha256,
        **exact_evidence_id_sets,
        "product_blocker_evidence_ids_by_code": (
            product_blocker_evidence_ids_by_code
        ),
        "evidence_id_set_sha256s": evidence_id_set_sha256s,
    }
    product_census_sha256 = _sha256(product_census_payload)
    payload = {
        "emission_inventory_sha256": emission.inventory_sha256,
        "candidate_rows": len(probes),
        "state_counts": state_counts,
        "blocker_counts": blocker_counts,
        "scaffold_blocker_counts": scaffold_blocker_counts,
        "product_blocker_counts": product_blocker_counts,
        "unclassified_blocker_counts": unclassified_blocker_counts,
        "product_only_blocked_rows": product_only_rows,
        "scaffold_only_blocked_rows": scaffold_only_rows,
        "mixed_product_and_scaffold_blocked_rows": mixed_rows,
        "unclassified_blocked_rows": unclassified_rows,
        **product_census_payload,
        "product_census_sha256": product_census_sha256,
        "probes": [asdict(item) for item in probes],
    }
    return ProductionFixtureProbeInventory(
        diagnostic_partition_semantics=DIAGNOSTIC_PARTITION_SEMANTICS,
        emission_inventory_sha256=emission.inventory_sha256,
        candidate_rows=len(probes),
        supported_exact_canonical_roundtrip_rows=state_counts.get(
            "supported_exact_canonical_roundtrip", 0,
        ),
        supported_but_target_token_changed_rows=state_counts.get(
            "supported_but_target_token_changed", 0,
        ),
        production_preview_blocked_rows=state_counts.get(
            "production_preview_blocked", 0,
        ),
        product_only_blocked_rows=product_only_rows,
        scaffold_only_blocked_rows=scaffold_only_rows,
        mixed_product_and_scaffold_blocked_rows=mixed_rows,
        unclassified_blocked_rows=unclassified_rows,
        state_counts=MappingProxyType(state_counts),
        blocker_counts=MappingProxyType(blocker_counts),
        scaffold_blocker_counts=MappingProxyType(scaffold_blocker_counts),
        product_blocker_counts=MappingProxyType(product_blocker_counts),
        unclassified_blocker_counts=MappingProxyType(
            unclassified_blocker_counts,
        ),
        unsupported_element_evidence_ids=unsupported_ids,
        required_element_gated_evidence_ids=gated_ids,
        unsupported_and_gated_evidence_ids=unsupported_and_gated_ids,
        event_data_association_product_evidence_ids=(
            event_data_association_ids
        ),
        global_conversation_di_shape_evidence_ids=(
            global_conversation_shape_ids
        ),
        global_conversation_di_flow_evidence_ids=global_conversation_flow_ids,
        contextual_product_blocked_evidence_ids=contextual_product_ids,
        contextual_product_only_blocked_evidence_ids=(
            contextual_product_only_ids
        ),
        contextual_fixture_only_blocked_evidence_ids=(
            contextual_fixture_only_ids
        ),
        product_blocker_evidence_ids_by_code=MappingProxyType(
            product_blocker_evidence_ids_by_code,
        ),
        scaffold_blocked_evidence_ids=scaffold_ids,
        unclassified_blocked_evidence_ids=unclassified_ids,
        evidence_id_set_sha256s=MappingProxyType(evidence_id_set_sha256s),
        product_census_sha256=product_census_sha256,
        probes=probes,
        inventory_sha256=_sha256(payload),
    )
