from __future__ import annotations

"""Schema-derived planning for exact BPMN capability fixtures.

This module does not claim implementation evidence.  It deterministically maps
every residual exact row to a minimal non-choreography ``Definitions`` ancestry
path, its positive token blueprint, row-derived negative mutations, and the
current concrete addressability blocker.  Later executable synthesizers can
consume these plans, but a plan never reduces the runtime evidence ledger.
"""

from collections import Counter, deque
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from typing import Literal, Mapping

from .capability_builtin_coverage import builtin_coverage_registry
from .capability_evidence_registry import (
    capability_evidence_registry,
    normative_applicability_projection,
)
from .capability_manifest import capability_manifest
from .xsd_registry import (
    BPMN_MODEL_NS,
    XsdEffectiveElementPlacement,
    clark,
    normative_xsd_registry,
)


SynthesisDisposition = Literal[
    "abstract_validation_only",
    "addressable_schema_probe_candidate",
    "blocked_generated_without_semantic_anchor",
    "blocked_schema_only_codec",
    "blocked_infrastructure_only",
]


@dataclass(frozen=True, slots=True)
class SchemaAncestorStep:
    owner_type_qname: str
    element_qname: str
    declared_type_qname: str | None
    instance_type_qname: str | None
    compositor_path: tuple[str, ...]
    via_substitution: bool
    xsi_type_qname: str | None


@dataclass(frozen=True, slots=True)
class PositiveTokenBlueprint:
    token_kind: str
    owner_type_qname: str | None
    subject_qname: str | None
    compositor_path: tuple[str, ...]
    value_strategy: str | None
    exact_branch_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SchemaFixtureSynthesisPlan:
    evidence_id: str
    row_kind: str
    classification: str
    addressability: str
    disposition: SynthesisDisposition
    owner_type_qname: str | None
    subject_qname: str | None
    ancestor_steps: tuple[SchemaAncestorStep, ...]
    target_element_step: SchemaAncestorStep | None
    positive_token: PositiveTokenBlueprint
    negative_mutation_codes: tuple[str, ...]
    synthesis_requirement_codes: tuple[str, ...]
    addressability_blocker_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SchemaFixtureSynthesisInventory:
    capability_manifest_sha256: str
    evidence_registry_sha256: str
    builtin_coverage_registry_sha256: str
    residual_evidence_rows: int
    concrete_positive_plan_rows: int
    abstract_validation_only_rows: int
    owner_path_count: int
    owner_path_max_depth: int
    disposition_counts: Mapping[str, int]
    blocker_counts: Mapping[str, int]
    plans: tuple[SchemaFixtureSynthesisPlan, ...]
    inventory_sha256: str


def _sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()


def _type_descendants() -> Mapping[str, tuple[str, ...]]:
    registry = normative_xsd_registry()
    direct: dict[str, list[str]] = {qname: [] for qname in registry.types}
    for qname, definition in registry.types.items():
        if definition.base_type_qname in direct:
            direct[definition.base_type_qname].append(qname)
    values: dict[str, tuple[str, ...]] = {}
    for root in registry.types:
        found: set[str] = set()
        pending = list(direct[root])
        while pending:
            current = pending.pop()
            if current in found:
                continue
            found.add(current)
            pending.extend(direct[current])
        values[root] = tuple(sorted(found))
    return values


def _placement_manifest_items() -> Mapping[
    tuple[str, str, tuple[str, ...]], object
]:
    return {
        (item.owner_type_qname, item.element_qname, item.compositor_path): item
        for item in capability_manifest().element_placements
    }


def _placement_is_in_process_target(
    placement: XsdEffectiveElementPlacement,
    placement_items: Mapping[tuple[str, str, tuple[str, ...]], object],
) -> bool:
    item = placement_items.get((
        placement.owner_type_qname,
        placement.element_qname,
        placement.compositor_path,
    ))
    return bool(
        item is not None
        and getattr(item, "classification")
        not in {"excluded_choreography", "excluded_execution"}
    )


