from __future__ import annotations

"""Executable, fail-closed evidence accounting for the BPMN XSD manifest.

The XSD-derived :mod:`capability_manifest` is an inventory.  It is not, by
itself, implementation evidence.  This module adds a deliberately separate
evidence ledger with three properties:

* every manifest row receives an explicit stage requirement;
* a row can be excluded as not applicable only when that decision is
  recomputed from the pinned normative graph; and
* required stages remain missing until a registry-owned executable stage
  runner has independently revalidated the exact inputs and outputs.

No caller-supplied receipts are accepted.  Consequently the baseline remains
fail-closed and schema discovery/source-code presence cannot become proof.
"""

from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from typing import Literal, Mapping, Sequence

from .capability_manifest import (
    BpmnCapabilityManifest,
    CapabilityClass,
    capability_manifest,
)
from .semantic_rules import (
    BpmnSemanticRuleV1,
    embedded_subprocess_direct_io_rule,
)
from .xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    clark,
    normative_xsd_registry,
    split_clark,
)


EVIDENCE_REGISTRY_FORMAT_VERSION = 1

EvidenceStage = Literal["author", "persist", "export", "import", "validate", "di"]
RowKind = Literal[
    "global_element",
    "element_placement",
    "attribute_placement",
    "compositor",
    "wildcard",
]
StageState = Literal["proven", "missing", "not_applicable"]

STAGES: tuple[EvidenceStage, ...] = (
    "author",
    "persist",
    "export",
    "import",
    "validate",
    "di",
)

_EXCLUDED_CLASSES = frozenset({"excluded_choreography", "excluded_execution"})


class CapabilityEvidenceError(ValueError):
    """A receipt or manifest/evidence relationship is not trustworthy."""


@dataclass(frozen=True, slots=True)
class StageRequirement:
    stage: EvidenceStage
    required: bool
    facets: tuple[str, ...]
    justification_code: str | None = None
    justification: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceStageResult:
    stage: EvidenceStage
    state: StageState
    required_facets: tuple[str, ...]
    proven_facets: tuple[str, ...]
    receipt_ids: tuple[str, ...]
    justification_code: str | None
    justification: str | None


@dataclass(frozen=True, slots=True)
class CapabilityEvidenceRow:
    evidence_id: str
    row_kind: RowKind
    classification: CapabilityClass
    addressability: str
    source_schema: str
    source_line: int
    owner_type_qname: str | None
    subject_qname: str | None
    normatively_applicable: bool
    normative_justification_code: str | None
    normative_justification: str | None
    stages: tuple[EvidenceStageResult, ...]
    complete: bool


@dataclass(frozen=True, slots=True)
class CapabilityEvidenceRegistry:
    standard: str
    format_version: int
    schema_bundle_sha256: str
    xsd_inventory_sha256: str
    capability_manifest_sha256: str
    registry_sha256: str
    rows: tuple[CapabilityEvidenceRow, ...]
    gap_evidence_ids: tuple[str, ...]
    audit_findings: tuple[str, ...]

    @property
    def conformance_ready(self) -> bool:
        return not self.gap_evidence_ids and not self.audit_findings

    def counts(self) -> dict[str, int]:
        in_scope = tuple(
            item for item in self.rows if item.classification not in _EXCLUDED_CLASSES
        )
        applicable = tuple(item for item in in_scope if item.normatively_applicable)
        excluded = tuple(item for item in self.rows if item.classification in _EXCLUDED_CLASSES)
        return {
            "manifest_rows": len(self.rows),
            "target_excluded_rows": len(excluded),
            "in_scope_rows": len(in_scope),
            "normative_not_applicable_rows": sum(
                not item.normatively_applicable for item in in_scope
            ),
            "evidence_required_rows": len(applicable),
            "complete_evidence_rows": sum(item.complete for item in applicable),
            "residual_gap_rows": len(self.gap_evidence_ids),
        }

    def stage_counts(self) -> dict[str, dict[str, int]]:
        counts: dict[str, Counter[str]] = {stage: Counter() for stage in STAGES}
        for row in self.rows:
            if row.classification in _EXCLUDED_CLASSES:
                continue
            for result in row.stages:
                counts[result.stage][result.state] += 1
        return {
            stage: {
                "proven": values["proven"],
                "missing": values["missing"],
                "not_applicable": values["not_applicable"],
            }
            for stage, values in counts.items()
        }

    def residual_counts_by_classification_and_stage(self) -> dict[str, dict[str, int]]:
        """Expose stage gaps without collapsing an opaque XML path into DI/editability."""

        values: dict[str, Counter[str]] = {}
        for row in self.rows:
            if row.classification in _EXCLUDED_CLASSES or not row.normatively_applicable:
                continue
            current = values.setdefault(row.classification, Counter())
            current["rows"] += 1
            current["complete_rows"] += int(row.complete)
            for result in row.stages:
                if result.state == "missing":
                    current[f"missing_{result.stage}"] += 1
        return {
            classification: dict(sorted(counts.items()))
            for classification, counts in sorted(values.items())
        }


