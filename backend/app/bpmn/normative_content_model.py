from __future__ import annotations

"""Checksum-bound content-model bindings for normative BPMN XML occurrences.

The matcher in this module is deliberately narrower than an XML Schema
validator.  It binds one ordered child occurrence to the exact effective
particle (including substitution-group expansion and inherited content), or to
an applicable ``xsd:any`` wildcard.  The complete validity of nested choices,
repeating groups, and sequences remains the responsibility of the pinned OMG
XSD validator.
"""

from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, fields
from functools import lru_cache
import re
from typing import Mapping, Sequence

from .xsd_registry import (
    BpmnNormativeXsdRegistry,
    XsdEffectiveElementPlacement,
    XsdElementWildcard,
    normative_xsd_registry,
    split_clark,
)


CONTENT_BINDING_FORMAT = "costruct.bpmn.content-binding.v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_OCCURS_RE = re.compile(r"^(?:0|[1-9][0-9]*|unbounded)$")


class NormativeContentModelError(ValueError):
    """Raised when an occurrence cannot be matched deterministically."""


@dataclass(frozen=True, slots=True)
class NormativeContentBinding:
    """Serializable authority for one child occurrence's XSD particle.

    ``min_occurs`` and ``max_occurs`` are the leaf particle's lexical XSD
    values.  The contextual values include every containing compositor and are
    used only for conservative sibling-count checks.  For a substitution-group
    member, ``element_qname`` is the concrete occurrence while
    ``particle_element_qname`` is the referenced substitution head.
    """

    format: str
    schema_bundle_sha256: str
    registry_inventory_sha256: str
    owner_type_qname: str
    declaring_owner_type_qname: str
    element_qname: str
    resolved_child_type_qname: str | None
    particle_element_qname: str | None
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    contextual_min_occurs: str
    contextual_max_occurs: str
    via_inheritance: bool
    via_substitution: bool
    wildcard: bool
    wildcard_namespace: str | None
    process_contents: str | None
    element_abstract: bool
    ordered_sequence_positions: tuple[str, ...]
    exclusive_choice_branches: tuple[str, ...]
    source_schema: str
    source_line: int

    def __post_init__(self) -> None:
        if self.format != CONTENT_BINDING_FORMAT:
            raise ValueError(f"Unsupported normative content binding format {self.format!r}")
        for label, value in (
            ("schema_bundle_sha256", self.schema_bundle_sha256),
            ("registry_inventory_sha256", self.registry_inventory_sha256),
        ):
            if not _SHA256_RE.fullmatch(value):
                raise ValueError(f"{label} must be a lowercase SHA-256 digest")
        if not self.owner_type_qname or not self.declaring_owner_type_qname:
            raise ValueError("Content bindings require effective and declaring owner types")
        if not self.element_qname:
            raise ValueError("Content bindings require the occurrence element QName")
        if not self.compositor_path:
            raise ValueError("Content bindings require an exact compositor path")
        if not _OCCURS_RE.fullmatch(self.min_occurs) or self.min_occurs == "unbounded":
            raise ValueError("min_occurs must be a non-negative XSD occurrence count")
        for label, value in (
            ("max_occurs", self.max_occurs),
            ("contextual_max_occurs", self.contextual_max_occurs),
        ):
            if not _OCCURS_RE.fullmatch(value):
                raise ValueError(f"{label} must be a non-negative count or 'unbounded'")
        if (
            not _OCCURS_RE.fullmatch(self.contextual_min_occurs)
            or self.contextual_min_occurs == "unbounded"
        ):
            raise ValueError("contextual_min_occurs must be a non-negative count")
        if not self.source_schema or self.source_line < 1:
            raise ValueError("Content bindings require a pinned schema and positive source line")
        if self.wildcard:
            if self.particle_element_qname is not None or self.wildcard_namespace is None:
                raise ValueError(
                    "Wildcard bindings require a namespace constraint and no particle QName"
                )
            if self.via_substitution:
                raise ValueError("Wildcard bindings cannot be substitution-group bindings")
            if self.process_contents not in {"strict", "lax", "skip"}:
                raise ValueError("Wildcard bindings require a valid processContents value")
        elif (
            self.particle_element_qname is None
            or self.wildcard_namespace is not None
            or self.process_contents is not None
        ):
            raise ValueError(
                "Element bindings require a particle QName and no wildcard properties"
            )

    @property
    def particle_identity(self) -> tuple[object, ...]:
        """Identity shared by all concrete members of one XSD particle."""

        return (
            self.owner_type_qname,
            self.declaring_owner_type_qname,
            self.particle_element_qname,
            self.compositor_path,
            self.wildcard,
            self.source_schema,
            self.source_line,
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-ready representation with arrays, not Python tuples."""

        payload = asdict(self)
        for key in (
            "compositor_path",
            "ordered_sequence_positions",
            "exclusive_choice_branches",
        ):
            payload[key] = list(payload[key])
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> NormativeContentBinding:
        """Strictly reconstruct a binding without silently accepting new fields."""

        expected = {item.name for item in fields(cls)}
        supplied = set(payload)
        if supplied != expected:
            raise ValueError(
                "Normative content binding fields differ: "
                f"missing={sorted(expected - supplied)!r}, extra={sorted(supplied - expected)!r}"
            )
        values = dict(payload)
        for key in (
            "compositor_path",
            "ordered_sequence_positions",
            "exclusive_choice_branches",
        ):
            raw = values[key]
            if not isinstance(raw, (list, tuple)) or not all(
                isinstance(item, str) for item in raw
            ):
                raise ValueError(f"{key} must contain strings")
            values[key] = tuple(raw)
        return cls(**values)  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class ContentModelDiagnostic:
    code: str
    message: str
    sibling_index: int | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ContentModelValidation:
    """Conservative registry proof plus work explicitly deferred to XSD."""

    errors: tuple[ContentModelDiagnostic, ...] = ()
    deferred_to_pinned_xsd: tuple[ContentModelDiagnostic, ...] = ()

    @property
    def valid(self) -> bool:
        """Whether every check this helper can prove succeeded."""

        return not self.errors

    @property
    def fully_proven(self) -> bool:
        """Never imply complete content-model proof while checks are deferred."""

        return self.valid and not self.deferred_to_pinned_xsd

    def to_dict(self) -> dict[str, object]:
        return {
            "valid": self.valid,
            "fully_proven": self.fully_proven,
            "errors": [item.to_dict() for item in self.errors],
            "deferred_to_pinned_xsd": [
                item.to_dict() for item in self.deferred_to_pinned_xsd
            ],
        }


@lru_cache(maxsize=1)
def _manifest_indexes() -> tuple[dict[tuple[object, ...], object], dict[str, object]]:
    # Imported lazily to keep the normative document models independent of the
    # capability/evidence layer.  The manifest is itself regenerated from and
    # fingerprint-checked against the same pinned registry.
    from .capability_manifest import capability_manifest

    manifest = capability_manifest()
    registry = normative_xsd_registry()
    if (
        manifest.schema_bundle_sha256 != registry.bundle_sha256
        or manifest.xsd_inventory_sha256 != registry.inventory_sha256
    ):
        raise NormativeContentModelError(
            "Capability particle context does not match the pinned XSD registry"
        )
    placements = {
        (item.owner_type_qname, item.element_qname, item.compositor_path): item
        for item in manifest.element_placements
    }
    compositors = {item.compositor_id: item for item in manifest.compositors}
    return placements, compositors


@lru_cache(maxsize=1)
def _registry_fingerprints() -> tuple[str, str]:
    registry = normative_xsd_registry()
    return registry.bundle_sha256, registry.inventory_sha256


def _placement_context(placement: XsdEffectiveElementPlacement) -> object:
    placements, _compositors = _manifest_indexes()
    key = (
        placement.owner_type_qname,
        placement.element_qname,
        placement.compositor_path,
    )
    try:
        return placements[key]
    except KeyError as error:  # pragma: no cover - checksum/drift tripwire
        raise NormativeContentModelError(
            f"Pinned placement context is missing for {key!r}"
        ) from error


def _multiply_occurs(values: Sequence[str]) -> str:
    if "unbounded" in values:
        return "unbounded"
    total = 1
    for value in values:
        total *= int(value)
    return str(total)


def _wildcard_context(
    *,
    owner_type_qname: str,
    declaring_owner_type_qname: str,
    effective_path: tuple[str, ...],
    wildcard: XsdElementWildcard,
) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
    """Derive only compositor facts that the public pinned manifest proves."""

    from .capability_manifest import capability_manifest

    manifest = capability_manifest()
    containing = [
        item
        for item in manifest.compositors
        if item.owner_type_qname == owner_type_qname
        and item.declaring_owner_type_qname == declaring_owner_type_qname
        and len(item.compositor_path) < len(effective_path)
        and effective_path[: len(item.compositor_path)] == item.compositor_path
    ]
    containing.sort(key=lambda item: len(item.compositor_path))
    contextual_min = _multiply_occurs(
        (wildcard.min_occurs, *(item.min_occurs for item in containing))
    )
    if any(item.kind == "choice" and len(item.branches) > 1 for item in containing):
        contextual_min = "0"
    contextual_max = _multiply_occurs(
        (wildcard.max_occurs, *(item.max_occurs for item in containing))
    )

    ordered: list[str] = []
    exclusive: list[str] = []
    # A direct wildcard branch is unambiguous by source line.  Nested group
    # branch selection is intentionally left to the compiled XSD.
    for compositor in containing:
        direct = [
            branch
            for branch in compositor.branches
            if branch.source_line == wildcard.source_line
        ]
        if len(direct) != 1:
            continue
        branch_id = f"{compositor.compositor_id}:branch:{direct[0].position}"
        if compositor.kind == "sequence":
            ordered.append(branch_id)
        elif compositor.kind == "choice":
            exclusive.append(branch_id)
    return contextual_min, contextual_max, tuple(ordered), tuple(exclusive)


def wildcard_namespace_allows(
    namespace_constraint: str,
    *,
    candidate_namespace: str,
    target_namespace: str,
) -> bool:
    """Evaluate the XML Schema 1.0 ``xsd:any/@namespace`` constraint.

    For ``##other``, both the schema target namespace and absent namespace are
    excluded, matching the XSD 1.0 namespace-constraint definition.
    """

    tokens = namespace_constraint.split()
    if tokens == ["##any"]:
        return True
    if "##any" in tokens or "##other" in tokens and len(tokens) != 1:
        return False
    if tokens == ["##other"]:
        return bool(candidate_namespace) and candidate_namespace != target_namespace
    allowed: set[str] = set()
    for token in tokens:
        if token == "##targetNamespace":
            allowed.add(target_namespace)
        elif token == "##local":
            allowed.add("")
        elif token.startswith("##"):
            return False
        else:
            allowed.add(token)
    return candidate_namespace in allowed


def _effective_owner_type(
    registry: BpmnNormativeXsdRegistry,
    *,
    parent_element_qname: str | None,
    parent_type_qname: str | None,
) -> str | None:
    if parent_type_qname is not None:
        if parent_type_qname not in registry.types:
            return None
        declared_parent_type = registry.element_type(parent_element_qname or "")
        if declared_parent_type is not None:
            current: str | None = parent_type_qname
            seen: set[str] = set()
            while current is not None and current in registry.types and current not in seen:
                if current == declared_parent_type:
                    break
                seen.add(current)
                current = registry.types[current].base_type_qname
            else:
                return None
        return parent_type_qname
    return registry.element_type(parent_element_qname or "")


def _assert_ordered_occurrence(
    *,
    child_element_qname: str,
    sibling_index: int | None,
    sibling_element_qnames: Sequence[str] | None,
) -> None:
    if sibling_index is not None and sibling_index < 0:
        raise NormativeContentModelError("sibling_index cannot be negative")
    if sibling_element_qnames is None:
        return
    if sibling_index is None:
        raise NormativeContentModelError(
            "sibling_index is required when sibling_element_qnames are supplied"
        )
    if sibling_index >= len(sibling_element_qnames):
        raise NormativeContentModelError("sibling_index is outside the supplied sibling list")
    if sibling_element_qnames[sibling_index] != child_element_qname:
        raise NormativeContentModelError(
            "The child QName does not match the supplied ordered sibling occurrence"
        )


_MAX_SCOPED_BINDINGS = 512
_SCOPED_BINDINGS: ContextVar[dict | None] = ContextVar("bpmn_content_bindings", default=None)


@contextmanager
def _binding_resolution_scope():
    """Reuse immutable pinned placements only for one synchronous parse."""
    token = _SCOPED_BINDINGS.set({})
    try:
        yield
    finally:
        _SCOPED_BINDINGS.reset(token)


def resolve_content_binding(
    *,
    child_element_qname: str,
    parent_element_qname: str | None = None,
    parent_type_qname: str | None = None,
    sibling_index: int | None = None,
    sibling_element_qnames: Sequence[str] | None = None,
) -> NormativeContentBinding | None:
    """Bind each ordered occurrence, sharing equal pinned rules within a parse."""
    cache = _SCOPED_BINDINGS.get()
    key = None
    if cache is not None:
        # Position belongs to this occurrence, never to a cached placement.
        _assert_ordered_occurrence(
            child_element_qname=child_element_qname,
            sibling_index=sibling_index,
            sibling_element_qnames=sibling_element_qnames,
        )
        values = (parent_element_qname, parent_type_qname, child_element_qname)
        if all(type(value) is str or value is None for value in values):
            key = values
            if key in cache:
                return cache[key]
    result = _resolve_content_binding(
        child_element_qname=child_element_qname,
        parent_element_qname=parent_element_qname,
        parent_type_qname=parent_type_qname,
        sibling_index=sibling_index,
        sibling_element_qnames=sibling_element_qnames,
    )
    # Vendor wildcard names and rejected contexts remain on the full matcher.
    # The cache ends with this parse and cannot retain another user's data.
    if (cache is not None and key is not None and result is not None
            and not result.wildcard and len(cache) < _MAX_SCOPED_BINDINGS):
        cache[key] = result
    return result


def _resolve_content_binding(
    *,
    child_element_qname: str,
    parent_element_qname: str | None = None,
    parent_type_qname: str | None = None,
    sibling_index: int | None = None,
    sibling_element_qnames: Sequence[str] | None = None,
) -> NormativeContentBinding | None:
    """Bind one ordered child occurrence to a pinned effective XSD particle.

    Exact element/substitution placements take precedence.  If none exists, a
    namespace-applicable effective ``xsd:any`` may bind the occurrence.  A
    missing result is fail-closed: the registry proves no legal placement.
    """

    _assert_ordered_occurrence(
        child_element_qname=child_element_qname,
        sibling_index=sibling_index,
        sibling_element_qnames=sibling_element_qnames,
    )
    registry = normative_xsd_registry()
    owner_type = _effective_owner_type(
        registry,
        parent_element_qname=parent_element_qname,
        parent_type_qname=parent_type_qname,
    )
    if owner_type is None:
        return None

    exact = [
        item
        for item in registry.effective_element_placements(owner_type)
        if item.element_qname == child_element_qname
    ]
    if len(exact) > 1:  # pragma: no cover - pinned registry currently proves uniqueness
        raise NormativeContentModelError(
            "Ordered QName occurrence has multiple exact effective XSD placements; "
            "the pinned registry cannot disambiguate it"
        )
    if exact:
        placement = exact[0]
        context = _placement_context(placement)
        bundle_sha256, inventory_sha256 = _registry_fingerprints()
        return NormativeContentBinding(
            format=CONTENT_BINDING_FORMAT,
            schema_bundle_sha256=bundle_sha256,
            registry_inventory_sha256=inventory_sha256,
            owner_type_qname=owner_type,
            declaring_owner_type_qname=placement.declaring_owner_type_qname,
            element_qname=child_element_qname,
            resolved_child_type_qname=placement.declared_type_qname,
            particle_element_qname=placement.particle_element_qname,
            compositor_path=placement.compositor_path,
            min_occurs=placement.min_occurs,
            max_occurs=placement.max_occurs,
            contextual_min_occurs=str(getattr(context, "contextual_min_occurs")),
            contextual_max_occurs=str(getattr(context, "contextual_max_occurs")),
            via_inheritance=placement.via_inheritance,
            via_substitution=placement.via_substitution,
            wildcard=False,
            wildcard_namespace=None,
            process_contents=None,
            element_abstract=placement.abstract,
            ordered_sequence_positions=tuple(
                getattr(context, "ordered_sequence_positions")
            ),
            exclusive_choice_branches=tuple(
                getattr(context, "exclusive_choice_branches")
            ),
            source_schema=placement.source_schema,
            source_line=placement.source_line,
        )

    child_namespace, _local_name = split_clark(child_element_qname)
    applicable: list[tuple[XsdElementWildcard, tuple[str, ...], bool]] = []
    for wildcard in registry.type_element_wildcards(owner_type):
        declaring_owner = wildcard.owner_type_qname
        effective_path = wildcard.compositor_path
        inherited = declaring_owner != owner_type
        if inherited:
            effective_path = (f"inherited[{declaring_owner}]",) + effective_path
        target_namespace = registry.schemas[wildcard.source_schema].target_namespace
        if wildcard_namespace_allows(
            wildcard.namespace_constraint,
            candidate_namespace=child_namespace,
            target_namespace=target_namespace,
        ):
            applicable.append((wildcard, effective_path, inherited))
    if len(applicable) > 1:  # pragma: no cover - a pinned XSD UPA drift tripwire
        raise NormativeContentModelError(
            "Ordered QName occurrence matches multiple effective xsd:any wildcards"
        )
    if not applicable:
        return None

    wildcard, effective_path, inherited = applicable[0]
    contextual_min, contextual_max, ordered, exclusive = _wildcard_context(
        owner_type_qname=owner_type,
        declaring_owner_type_qname=wildcard.owner_type_qname,
        effective_path=effective_path,
        wildcard=wildcard,
    )
    declaration = registry.elements.get(child_element_qname)
    bundle_sha256, inventory_sha256 = _registry_fingerprints()
    return NormativeContentBinding(
        format=CONTENT_BINDING_FORMAT,
        schema_bundle_sha256=bundle_sha256,
        registry_inventory_sha256=inventory_sha256,
        owner_type_qname=owner_type,
        declaring_owner_type_qname=wildcard.owner_type_qname,
        element_qname=child_element_qname,
        resolved_child_type_qname=declaration.type_qname if declaration else None,
        particle_element_qname=None,
        compositor_path=effective_path,
        min_occurs=wildcard.min_occurs,
        max_occurs=wildcard.max_occurs,
        contextual_min_occurs=contextual_min,
        contextual_max_occurs=contextual_max,
        via_inheritance=inherited,
        via_substitution=False,
        wildcard=True,
        wildcard_namespace=wildcard.namespace_constraint,
        process_contents=wildcard.process_contents,
        element_abstract=(
            registry.element_is_abstract(child_element_qname) if declaration else False
        ),
        ordered_sequence_positions=ordered,
        exclusive_choice_branches=exclusive,
        source_schema=wildcard.source_schema,
        source_line=wildcard.source_line,
    )


def _dedupe_diagnostics(
    values: Sequence[ContentModelDiagnostic],
) -> tuple[ContentModelDiagnostic, ...]:
    return tuple(dict.fromkeys(values))


def _type_is_derived_from(
    registry: BpmnNormativeXsdRegistry,
    *,
    effective_type_qname: str,
    declared_type_qname: str,
) -> bool:
    """Return whether one pinned type is equal to or derived from another."""

    pending = [effective_type_qname]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current == declared_type_qname:
            return True
        if current in seen:
            continue
        seen.add(current)
        complex_type = registry.types.get(current)
        if complex_type is not None:
            if complex_type.base_type_qname is not None:
                pending.append(complex_type.base_type_qname)
            continue
        simple_type = registry.simple_types.get(current)
        if simple_type is not None:
            pending.extend(simple_type.base_type_qnames)
    return False


def _occurrence_type_diagnostics(
    binding: NormativeContentBinding,
    *,
    child_xsi_type_qname: str | None,
    sibling_index: int | None,
) -> tuple[ContentModelDiagnostic, ...]:
    """Validate an explicit occurrence type against its declared particle type.

    An abstract declaration/type can legally occur when XML supplies a concrete
    ``xsi:type`` derived from the particle's declared type.  The declaration
    remains abstract in the checksum-bound binding; this check is deliberately
    occurrence-specific.
    """

    if child_xsi_type_qname is None:
        if not binding.element_abstract:
            return ()
        return (ContentModelDiagnostic(
            code="abstract_element_occurrence_not_allowed",
            message=(
                "An abstract XSD element declaration/type requires an explicit "
                "concrete, validly derived xsi:type for this XML occurrence."
            ),
            sibling_index=sibling_index,
        ),)

    registry = normative_xsd_registry()
    declared_type_qname = binding.resolved_child_type_qname
    if declared_type_qname is None:
        # Unknown foreign elements admitted by an xsd:any boundary may carry a
        # type owned by an imported schema (or an XML Schema built-in).  The
        # checksum-pinned compiled XSD has already applied processContents;
        # without a declared type here there is no local derivation claim to
        # strengthen, so retain the prior deferred boundary behavior.
        return ()

    effective_definition = registry.types.get(child_xsi_type_qname)
    effective_simple_definition = registry.simple_types.get(child_xsi_type_qname)
    if effective_definition is None and effective_simple_definition is None:
        if not binding.element_abstract:
            # A concrete declared occurrence does not need an xsi:type to make
            # it instantiable.  External/imported type authority remains with
            # the compiled XSD rather than being rejected as registry-unknown.
            return ()
        return (ContentModelDiagnostic(
            code="xsi_type_not_in_pinned_registry",
            message=(
                f"Explicit xsi:type {child_xsi_type_qname!r} is not a type in the "
                "checksum-pinned XSD registry."
            ),
            sibling_index=sibling_index,
        ),)
    if effective_definition is not None and effective_definition.abstract:
        return (ContentModelDiagnostic(
            code="abstract_element_occurrence_not_allowed",
            message=(
                f"Explicit xsi:type {child_xsi_type_qname!r} is itself abstract and "
                "cannot type an XML occurrence."
            ),
            sibling_index=sibling_index,
        ),)
    if not _type_is_derived_from(
        registry,
        effective_type_qname=child_xsi_type_qname,
        declared_type_qname=declared_type_qname,
    ):
        return (ContentModelDiagnostic(
            code="xsi_type_not_derived_from_declared_type",
            message=(
                f"Explicit xsi:type {child_xsi_type_qname!r} is not validly derived "
                f"from declared type {declared_type_qname!r}."
            ),
            sibling_index=sibling_index,
        ),)
    return ()


def _base_deferred() -> ContentModelDiagnostic:
    return ContentModelDiagnostic(
        code="complete_content_model_validation_deferred_to_pinned_xsd",
        message=(
            "Complete choice, repeating-group, inherited-extension, and sequence "
            "validity must be decided by the checksum-pinned OMG BPMN XSD validator."
        ),
    )


def validate_content_binding(
    binding: NormativeContentBinding,
    *,
    parent_element_qname: str | None = None,
    parent_type_qname: str | None = None,
    child_element_qname: str | None = None,
    child_xsi_type_qname: str | None = None,
    sibling_index: int | None = None,
    sibling_element_qnames: Sequence[str] | None = None,
) -> ContentModelValidation:
    """Validate a supplied binding against the current checksum-pinned registry."""

    errors: list[ContentModelDiagnostic] = []
    deferred = [_base_deferred()]
    bundle_sha256, inventory_sha256 = _registry_fingerprints()
    if binding.schema_bundle_sha256 != bundle_sha256:
        errors.append(ContentModelDiagnostic(
            code="content_binding_schema_bundle_mismatch",
            message="The supplied binding was not issued for the active pinned XSD bundle.",
            sibling_index=sibling_index,
        ))
    if binding.registry_inventory_sha256 != inventory_sha256:
        errors.append(ContentModelDiagnostic(
            code="content_binding_registry_inventory_mismatch",
            message="The supplied binding was not issued for the active XSD registry inventory.",
            sibling_index=sibling_index,
        ))
    requested_child = child_element_qname or binding.element_qname
    requested_parent_type = parent_type_qname
    if requested_parent_type is None and parent_element_qname is None:
        requested_parent_type = binding.owner_type_qname
    try:
        expected = resolve_content_binding(
            parent_element_qname=parent_element_qname,
            parent_type_qname=requested_parent_type,
            child_element_qname=requested_child,
            sibling_index=sibling_index,
            sibling_element_qnames=sibling_element_qnames,
        )
    except NormativeContentModelError as error:
        errors.append(ContentModelDiagnostic(
            code="ordered_occurrence_context_invalid",
            message=str(error),
            sibling_index=sibling_index,
        ))
        expected = None
    if expected is None:
        errors.append(ContentModelDiagnostic(
            code="content_binding_has_no_xsd_placement",
            message="The pinned registry proves no effective particle for this child occurrence.",
            sibling_index=sibling_index,
        ))
    elif binding != expected:
        differing = [
            item.name
            for item in fields(NormativeContentBinding)
            if getattr(binding, item.name) != getattr(expected, item.name)
        ]
        errors.append(ContentModelDiagnostic(
            code="content_binding_does_not_match_registry",
            message="Binding fields differ from the pinned registry: " + ", ".join(differing),
            sibling_index=sibling_index,
        ))
    errors.extend(_occurrence_type_diagnostics(
        expected or binding,
        child_xsi_type_qname=child_xsi_type_qname,
        sibling_index=sibling_index,
    ))
    if (
        binding.wildcard
        and binding.process_contents == "strict"
        and binding.resolved_child_type_qname is None
    ):
        deferred.append(ContentModelDiagnostic(
            code="strict_wildcard_declaration_resolution_deferred_to_pinned_xsd",
            message=(
                "The registry has no declaration for this strict-wildcard QName; "
                "the pinned XSD/import resolver must decide declaration validity."
            ),
            sibling_index=sibling_index,
        ))
    return ContentModelValidation(
        errors=_dedupe_diagnostics(errors),
        deferred_to_pinned_xsd=_dedupe_diagnostics(deferred),
    )


def _branch(value: str) -> tuple[str, int]:
    compositor_id, separator, position = value.rpartition(":branch:")
    if not separator or not position.isdigit():  # pragma: no cover - manifest drift tripwire
        raise NormativeContentModelError(f"Invalid pinned compositor branch identity {value!r}")
    return compositor_id, int(position)


@lru_cache(maxsize=None)
def _exact_particle_requirements(
    owner_type_qname: str,
) -> dict[tuple[object, ...], tuple[str, str]]:
    from .capability_manifest import capability_manifest

    groups: dict[tuple[object, ...], tuple[str, str]] = {}
    for item in capability_manifest().element_placements:
        if item.owner_type_qname != owner_type_qname:
            continue
        key = (
            item.owner_type_qname,
            item.declaring_owner_type_qname,
            item.particle_element_qname,
            item.compositor_path,
            False,
            item.source_schema,
            item.source_line,
        )
        value = (item.contextual_min_occurs, item.contextual_max_occurs)
        previous = groups.setdefault(key, value)
        if previous != value:  # pragma: no cover - manifest drift tripwire
            raise NormativeContentModelError(
                f"Substitution members disagree on occurrence bounds for {key!r}"
            )
    return groups


@lru_cache(maxsize=None)
def _wildcard_requirements(
    owner_type_qname: str,
) -> dict[tuple[object, ...], tuple[str, str]]:
    registry = normative_xsd_registry()
    values: dict[tuple[object, ...], tuple[str, str]] = {}
    for wildcard in registry.type_element_wildcards(owner_type_qname):
        declaring_owner = wildcard.owner_type_qname
        inherited = declaring_owner != owner_type_qname
        path = wildcard.compositor_path
        if inherited:
            path = (f"inherited[{declaring_owner}]",) + path
        contextual_min, contextual_max, _ordered, _exclusive = _wildcard_context(
            owner_type_qname=owner_type_qname,
            declaring_owner_type_qname=declaring_owner,
            effective_path=path,
            wildcard=wildcard,
        )
        key = (
            owner_type_qname,
            declaring_owner,
            None,
            path,
            True,
            wildcard.source_schema,
            wildcard.source_line,
        )
        values[key] = (contextual_min, contextual_max)
    return values


def validate_sibling_content(
    *,
    child_element_qnames: Sequence[str],
    parent_element_qname: str | None = None,
    parent_type_qname: str | None = None,
    supplied_bindings: Sequence[NormativeContentBinding | None] | None = None,
    child_xsi_type_qnames: Sequence[str | None] | None = None,
) -> ContentModelValidation:
    """Validate ordered sibling bindings, provable bounds, and safe order facts.

    This intentionally does not implement an XML Schema automaton.  It checks
    exact binding integrity, contextual particle counts, and sequence branch
    monotonicity only when no containing compositor repeats.  The returned
    report always names the remaining work deferred to the pinned XSD.
    """

    errors: list[ContentModelDiagnostic] = []
    deferred: list[ContentModelDiagnostic] = [_base_deferred()]
    if supplied_bindings is not None and len(supplied_bindings) != len(child_element_qnames):
        return ContentModelValidation(
            errors=(ContentModelDiagnostic(
                code="supplied_binding_count_mismatch",
                message="Every ordered sibling occurrence requires exactly one supplied binding.",
            ),),
            deferred_to_pinned_xsd=tuple(deferred),
        )
    if child_xsi_type_qnames is not None and len(child_xsi_type_qnames) != len(
        child_element_qnames
    ):
        return ContentModelValidation(
            errors=(ContentModelDiagnostic(
                code="child_xsi_type_count_mismatch",
                message=(
                    "Every ordered sibling occurrence requires exactly one explicit "
                    "xsi:type entry (or None)."
                ),
            ),),
            deferred_to_pinned_xsd=tuple(deferred),
        )

    registry = normative_xsd_registry()
    owner_type = _effective_owner_type(
        registry,
        parent_element_qname=parent_element_qname,
        parent_type_qname=parent_type_qname,
    )
    if owner_type is None:
        return ContentModelValidation(
            errors=(ContentModelDiagnostic(
                code="parent_type_not_in_pinned_registry",
                message="The parent occurrence has no complex type in the pinned XSD registry.",
            ),),
            deferred_to_pinned_xsd=tuple(deferred),
        )

    resolved: list[tuple[int, NormativeContentBinding]] = []
    for index, child_qname in enumerate(child_element_qnames):
        binding = resolve_content_binding(
            parent_element_qname=parent_element_qname,
            parent_type_qname=owner_type,
            child_element_qname=child_qname,
            sibling_index=index,
            sibling_element_qnames=child_element_qnames,
        )
        if binding is None:
            errors.append(ContentModelDiagnostic(
                code="child_has_no_effective_xsd_placement",
                message=f"No effective particle accepts child {child_qname!r}.",
                sibling_index=index,
            ))
            continue
        resolved.append((index, binding))
        child_xsi_type_qname = (
            child_xsi_type_qnames[index]
            if child_xsi_type_qnames is not None
            else None
        )
        if supplied_bindings is not None:
            supplied = supplied_bindings[index]
            if supplied is None:
                errors.append(ContentModelDiagnostic(
                    code="content_binding_missing",
                    message="A non-root XML occurrence requires a compositor binding.",
                    sibling_index=index,
                ))
            else:
                supplied_report = validate_content_binding(
                    supplied,
                    parent_element_qname=parent_element_qname,
                    parent_type_qname=owner_type,
                    child_element_qname=child_qname,
                    child_xsi_type_qname=child_xsi_type_qname,
                    sibling_index=index,
                    sibling_element_qnames=child_element_qnames,
                )
                errors.extend(supplied_report.errors)
                deferred.extend(supplied_report.deferred_to_pinned_xsd)
        errors.extend(_occurrence_type_diagnostics(
            binding,
            child_xsi_type_qname=child_xsi_type_qname,
            sibling_index=index,
        ))
        if (
            binding.wildcard
            and binding.process_contents == "strict"
            and binding.resolved_child_type_qname is None
        ):
            deferred.append(ContentModelDiagnostic(
                code="strict_wildcard_declaration_resolution_deferred_to_pinned_xsd",
                message=(
                    "A strict wildcard requires declaration resolution by the pinned "
                    "XSD/import validator."
                ),
                sibling_index=index,
            ))

    counts = Counter(item.particle_identity for _index, item in resolved)
    requirements = _exact_particle_requirements(owner_type)
    requirements.update(_wildcard_requirements(owner_type))
    for particle_identity, (minimum, maximum) in requirements.items():
        count = counts[particle_identity]
        if count < int(minimum):
            errors.append(ContentModelDiagnostic(
                code="particle_min_occurs_not_met",
                message=(
                    f"Effective particle {particle_identity!r} requires at least "
                    f"{minimum} occurrence(s), found {count}."
                ),
            ))
        if maximum != "unbounded" and count > int(maximum):
            errors.append(ContentModelDiagnostic(
                code="particle_max_occurs_exceeded",
                message=(
                    f"Effective particle {particle_identity!r} permits at most "
                    f"{maximum} occurrence(s), found {count}."
                ),
            ))

    _placements, compositor_index = _manifest_indexes()
    ordered_positions: dict[str, list[tuple[int, int]]] = defaultdict(list)
    unsafe_repeating_contexts: set[str] = set()
    for sibling_position, binding in resolved:
        containing = [
            _branch(value)[0]
            for value in (
                *binding.ordered_sequence_positions,
                *binding.exclusive_choice_branches,
            )
        ]
        if any(
            str(getattr(compositor_index[item], "max_occurs")) != "1"
            for item in containing
        ):
            unsafe_repeating_contexts.update(
                _branch(value)[0] for value in binding.ordered_sequence_positions
            )
        for value in binding.ordered_sequence_positions:
            compositor_id, branch_position = _branch(value)
            ordered_positions[compositor_id].append((sibling_position, branch_position))

    for compositor_id, positions in ordered_positions.items():
        if compositor_id in unsafe_repeating_contexts:
            continue
        previous: tuple[int, int] | None = None
        for current in positions:
            if previous is not None and current[1] < previous[1]:
                errors.append(ContentModelDiagnostic(
                    code="sequence_branch_order_violation",
                    message=(
                        f"Pinned sequence {compositor_id} moves from branch "
                        f"{previous[1]} back to branch {current[1]}."
                    ),
                    sibling_index=current[0],
                ))
            previous = current

    return ContentModelValidation(
        errors=_dedupe_diagnostics(errors),
        deferred_to_pinned_xsd=_dedupe_diagnostics(deferred),
    )


__all__ = [
    "CONTENT_BINDING_FORMAT",
    "ContentModelDiagnostic",
    "ContentModelValidation",
    "NormativeContentBinding",
    "NormativeContentModelError",
    "resolve_content_binding",
    "validate_content_binding",
    "validate_sibling_content",
    "wildcard_namespace_allows",
]