@lru_cache(maxsize=1)
def minimal_owner_paths() -> Mapping[str, tuple[SchemaAncestorStep, ...]]:
    """Shortest legal non-choreography path from Definitions to each type."""

    registry = normative_xsd_registry()
    manifest = capability_manifest()
    placement_items = _placement_manifest_items()
    type_classifications = {
        item.declared_type_qname: item.classification
        for item in manifest.global_elements
        if item.declared_type_qname is not None
    }
    descendants = _type_descendants()
    root_type = registry.element_type(clark(BPMN_MODEL_NS, "definitions"))
    if root_type is None:
        raise AssertionError("Pinned schema has no tDefinitions root type")
    paths: dict[str, tuple[SchemaAncestorStep, ...]] = {root_type: ()}
    pending: deque[str] = deque((root_type,))
    while pending:
        owner_type = pending.popleft()
        candidates: list[SchemaAncestorStep] = []
        for placement in registry.effective_element_placements(owner_type):
            if placement.abstract or not _placement_is_in_process_target(
                placement, placement_items,
            ):
                continue
            instance_types: list[tuple[str, str | None]] = []
            declared_type = placement.declared_type_qname
            if (
                declared_type in registry.types
                and not registry.types[declared_type].abstract
            ):
                instance_types.append((declared_type, None))
            for derived_type in descendants.get(declared_type or "", ()):
                if not registry.types[derived_type].abstract:
                    instance_types.append((derived_type, derived_type))
            for instance_type, xsi_type in instance_types:
                if type_classifications.get(instance_type) in {
                    "excluded_choreography",
                    "excluded_execution",
                }:
                    continue
                candidates.append(SchemaAncestorStep(
                    owner_type_qname=owner_type,
                    element_qname=placement.element_qname,
                    declared_type_qname=declared_type,
                    instance_type_qname=instance_type,
                    compositor_path=placement.compositor_path,
                    via_substitution=placement.via_substitution,
                    xsi_type_qname=xsi_type,
                ))
        for step in sorted(
            candidates,
            key=lambda item: (
                item.xsi_type_qname is not None,
                item.via_substitution,
                item.element_qname,
                item.instance_type_qname,
                item.compositor_path,
            ),
        ):
            if step.instance_type_qname in paths:
                continue
            paths[step.instance_type_qname] = (*paths[owner_type], step)
            pending.append(step.instance_type_qname)
    return dict(sorted(paths.items()))


def _manifest_item_by_evidence_id() -> Mapping[str, object]:
    manifest = capability_manifest()
    return {
        item.evidence.evidence_id: item
        for collection in (
            manifest.global_elements,
            manifest.element_placements,
            manifest.attribute_placements,
            manifest.compositors,
            manifest.wildcards,
        )
        for item in collection
    }


def _row_kind_by_evidence_id() -> Mapping[str, str]:
    manifest = capability_manifest()
    return {
        **{item.evidence.evidence_id: "global_element" for item in manifest.global_elements},
        **{item.evidence.evidence_id: "element_placement" for item in manifest.element_placements},
        **{item.evidence.evidence_id: "attribute_placement" for item in manifest.attribute_placements},
        **{item.evidence.evidence_id: "compositor" for item in manifest.compositors},
        **{item.evidence.evidence_id: "wildcard" for item in manifest.wildcards},
    }


def _target_element_step(item: object) -> SchemaAncestorStep:
    registry = normative_xsd_registry()
    owner_type = str(getattr(item, "owner_type_qname"))
    target = next(
        placement
        for placement in registry.effective_element_placements(owner_type)
        if placement.element_qname == getattr(item, "element_qname")
        and placement.compositor_path == getattr(item, "compositor_path")
    )
    declared_type = target.declared_type_qname
    return SchemaAncestorStep(
        owner_type_qname=owner_type,
        element_qname=target.element_qname,
        declared_type_qname=declared_type,
        instance_type_qname=declared_type,
        compositor_path=target.compositor_path,
        via_substitution=target.via_substitution,
        xsi_type_qname=None,
    )


def _global_target_path(item: object) -> tuple[
    tuple[SchemaAncestorStep, ...], SchemaAncestorStep | None
]:
    registry = normative_xsd_registry()
    qname = str(getattr(item, "element_qname"))
    if qname == clark(BPMN_MODEL_NS, "definitions"):
        return (), None
    paths = minimal_owner_paths()
    candidates: list[tuple[tuple[SchemaAncestorStep, ...], SchemaAncestorStep]] = []
    for owner_type in sorted(paths):
        for placement in registry.effective_element_placements(owner_type):
            if (
                placement.element_qname != qname
                or placement.abstract
                or (
                    placement.particle.declaration_kind != "ref"
                    and not placement.via_substitution
                )
            ):
                continue
            declared_type = placement.declared_type_qname
            if (
                declared_type in registry.types
                and registry.types[declared_type].abstract
            ):
                continue
            step = SchemaAncestorStep(
                owner_type_qname=owner_type,
                element_qname=qname,
                declared_type_qname=declared_type,
                instance_type_qname=declared_type,
                compositor_path=placement.compositor_path,
                via_substitution=placement.via_substitution,
                xsi_type_qname=None,
            )
            candidates.append((paths[owner_type], step))
    if not candidates:
        raise AssertionError(
            f"Applicable global declaration {qname} has no concrete reference path"
        )
    return min(
        candidates,
        key=lambda value: (
            len(value[0]), value[1].via_substitution,
            value[1].owner_type_qname, value[1].compositor_path,
        ),
    )