@dataclass(frozen=True, slots=True)
class NormativeApplicabilityProjection:
    """Exact executable target set derived from the pinned definitions graph."""

    proof_sha256: str
    applicable_evidence_ids: tuple[str, ...]
    not_applicable_evidence_ids_by_reason: Mapping[str, tuple[str, ...]]
    concrete_inheritance_projection: Mapping[str, tuple[str, ...]]
    abstract_validation_projection: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class _ManifestRow:
    evidence_id: str
    row_kind: RowKind
    classification: CapabilityClass
    addressability: str
    source_schema: str
    source_line: int
    owner_type_qname: str | None
    subject_qname: str | None
    abstract: bool
    manifest_item: object


def _manifest_rows(manifest: BpmnCapabilityManifest) -> tuple[_ManifestRow, ...]:
    rows: list[_ManifestRow] = []
    for item in manifest.global_elements:
        rows.append(_ManifestRow(
            evidence_id=item.evidence.evidence_id,
            row_kind="global_element",
            classification=item.classification,
            addressability=item.evidence.addressability,
            source_schema=item.source_schema,
            source_line=item.source_line,
            owner_type_qname=None,
            subject_qname=item.element_qname,
            abstract=item.abstract,
            manifest_item=item,
        ))
    for item in manifest.element_placements:
        rows.append(_ManifestRow(
            evidence_id=item.evidence.evidence_id,
            row_kind="element_placement",
            classification=item.classification,
            addressability=item.evidence.addressability,
            source_schema=item.source_schema,
            source_line=item.source_line,
            owner_type_qname=item.owner_type_qname,
            subject_qname=item.element_qname,
            abstract=item.abstract,
            manifest_item=item,
        ))
    for item in manifest.attribute_placements:
        rows.append(_ManifestRow(
            evidence_id=item.evidence.evidence_id,
            row_kind="attribute_placement",
            classification=item.classification,
            addressability=item.evidence.addressability,
            source_schema=item.source_schema,
            source_line=item.source_line,
            owner_type_qname=item.owner_type_qname,
            subject_qname=item.attribute_qname,
            abstract=False,
            manifest_item=item,
        ))
    for item in manifest.compositors:
        rows.append(_ManifestRow(
            evidence_id=item.evidence.evidence_id,
            row_kind="compositor",
            classification=item.classification,
            addressability=item.evidence.addressability,
            source_schema=item.source_schema,
            source_line=item.source_line,
            owner_type_qname=item.owner_type_qname,
            subject_qname=None,
            abstract=False,
            manifest_item=item,
        ))
    for item in manifest.wildcards:
        rows.append(_ManifestRow(
            evidence_id=item.evidence.evidence_id,
            row_kind="wildcard",
            classification=item.classification,
            addressability=item.evidence.addressability,
            source_schema=item.source_schema,
            source_line=item.source_line,
            owner_type_qname=item.owner_type_qname,
            subject_qname=None,
            abstract=False,
            manifest_item=item,
        ))
    rows.sort(key=lambda item: item.evidence_id)
    if len({item.evidence_id for item in rows}) != len(rows):
        raise CapabilityEvidenceError("Capability evidence IDs are not unique")
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class _NormativeReachability:
    reachable_global_qnames: frozenset[str]
    reachable_placement_identities: frozenset[tuple[str, str, tuple[str, ...]]]
    instantiable_owner_types: frozenset[str]
    proof_sha256: str


def _normative_reachability() -> _NormativeReachability:
    registry = normative_xsd_registry()
    inventory = registry.reachable_inventory(clark(BPMN_MODEL_NS, "definitions"))
    reachable_placements = frozenset(inventory.placement_identities)
    placement_by_identity = {
        item.identity: item for item in registry.all_effective_element_placements()
    }
    root = registry.elements[inventory.root_element_qname]
    directly_resolved_types = {
        item
        for item in (
            root.type_qname,
            *(
                placement_by_identity[identity].declared_type_qname
                for identity in reachable_placements
            ),
        )
        if item is not None
    }
    instantiable_owner_types = frozenset(
        item
        for item in directly_resolved_types
        if item not in registry.types or not registry.types[item].abstract
    )
    payload = {
        "schema_bundle_sha256": registry.bundle_sha256,
        "xsd_inventory_sha256": registry.inventory_sha256,
        "root": inventory.root_element_qname,
        "reachable_globals": sorted(inventory.global_element_qnames),
        "reachable_placements": sorted(inventory.placement_identities),
        "instantiable_owner_types": sorted(instantiable_owner_types),
    }
    proof_sha256 = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    return _NormativeReachability(
        reachable_global_qnames=frozenset(inventory.global_element_qnames),
        reachable_placement_identities=reachable_placements,
        instantiable_owner_types=instantiable_owner_types,
        proof_sha256=proof_sha256,
    )


def _normative_applicability(
    row: _ManifestRow,
    reachability: _NormativeReachability,
) -> tuple[bool, str | None, str | None]:
    if row.classification in _EXCLUDED_CLASSES:
        return (
            False,
            "outside_process_modeling_target",
            "The row belongs to the separately scoped Choreography conformance class or excluded execution behavior.",
        )
    if row.row_kind == "global_element":
        if row.subject_qname not in reachability.reachable_global_qnames:
            return (
                False,
                "unreachable_global_declaration",
                "The declaration is not reachable from bpmn:definitions through the checksum-pinned XSD grammar.",
            )
        return True, None, None
    if row.owner_type_qname not in reachability.instantiable_owner_types:
        return (
            False,
            "non_instantiable_effective_owner_context",
            "The exact effective owner type is abstract or is only an inherited XSD base and cannot occur in a definitions document.",
        )
    if row.row_kind == "element_placement":
        item = row.manifest_item
        identity = (item.element_qname, item.owner_type_qname, item.compositor_path)  # type: ignore[attr-defined]
        if identity not in reachability.reachable_placement_identities:
            return (
                False,
                "unreachable_effective_placement",
                "The exact owner/particle/substitution context is not reachable from bpmn:definitions.",
            )
        if rule := _semantic_prohibition_rule(row):
            return (
                True,
                f"semantic_prohibition:{rule.rule_id}",
                rule.provenance,
            )
    return True, None, None


def _row_declaration_anchor(row: _ManifestRow) -> tuple[object, ...]:
    """Identity of one direct XSD facet before effective-type expansion."""

    item = row.manifest_item
    if row.row_kind == "element_placement":
        return (
            row.row_kind,
            row.source_schema,
            row.source_line,
            getattr(item, "declaring_owner_type_qname"),
            getattr(item, "particle_element_qname"),
        )
    if row.row_kind == "attribute_placement":
        return (
            row.row_kind,
            row.source_schema,
            row.source_line,
            getattr(item, "declaring_owner_type_qname"),
            row.subject_qname,
        )
    if row.row_kind == "compositor":
        return (
            row.row_kind,
            row.source_schema,
            row.source_line,
            getattr(item, "declaring_owner_type_qname"),
            getattr(item, "kind"),
        )
    if row.row_kind == "wildcard":
        return (
            row.row_kind,
            row.source_schema,
            row.source_line,
            getattr(item, "declaring_owner_type_qname"),
            getattr(item, "kind"),
        )
    return (row.row_kind, row.source_schema, row.source_line, row.subject_qname)