def _disposition(addressability: str, *, abstract: bool) -> SynthesisDisposition:
    if abstract:
        return "abstract_validation_only"
    return {
        "semantic_key": "addressable_schema_probe_candidate",
        "owner_semantic_key_and_ordinal": "addressable_schema_probe_candidate",
        "normative_occurrence_key": "addressable_schema_probe_candidate",
        "generated_without_semantic_anchor": (
            "blocked_generated_without_semantic_anchor"
        ),
        "schema_only": "blocked_schema_only_codec",
        "infrastructure_only": "blocked_infrastructure_only",
    }[addressability]  # type: ignore[return-value]


def _addressability_blockers(addressability: str, *, abstract: bool) -> tuple[str, ...]:
    if abstract or addressability in {
        "semantic_key", "owner_semantic_key_and_ordinal",
        "normative_occurrence_key",
    }:
        return ()
    return ({
        "generated_without_semantic_anchor": "missing_independent_generated_binding_anchor",
        "schema_only": "missing_lossless_import_codec_addressability",
        "infrastructure_only": "missing_independently_addressable_infrastructure_anchor",
    }[addressability],)


def _negative_mutations(row_kind: str, item: object, *, abstract: bool) -> tuple[str, ...]:
    if abstract:
        return (
            "direct_abstract_instance_rejected",
            "exact_concrete_substitution_or_xsi_type_accepted",
        )
    if row_kind == "global_element":
        return ("global_declaration_wrong_context_rejected",)
    if row_kind == "element_placement":
        values = ["exact_element_wrong_owner_rejected"]
        if str(getattr(item, "contextual_max_occurs")) != "unbounded":
            values.append("exact_maximum_cardinality_plus_one_rejected")
        if bool(getattr(item, "context_required")):
            values.append("exact_required_occurrence_omission_rejected")
        return tuple(values)
    if row_kind == "attribute_placement":
        values = ["exact_attribute_wrong_owner_rejected"]
        if str(getattr(item, "use")) == "required":
            values.append("exact_required_attribute_omission_rejected")
        if getattr(item, "fixed") is not None:
            values.append("exact_fixed_attribute_value_mutation_rejected")
        if bool(getattr(item, "enum_is_exhaustive")):
            values.append("exact_out_of_enumeration_value_rejected")
        return tuple(values)
    if row_kind == "compositor":
        values = [f"exact_{getattr(item, 'semantics')}_branch_semantics_exercised"]
        if str(getattr(item, "max_occurs")) != "unbounded":
            values.append("exact_compositor_maximum_plus_one_rejected")
        if str(getattr(item, "min_occurs")) != "0":
            values.append("exact_compositor_required_omission_rejected")
        return tuple(values)
    values = ["exact_wildcard_namespace_violation_rejected"]
    if str(getattr(item, "process_contents")) == "strict":
        values.append("exact_strict_wildcard_unknown_declaration_rejected")
    return tuple(values)


def _synthesis_requirements(row_kind: str, item: object, *, di_required: bool) -> tuple[str, ...]:
    values = {
        "global_element": ["global_reference_occurrence_emission"],
        "element_placement": ["exact_owner_particle_emission", "minimal_required_descendant_completion"],
        "attribute_placement": ["schema_datatype_value_synthesis"],
        "compositor": ["every_exact_branch_fixture_synthesis", "compositor_order_and_cardinality_mutation"],
        "wildcard": ["namespace_constraint_payload_synthesis", "wildcard_process_contents_mutation"],
    }[row_kind]
    if row_kind == "attribute_placement" and (
        str(getattr(item, "attribute_qname")).endswith("Ref")
        or str(getattr(item, "declared_type_qname")).endswith("QName")
    ):
        values.append("reference_target_graph_synthesis")
    if di_required:
        values.append("semantic_to_di_fixture_derivation")
    values.extend((
        "public_database_version_export_import_reload_pipeline",
        "source_first_second_exact_token_value_equivalence",
    ))
    return tuple(values)