def _is_derived_from(type_qname: str, base_qname: str) -> bool:
    registry = normative_xsd_registry()
    seen: set[str] = set()
    current: str | None = type_qname
    while current and current in registry.types and current not in seen:
        if current == base_qname:
            return True
        seen.add(current)
        current = registry.types[current].base_type_qname
    return False


def _semantic_prohibition_rule(
    row: _ManifestRow,
) -> BpmnSemanticRuleV1 | None:
    if row.row_kind != "element_placement" or row.owner_type_qname is None:
        return None
    rule = embedded_subprocess_direct_io_rule()
    if (
        row.subject_qname in rule.child_element_qnames
        and _is_derived_from(row.owner_type_qname, rule.owner_base_type_qname)
    ):
        return rule
    return None


def _concrete_inheritance_projection(
    rows: Sequence[_ManifestRow],
    reachability: _NormativeReachability,
) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """Prove N/A abstract/base-owner rows are not hiding concrete facets.

    The manifest expands every inherited declaration once for the abstract
    base owner and once for every concrete derived owner.  Only the latter can
    occur in a BPMN document.  This projection binds each N/A base-owner row
    to the exact applicable rows carrying that same direct XSD facet.
    """

    applicability = {
        row.evidence_id: _normative_applicability(row, reachability)[0]
        for row in rows
    }
    by_anchor: dict[tuple[object, ...], list[_ManifestRow]] = {}
    for row in rows:
        by_anchor.setdefault(_row_declaration_anchor(row), []).append(row)
    projection: dict[str, tuple[str, ...]] = {}
    findings: list[str] = []
    for row in rows:
        applicable, reason, _message = _normative_applicability(row, reachability)
        if applicable or reason != "non_instantiable_effective_owner_context":
            continue
        owner = row.owner_type_qname
        if owner is None:
            continue
        concrete_descendants = {
            item
            for item in reachability.instantiable_owner_types
            if item != owner and _is_derived_from(item, owner)
        }
        if not concrete_descendants:
            continue
        counterparts = tuple(sorted(
            candidate.evidence_id
            for candidate in by_anchor[_row_declaration_anchor(row)]
            if candidate.owner_type_qname in concrete_descendants
            and applicability[candidate.evidence_id]
        ))
        if not counterparts:
            findings.append(f"abstract_owner_facet_has_no_concrete_projection:{row.evidence_id}")
            continue
        projection[row.evidence_id] = counterparts
    return projection, tuple(sorted(findings))


def _abstract_validation_projection(
    rows: Sequence[_ManifestRow],
    reachability: _NormativeReachability,
) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """Bind each reachable abstract row to valid concrete alternatives.

    Abstract heads are not author/persist/import/export/DI constructs, but the
    validator must reject their direct instantiation and accept a concrete
    substitution member (or, for a local abstract type, a legal ``xsi:type``).
    """

    registry = normative_xsd_registry()
    projection: dict[str, tuple[str, ...]] = {}
    findings: list[str] = []
    globals_by_qname = {
        row.subject_qname: row
        for row in rows
        if row.row_kind == "global_element" and row.subject_qname is not None
    }
    for row in rows:
        if not row.abstract or row.classification in _EXCLUDED_CLASSES:
            continue
        applicable, _reason, _message = _normative_applicability(row, reachability)
        if not applicable:
            continue
        targets: set[str] = set()
        if row.row_kind == "global_element":
            declared_type = getattr(row.manifest_item, "declared_type_qname", None)
            substitution_targets = {
                candidate.evidence_id
                for qname in reachability.reachable_global_qnames
                if (candidate := globals_by_qname.get(qname)) is not None
                and not candidate.abstract
                and candidate.classification not in _EXCLUDED_CLASSES
                and row.subject_qname in registry.substitution_chain(qname)
            }
            targets.update(substitution_targets)
            if not targets:
                targets.update(
                    f"xsi-type:{type_qname}"
                    for type_qname in reachability.instantiable_owner_types
                    if declared_type and _is_derived_from(type_qname, declared_type)
                )
        elif row.row_kind == "element_placement":
            item = row.manifest_item
            for candidate in rows:
                if candidate.row_kind != "element_placement" or candidate.abstract:
                    continue
                if candidate.classification in _EXCLUDED_CLASSES:
                    continue
                candidate_item = candidate.manifest_item
                identity = (
                    candidate_item.element_qname,
                    candidate_item.owner_type_qname,
                    candidate_item.compositor_path,
                )
                if (
                    candidate_item.owner_type_qname == item.owner_type_qname
                    and candidate.source_schema == row.source_schema
                    and candidate.source_line == row.source_line
                    and identity in reachability.reachable_placement_identities
                    and row.subject_qname in registry.substitution_chain(
                        candidate.subject_qname or ""
                    )
                ):
                    targets.add(candidate.evidence_id)
            if not targets:
                declared_type = getattr(item, "declared_type_qname", None)
                targets.update(
                    f"xsi-type:{type_qname}"
                    for type_qname in reachability.instantiable_owner_types
                    if declared_type and _is_derived_from(type_qname, declared_type)
                )
        if not targets:
            findings.append(f"abstract_row_has_no_concrete_validation_target:{row.evidence_id}")
        else:
            projection[row.evidence_id] = tuple(sorted(targets))
    return projection, tuple(sorted(findings))


@lru_cache(maxsize=1)
def normative_applicability_projection() -> NormativeApplicabilityProjection:
    source = capability_manifest()
    rows = _manifest_rows(source)
    reachability = _normative_reachability()
    applicable: list[str] = []
    by_reason: dict[str, list[str]] = {}
    for row in rows:
        is_applicable, reason, _justification = _normative_applicability(row, reachability)
        if is_applicable:
            applicable.append(row.evidence_id)
        else:
            by_reason.setdefault(reason or "unspecified", []).append(row.evidence_id)
    inheritance, findings = _concrete_inheritance_projection(rows, reachability)
    if findings:
        raise CapabilityEvidenceError(
            "Normative applicability lost inherited concrete facets: " + ", ".join(findings)
        )
    abstract_validation, abstract_findings = _abstract_validation_projection(rows, reachability)
    if abstract_findings:
        raise CapabilityEvidenceError(
            "Abstract validation projection is incomplete: " + ", ".join(abstract_findings)
        )
    payload = {
        "manifest_sha256": source.manifest_sha256,
        "reachability_sha256": reachability.proof_sha256,
        "applicable": sorted(applicable),
        "not_applicable_by_reason": {
            key: sorted(values) for key, values in sorted(by_reason.items())
        },
        "concrete_inheritance_projection": {
            key: list(values) for key, values in sorted(inheritance.items())
        },
        "abstract_validation_projection": {
            key: list(values) for key, values in sorted(abstract_validation.items())
        },
    }
    proof_sha256 = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    return NormativeApplicabilityProjection(
        proof_sha256=proof_sha256,
        applicable_evidence_ids=tuple(sorted(applicable)),
        not_applicable_evidence_ids_by_reason={
            key: tuple(sorted(values)) for key, values in sorted(by_reason.items())
        },
        concrete_inheritance_projection=dict(sorted(inheritance.items())),
        abstract_validation_projection=dict(sorted(abstract_validation.items())),
    )


_DI_NAMESPACES = frozenset({BPMN_DI_NS, OMG_DC_NS, OMG_DI_NS})
_DI_SEMANTIC_ELEMENTS = frozenset({
    "cancelEventDefinition", "compensateEventDefinition", "conditionalEventDefinition",
    "errorEventDefinition", "escalationEventDefinition", "linkEventDefinition",
    "messageEventDefinition", "multiInstanceLoopCharacteristics", "signalEventDefinition",
    "standardLoopCharacteristics", "terminateEventDefinition", "timerEventDefinition",
})
_DI_SEMANTIC_ATTRIBUTES = frozenset({
    "associationDirection", "behavior", "cancelActivity", "default", "eventGatewayType",
    "gatewayDirection", "instantiate", "isCollection", "isForCompensation",
    "isInterrupting", "isSequential", "isUnlimited", "loopType", "parallelMultiple",
    "testBefore", "triggeredByEvent",
})