@lru_cache(maxsize=1)
def schema_fixture_synthesis_inventory() -> SchemaFixtureSynthesisInventory:
    manifest = capability_manifest()
    evidence = capability_evidence_registry()
    builtin = builtin_coverage_registry()
    applicability = normative_applicability_projection()
    abstract_ids = set(applicability.abstract_validation_projection)
    covered_ids = set(builtin.covered_evidence_ids)
    items = _manifest_item_by_evidence_id()
    row_kinds = _row_kind_by_evidence_id()
    owner_paths = minimal_owner_paths()
    plans: list[SchemaFixtureSynthesisPlan] = []
    for row in evidence.rows:
        if (
            not row.normatively_applicable
            or row.classification in {"excluded_choreography", "excluded_execution"}
            or row.evidence_id in covered_ids
        ):
            continue
        item = items[row.evidence_id]
        row_kind = row_kinds[row.evidence_id]
        abstract = row.evidence_id in abstract_ids
        ancestor_steps: tuple[SchemaAncestorStep, ...] = ()
        target_step: SchemaAncestorStep | None = None
        if not abstract:
            if row_kind == "global_element":
                ancestor_steps, target_step = _global_target_path(item)
            else:
                if row.owner_type_qname not in owner_paths:
                    raise AssertionError(
                        f"Applicable exact owner has no Definitions path: {row.evidence_id}"
                    )
                ancestor_steps = owner_paths[row.owner_type_qname]
                if row_kind == "element_placement":
                    target_step = _target_element_step(item)
        required_stages = {
            stage.stage for stage in row.stages if stage.state != "not_applicable"
        }
        compositor_path = tuple(getattr(item, "compositor_path", ()))
        positive_token = PositiveTokenBlueprint(
            token_kind=row_kind,
            owner_type_qname=row.owner_type_qname,
            subject_qname=row.subject_qname,
            compositor_path=compositor_path,
            value_strategy=(
                "fixed_then_enum_then_type_minimal"
                if row_kind == "attribute_placement" else None
            ),
            exact_branch_ids=tuple(
                branch.branch_id for branch in getattr(item, "branches", ())
            ),
        )
        plans.append(SchemaFixtureSynthesisPlan(
            evidence_id=row.evidence_id,
            row_kind=row_kind,
            classification=row.classification,
            addressability=row.addressability,
            disposition=_disposition(row.addressability, abstract=abstract),
            owner_type_qname=row.owner_type_qname,
            subject_qname=row.subject_qname,
            ancestor_steps=ancestor_steps,
            target_element_step=target_step,
            positive_token=positive_token,
            negative_mutation_codes=_negative_mutations(
                row_kind, item, abstract=abstract,
            ),
            synthesis_requirement_codes=_synthesis_requirements(
                row_kind, item, di_required="di" in required_stages,
            ),
            addressability_blocker_codes=_addressability_blockers(
                row.addressability, abstract=abstract,
            ),
        ))
    plans.sort(key=lambda item: item.evidence_id)
    disposition_counts = dict(sorted(Counter(
        item.disposition for item in plans
    ).items()))
    blocker_counts = dict(sorted(Counter(
        blocker
        for item in plans
        for blocker in item.addressability_blocker_codes
    ).items()))
    concrete = [
        item for item in plans if item.disposition != "abstract_validation_only"
    ]
    payload = {
        "capability_manifest_sha256": manifest.manifest_sha256,
        "evidence_registry_sha256": evidence.registry_sha256,
        "builtin_coverage_registry_sha256": builtin.registry_sha256,
        "residual_evidence_rows": len(plans),
        "concrete_positive_plan_rows": len(concrete),
        "abstract_validation_only_rows": len(plans) - len(concrete),
        "owner_path_count": len({
            item.owner_type_qname for item in concrete
            if item.owner_type_qname is not None
        }),
        "owner_path_max_depth": max(
            (len(item.ancestor_steps) for item in concrete), default=0,
        ),
        "disposition_counts": disposition_counts,
        "blocker_counts": blocker_counts,
        "plans": [asdict(item) for item in plans],
    }
    return SchemaFixtureSynthesisInventory(
        capability_manifest_sha256=manifest.manifest_sha256,
        evidence_registry_sha256=evidence.registry_sha256,
        builtin_coverage_registry_sha256=builtin.registry_sha256,
        residual_evidence_rows=len(plans),
        concrete_positive_plan_rows=len(concrete),
        abstract_validation_only_rows=len(plans) - len(concrete),
        owner_path_count=payload["owner_path_count"],
        owner_path_max_depth=payload["owner_path_max_depth"],
        disposition_counts=disposition_counts,
        blocker_counts=blocker_counts,
        plans=tuple(plans),
        inventory_sha256=_sha256(payload),
    )