def _di_required(row: _ManifestRow) -> bool:
    subject_namespace, subject_local = split_clark(row.subject_qname or "")
    owner_namespace, _owner_local = split_clark(row.owner_type_qname or "")
    if subject_namespace in _DI_NAMESPACES or owner_namespace in _DI_NAMESPACES:
        return True
    if row.row_kind == "attribute_placement" and subject_local in _DI_SEMANTIC_ATTRIBUTES:
        return True
    if (
        row.row_kind in {"global_element", "element_placement"}
        and subject_local in _DI_SEMANTIC_ELEMENTS
    ):
        return True
    if row.row_kind not in {"global_element", "element_placement"}:
        return False
    if row.classification == "native_visual":
        return True
    return (
        row.row_kind == "element_placement"
        and row.subject_qname == clark(BPMN_MODEL_NS, "collaboration")
    )


def _base_facets(row: _ManifestRow, stage: EvidenceStage) -> set[str]:
    exact = {
        "global_element": "exact_global_declaration_exercised",
        "element_placement": "exact_owner_particle_context_exercised",
        "attribute_placement": "exact_owner_attribute_context_exercised",
        "compositor": "exact_owner_compositor_context_exercised",
        "wildcard": "exact_owner_wildcard_context_exercised",
    }[row.row_kind]
    facets = {exact}
    if row.addressability == "owner_semantic_key_and_ordinal":
        facets.add("bpmn_edge_semantic_key_and_waypoint_ordinal_bound")
    if row.addressability == "normative_occurrence_key":
        facets.update({
            "normative_occurrence_key_bound",
            "checksum_bound_owner_particle_placement_resolved",
        })
    if stage == "author":
        facets.add("valid_fixture_authored_through_public_contract")
    elif stage == "persist":
        facets.update({"atomic_store_reload", "semantic_hash_equal"})
    elif stage == "export":
        facets.update({"canonical_standard_xml_emitted", "semantic_hash_equal"})
    elif stage == "import":
        facets.update({"extension_free_standard_xml_accepted", "semantic_hash_equal"})
    elif stage == "validate":
        facets.update({"positive_fixture_accepted", "invalid_context_rejected"})
    elif stage == "di":
        facets.update({"semantic_di_reference_exact", "geometry_and_routing_valid"})
    return facets


def _validation_facets(row: _ManifestRow) -> set[str]:
    item = row.manifest_item
    facets: set[str] = set()
    if row.row_kind == "element_placement":
        if getattr(item, "context_required", False):
            facets.add("required_context_omission_rejected")
        if getattr(item, "max_occurs", "1") != "unbounded":
            facets.add("maximum_cardinality_enforced")
        if getattr(item, "fixed", None) is not None:
            facets.add("fixed_value_enforced")
        if getattr(item, "nillable", False):
            facets.add("nil_semantics_round_trip")
        if getattr(item, "via_substitution", False):
            facets.add("substitution_member_resolved")
    elif row.row_kind == "attribute_placement":
        if getattr(item, "use", "optional") == "required":
            facets.add("required_attribute_omission_rejected")
        if getattr(item, "fixed", None) is not None:
            facets.add("fixed_value_enforced")
        if getattr(item, "enum_is_exhaustive", False):
            facets.add("invalid_enum_value_rejected")
        if getattr(item, "default", None) is not None:
            facets.add("default_value_semantics_preserved")
    elif row.row_kind == "compositor":
        semantics = getattr(item, "semantics", None)
        branches = tuple(getattr(item, "branches", ()))
        if semantics == "ordered" and len(branches) > 1:
            facets.add("invalid_sequence_order_rejected")
        elif semantics == "exclusive":
            facets.add("invalid_choice_combination_rejected")
        if getattr(item, "max_occurs", "1") != "unbounded":
            facets.add("compositor_cardinality_enforced")
        for branch in branches:
            facets.add(f"branch_exercised:{branch.branch_id}")
    elif row.row_kind == "wildcard":
        facets.update({
            "namespace_constraint_enforced",
            "process_contents_policy_enforced",
        })
    return facets


def _requirements(
    row: _ManifestRow,
    *,
    normatively_applicable: bool,
    justification_code: str | None,
    justification: str | None,
) -> tuple[StageRequirement, ...]:
    if not normatively_applicable:
        return tuple(
            StageRequirement(
                stage=stage,
                required=False,
                facets=(),
                justification_code=justification_code,
                justification=justification,
            )
            for stage in STAGES
        )
    if rule := _semantic_prohibition_rule(row):
        return tuple(
            StageRequirement(
                stage=stage,
                required=stage == "validate",
                facets=(
                    (
                        "exact_forbidden_child_occurrence_bound",
                        "concrete_and_xsi_type_owner_forms_rejected",
                        "shared_normative_rule_id_bound",
                    )
                    if stage == "validate" else ()
                ),
                justification_code=(
                    None
                    if stage == "validate"
                    else f"semantic_prohibition:{rule.rule_id}"
                ),
                justification=(
                    None if stage == "validate" else rule.provenance
                ),
            )
            for stage in STAGES
        )
    if row.abstract and row.row_kind in {"global_element", "element_placement"}:
        return tuple(
            StageRequirement(
                stage=stage,
                required=stage == "validate",
                facets=(
                    (
                        "abstract_head_direct_instance_rejected",
                        "concrete_substitution_or_xsi_type_accepted",
                    )
                    if stage == "validate" else ()
                ),
                justification_code=(
                    None if stage == "validate" else "abstract_construct_not_instantiable"
                ),
                justification=(
                    None
                    if stage == "validate"
                    else (
                        "The exact abstract declaration cannot be instantiated; only its rejection "
                        "and a concrete substitution/xsi:type acceptance require evidence."
                    )
                ),
            )
            for stage in STAGES
        )
    values: list[StageRequirement] = []
    for stage in STAGES:
        if stage == "di" and not _di_required(row):
            values.append(StageRequirement(
                stage=stage,
                required=False,
                facets=(),
                justification_code="di_not_applicable_to_exact_row",
                justification=(
                    "This exact schema row has no independent BPMN DI shape/edge; "
                    "DI evidence is carried by its owning visible construct."
                ),
            ))
            continue
        facets = _base_facets(row, stage)
        if stage == "validate":
            facets.update(_validation_facets(row))
        values.append(StageRequirement(
            stage=stage,
            required=True,
            facets=tuple(sorted(facets)),
        ))
    return tuple(values)


def _audit_manifest_relationships(rows: Sequence[_ManifestRow]) -> tuple[str, ...]:
    findings: list[str] = []
    for row in rows:
        if row.source_line <= 0 or not row.source_schema.endswith(".xsd"):
            findings.append(f"source_anchor_invalid:{row.evidence_id}")
        if row.classification in _EXCLUDED_CLASSES and row.addressability != "excluded":
            findings.append(f"excluded_row_addressable:{row.evidence_id}")
        if row.classification == "infrastructure" and row.addressability != "infrastructure_only":
            findings.append(f"infrastructure_row_addressability_invalid:{row.evidence_id}")
        # The only native schema-only declarations in the current bundle are
        # dc:Point and its attributes.  Their exact global context is
        # unreachable; any *applicable* native schema-only row is a defect.
    return tuple(sorted(set(findings)))


@lru_cache(maxsize=1)
def capability_evidence_registry() -> CapabilityEvidenceRegistry:
    """Build the immutable baseline ledger; caller-supplied proof is impossible."""

    source = capability_manifest()
    manifest_rows = _manifest_rows(source)
    reachability = _normative_reachability()
    evidence_rows: list[CapabilityEvidenceRow] = []
    for row in manifest_rows:
        applicable, justification_code, justification = _normative_applicability(
            row, reachability,
        )
        stage_results = tuple(
            EvidenceStageResult(
                stage=requirement.stage,
                state="missing" if requirement.required else "not_applicable",
                required_facets=requirement.facets,
                proven_facets=(),
                receipt_ids=(),
                justification_code=requirement.justification_code,
                justification=requirement.justification,
            )
            for requirement in _requirements(
                row,
                normatively_applicable=applicable,
                justification_code=justification_code,
                justification=justification,
            )
        )
        evidence_rows.append(CapabilityEvidenceRow(
            evidence_id=row.evidence_id,
            row_kind=row.row_kind,
            classification=row.classification,
            addressability=row.addressability,
            source_schema=row.source_schema,
            source_line=row.source_line,
            owner_type_qname=row.owner_type_qname,
            subject_qname=row.subject_qname,
            normatively_applicable=applicable,
            normative_justification_code=justification_code,
            normative_justification=justification,
            stages=stage_results,
            complete=all(item.state != "missing" for item in stage_results),
        ))

    audit_findings = list(_audit_manifest_relationships(manifest_rows))
    _inheritance_projection, inheritance_findings = _concrete_inheritance_projection(
        manifest_rows, reachability,
    )
    audit_findings.extend(inheritance_findings)
    _abstract_projection, abstract_findings = _abstract_validation_projection(
        manifest_rows, reachability,
    )
    audit_findings.extend(abstract_findings)
    for item in evidence_rows:
        if (
            item.normatively_applicable
            and item.classification == "native_visual"
            and item.addressability == "schema_only"
        ):
            audit_findings.append(f"applicable_native_row_schema_only:{item.evidence_id}")
    gaps = tuple(sorted(
        item.evidence_id
        for item in evidence_rows
        if item.classification not in _EXCLUDED_CLASSES
        and item.normatively_applicable
        and not item.complete
    ))
    payload = {
        "format_version": EVIDENCE_REGISTRY_FORMAT_VERSION,
        "schema_bundle_sha256": source.schema_bundle_sha256,
        "xsd_inventory_sha256": source.xsd_inventory_sha256,
        "capability_manifest_sha256": source.manifest_sha256,
        "normative_reachability_sha256": reachability.proof_sha256,
        "rows": [asdict(item) for item in evidence_rows],
        "gap_evidence_ids": gaps,
        "audit_findings": sorted(set(audit_findings)),
    }
    registry_sha256 = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    return CapabilityEvidenceRegistry(
        standard=source.standard,
        format_version=EVIDENCE_REGISTRY_FORMAT_VERSION,
        schema_bundle_sha256=source.schema_bundle_sha256,
        xsd_inventory_sha256=source.xsd_inventory_sha256,
        capability_manifest_sha256=source.manifest_sha256,
        registry_sha256=registry_sha256,
        rows=tuple(evidence_rows),
        gap_evidence_ids=gaps,
        audit_findings=tuple(sorted(set(audit_findings))),
    )


def capability_evidence_registry_json() -> dict[str, object]:
    registry = capability_evidence_registry()
    return {
        "standard": registry.standard,
        "format_version": registry.format_version,
        "schema_bundle_sha256": registry.schema_bundle_sha256,
        "xsd_inventory_sha256": registry.xsd_inventory_sha256,
        "capability_manifest_sha256": registry.capability_manifest_sha256,
        "registry_sha256": registry.registry_sha256,
        "counts": registry.counts(),
        "stage_counts": registry.stage_counts(),
        "residual_counts_by_classification_and_stage": (
            registry.residual_counts_by_classification_and_stage()
        ),
        "conformance_ready": registry.conformance_ready,
        "gap_evidence_ids": list(registry.gap_evidence_ids),
        "audit_findings": list(registry.audit_findings),
        "rows": [asdict(item) for item in registry.rows],
    }


def capability_evidence_status() -> dict[str, object]:
    """Compact, receipt-free runtime status for the public conformance gate.

    Runtime/user input cannot supply evidence receipts.  Executable receipts
    belong to build/release tests; this adapter always evaluates the checked-in
    baseline and therefore cannot be influenced through an API request.
    """

    registry = capability_evidence_registry()
    projection = normative_applicability_projection()
    return {
        "ready": registry.conformance_ready,
        "registry_sha256": registry.registry_sha256,
        "normative_applicability_sha256": projection.proof_sha256,
        "capability_manifest_sha256": registry.capability_manifest_sha256,
        "counts": registry.counts(),
        "stage_counts": registry.stage_counts(),
        "residual_counts_by_classification_and_stage": (
            registry.residual_counts_by_classification_and_stage()
        ),
        "gap_evidence_count": len(registry.gap_evidence_ids),
        "audit_findings": list(registry.audit_findings),
        "runtime_receipts_accepted": False,
    }
