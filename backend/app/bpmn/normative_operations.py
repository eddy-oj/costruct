from __future__ import annotations

"""Immutable, schema-addressed authoring for normative BPMN occurrence graphs.

The operations in this module are deliberately graph native.  They accept
expanded names, checksum-bound schema placements, scalar XML values, and
stable occurrence keys; there is no operation that accepts an XML fragment.
An entire batch is applied to an isolated working graph and only returned when
the existing content-model matcher, pinned OMG XSD validator, reference
authority, and graph round-trip checks all accept the candidate.
"""

from dataclasses import asdict, dataclass
import hashlib
import json
import orjson
from typing import Annotated, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .normative_codec import (
    BpmnNormativeDocumentError,
    normative_graph_sha256,
    normative_lexical_graph_sha256,
    safe_bpmn_xml_root,
    serialize_bpmn_normative_document,
)
from .normative_content_model import (
    NormativeContentBinding,
    resolve_content_binding,
    validate_sibling_content,
)
from .normative_document import (
    MAX_NORMATIVE_PERSISTED_BYTES,
    BpmnAttributeBindingV1,
    BpmnCompositorBindingV1,
    BpmnExpandedNameV1,
    BpmnNamespaceDeclarationV1,
    BpmnNormativeAttributeV1,
    BpmnNormativeDocumentV1,
    BpmnNormativeExternalTargetV1,
    BpmnNormativeOccurrenceV1,
    BpmnNormativeValueV1,
    MAX_NORMATIVE_OCCURRENCES,
    MAX_NORMATIVE_VALUE_BYTES,
    NormativeKey,
)
from .semantic_rules import (
    embedded_subprocess_direct_io_rule,
    semantic_rule_applies_to_xml_child,
)
from .xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_NS,
    clark,
    normative_xsd_registry,
    split_clark,
)
from .xml_names import validate_xml_ncname


_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
# Exact graph patches are server-compiled from bounded public intents. Complex
# public shape and route edits can compile to more scalar graph operations than
# the request contains. Whole-diagram translation remains one subtree operation.
MAX_NORMATIVE_BATCH_OPERATIONS = 4_096
MAX_NORMATIVE_PUBLIC_OPERATIONS = 256
MAX_NORMATIVE_BATCH_VALUE_BYTES = 2_000_000
MAX_NORMATIVE_BATCH_ENCODED_BYTES = 4_000_000
MAX_NORMATIVE_BATCH_REFERENCE_TARGETS = 10_000
MAX_NORMATIVE_BATCH_TEXT_SEGMENTS = 10_000
MAX_NORMATIVE_BATCH_WORK_ITEMS = 20_000
MAX_NORMATIVE_PUBLIC_DIAGNOSTICS = 64
MAX_NORMATIVE_PUBLIC_DIAGNOSTIC_BYTES = 64_000
MAX_NORMATIVE_DIAGNOSTIC_MESSAGE_BYTES = 512
MAX_NORMATIVE_DIAGNOSTIC_REFS = 4
_XSD_BUILTIN_TYPES = frozenset({
    "anyType", "anySimpleType", "string", "boolean", "decimal", "float",
    "double", "duration", "dateTime", "time", "date", "gYearMonth", "gYear",
    "gMonthDay", "gDay", "gMonth", "hexBinary", "base64Binary", "anyURI",
    "QName", "NOTATION", "normalizedString", "token", "language", "NMTOKEN",
    "NMTOKENS", "Name", "NCName", "ID", "IDREF", "IDREFS", "ENTITY",
    "ENTITIES", "integer", "nonPositiveInteger", "negativeInteger", "long",
    "int", "short", "byte", "nonNegativeInteger", "unsignedLong",
    "unsignedInt", "unsignedShort", "unsignedByte", "positiveInteger",
})


class _OperationModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=False,
        allow_inf_nan=False,
    )


class BpmnSchemaPlacementV1(_OperationModel):
    """Concrete child QName plus its exact checksum-bound XSD particle."""

    element_name: BpmnExpandedNameV1
    declared_type: BpmnExpandedNameV1 | None = None
    binding: BpmnCompositorBindingV1


class BpmnInsertOccurrenceV1(_OperationModel):
    kind: Literal["insert_occurrence"] = "insert_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    sibling_index: int = Field(ge=0, le=MAX_NORMATIVE_OCCURRENCES)
    placement: BpmnSchemaPlacementV1
    preferred_prefix: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def prefix_is_valid(self):
        if self.preferred_prefix:
            validate_xml_ncname(self.preferred_prefix)
        return self


class BpmnUpsertOccurrenceV1(_OperationModel):
    kind: Literal["upsert_occurrence"] = "upsert_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    sibling_index: int = Field(ge=0, le=MAX_NORMATIVE_OCCURRENCES)
    placement: BpmnSchemaPlacementV1
    preferred_prefix: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def prefix_is_valid(self):
        if self.preferred_prefix:
            validate_xml_ncname(self.preferred_prefix)
        return self


class BpmnRemoveOccurrenceV1(_OperationModel):
    kind: Literal["remove_occurrence"] = "remove_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    placement: BpmnSchemaPlacementV1


class BpmnSetAttributeV1(_OperationModel):
    kind: Literal["set_attribute"] = "set_attribute"
    occurrence_key: NormativeKey
    name: BpmnExpandedNameV1
    lexical: str = Field(max_length=MAX_NORMATIVE_VALUE_BYTES)
    preferred_prefix: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def prefix_is_valid(self):
        if self.preferred_prefix:
            validate_xml_ncname(self.preferred_prefix)
        return self


class BpmnRemoveAttributeV1(_OperationModel):
    kind: Literal["remove_attribute"] = "remove_attribute"
    occurrence_key: NormativeKey
    name: BpmnExpandedNameV1


class BpmnTranslateDiSubtreeV1(_OperationModel):
    """Translate one selected BPMNDiagram without expanding it into scalar edits."""

    kind: Literal["translate_di_subtree"] = "translate_di_subtree"
    diagram_occurrence_key: NormativeKey
    dx: float
    dy: float

    @model_validator(mode="after")
    def translation_is_finite_and_non_empty(self):
        if not (-10_000_000 <= self.dx <= 10_000_000):
            raise ValueError("DI translation x delta is outside the supported canvas range")
        if not (-10_000_000 <= self.dy <= 10_000_000):
            raise ValueError("DI translation y delta is outside the supported canvas range")
        if self.dx == 0 and self.dy == 0:
            raise ValueError("DI translation must move the selected diagram")
        return self


class BpmnOrderedTextSegmentV1(_OperationModel):
    """One text slot: leading text or the tail after an exact direct child."""

    after_child_key: NormativeKey | None = None
    text: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)


class BpmnSetOrderedContentV1(_OperationModel):
    kind: Literal["set_ordered_content"] = "set_ordered_content"
    occurrence_key: NormativeKey
    segments: list[BpmnOrderedTextSegmentV1] = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_OCCURRENCES + 1,
    )


class BpmnValueSlotV1(_OperationModel):
    kind: Literal["attribute", "text"]
    attribute_name: BpmnExpandedNameV1 | None = None
    attribute_preferred_prefix: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def slot_shape_is_exact(self):
        if (self.kind == "attribute") != (self.attribute_name is not None):
            raise ValueError("Attribute slots require exactly one expanded attribute name")
        if self.attribute_preferred_prefix:
            validate_xml_ncname(self.attribute_preferred_prefix)
        return self


class BpmnSetLocalReferenceV1(_OperationModel):
    kind: Literal["set_local_reference"] = "set_local_reference"
    occurrence_key: NormativeKey
    slot: BpmnValueSlotV1
    target_occurrence_keys: list[NormativeKey] = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_OCCURRENCES,
    )


class BpmnSetExternalQNameReferenceV1(_OperationModel):
    kind: Literal["set_external_qname_reference"] = "set_external_qname_reference"
    occurrence_key: NormativeKey
    slot: BpmnValueSlotV1
    targets: list[BpmnNormativeExternalTargetV1] = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_OCCURRENCES,
    )


BpmnNormativeGraphOperationV1: TypeAlias = (
    BpmnInsertOccurrenceV1
    | BpmnUpsertOccurrenceV1
    | BpmnRemoveOccurrenceV1
    | BpmnSetAttributeV1
    | BpmnRemoveAttributeV1
    | BpmnTranslateDiSubtreeV1
    | BpmnSetOrderedContentV1
    | BpmnSetLocalReferenceV1
    | BpmnSetExternalQNameReferenceV1
)

BpmnNormativeGraphOperationPayloadV1: TypeAlias = Annotated[
    BpmnNormativeGraphOperationV1,
    Field(discriminator="kind"),
]


class BpmnNormativeOperationBatchV1(_OperationModel):
    """Bounded compare-and-swap envelope for one atomic authoring batch."""

    format: Literal["costruct.bpmn.normative-operation-batch.v1"] = (
        "costruct.bpmn.normative-operation-batch.v1"
    )
    expected_graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    operations: list[BpmnNormativeGraphOperationPayloadV1] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_BATCH_OPERATIONS,
    )


@dataclass(frozen=True, slots=True)
class BpmnGraphOperationDiagnosticV1:
    code: str
    message: str
    operation_index: int | None = None
    occurrence_key: str | None = None
    severity: Literal["error"] = "error"
    element_refs: tuple[str, ...] = ()
    normative_rule_id: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class _DiagnosticAccumulator:
    """Bound public diagnostics while retaining a deterministic full-set receipt."""

    def __init__(self) -> None:
        self.values: list[BpmnGraphOperationDiagnosticV1] = []
        self.total = 0
        self.digest = hashlib.sha256()
        self.sample_bytes = 0
        self.sample_keys: set[tuple[object, ...]] = set()

    @staticmethod
    def _utf8(value: object, limit: int) -> str:
        encoded = str(value).encode("utf-8")
        if len(encoded) <= limit:
            return encoded.decode("utf-8")
        return encoded[:limit].decode("utf-8", errors="ignore")

    def add(self, value: BpmnGraphOperationDiagnosticV1) -> None:
        safe = BpmnGraphOperationDiagnosticV1(
            code=self._utf8(value.code, 200),
            message=self._utf8(
                value.message,
                MAX_NORMATIVE_DIAGNOSTIC_MESSAGE_BYTES,
            ),
            operation_index=value.operation_index,
            occurrence_key=(
                self._utf8(value.occurrence_key, 256)
                if value.occurrence_key is not None
                else None
            ),
            element_refs=tuple(
                self._utf8(item, 256)
                for item in value.element_refs[:MAX_NORMATIVE_DIAGNOSTIC_REFS]
            ),
            normative_rule_id=(
                self._utf8(value.normative_rule_id, 256)
                if value.normative_rule_id is not None
                else None
            ),
        )
        encoded = json.dumps(
            safe.to_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        self.digest.update(len(encoded).to_bytes(8, "big"))
        self.digest.update(encoded)
        self.total += 1
        sample_key = (
            safe.code,
            safe.message,
            safe.operation_index,
            safe.occurrence_key,
            safe.element_refs,
            safe.normative_rule_id,
        )
        if (
            sample_key not in self.sample_keys
            and len(self.values) < MAX_NORMATIVE_PUBLIC_DIAGNOSTICS
            and self.sample_bytes + len(encoded)
            <= MAX_NORMATIVE_PUBLIC_DIAGNOSTIC_BYTES
        ):
            self.values.append(safe)
            self.sample_keys.add(sample_key)
            self.sample_bytes += len(encoded)

    def finish(self) -> tuple[BpmnGraphOperationDiagnosticV1, ...]:
        values = sorted(
            self.values,
            key=lambda item: (item.occurrence_key or "", item.code, item.message),
        )
        if self.total > len(self.values):
            values.append(BpmnGraphOperationDiagnosticV1(
                code="normative_operation_diagnostics_truncated",
                message=(
                    f"Public diagnostics include {len(self.values)} distinct bounded "
                    f"samples from {self.total} encountered findings; bounded-"
                    f"projection-sequence SHA-256={self.digest.hexdigest()}"
                ),
            ))
        return tuple(values)


@dataclass(frozen=True, slots=True)
class BpmnGraphOperationResultV1:
    """Accepted immutable graph, or the untouched input graph on rejection."""

    document: BpmnNormativeDocumentV1
    base_graph_sha256: str
    result_graph_sha256: str
    diagnostics: tuple[BpmnGraphOperationDiagnosticV1, ...] = ()
    applied: bool = False
    public_projection_committed: Literal[False] = False
    serialized_xml: str | None = None

    @property
    def valid(self) -> bool:
        return self.applied and not self.diagnostics

    @property
    def graph_batch_valid(self) -> bool:
        """This never implies projection, persistence, or version commit."""

        return self.valid


class BpmnNormativeGraphOperationError(ValueError):
    """Code-bearing error for read-only authority lookup helpers."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _Rejected(ValueError):
    def __init__(self, code: str, message: str, *, occurrence_key: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.occurrence_key = occurrence_key


def normative_authoring_graph_sha256(document: BpmnNormativeDocumentV1) -> str:
    """Hash the exact persisted authority, including occurrence-key spelling."""

    # This closed graph contract contains strings, bounded integers and booleans,
    # so these sorted bytes are identical to the original JSON hash contract.
    return hashlib.sha256(orjson.dumps(document.model_dump(mode="json"), option=orjson.OPT_SORT_KEYS)).hexdigest()


def _expanded(value: str | None) -> BpmnExpandedNameV1 | None:
    if not value:
        return None
    namespace, local_name = split_clark(value)
    return BpmnExpandedNameV1(namespace=namespace, local_name=local_name)


def _binding_model(binding: NormativeContentBinding) -> BpmnCompositorBindingV1:
    owner_type = _expanded(binding.owner_type_qname)
    declaring_owner_type = _expanded(binding.declaring_owner_type_qname)
    if owner_type is None or declaring_owner_type is None:  # pragma: no cover - registry invariant
        raise BpmnNormativeGraphOperationError(
            "schema_placement_authority_invalid",
            "The pinned registry returned an incomplete placement authority",
        )
    return BpmnCompositorBindingV1(
        format=binding.format,
        schema_bundle_sha256=binding.schema_bundle_sha256,
        registry_inventory_sha256=binding.registry_inventory_sha256,
        owner_type=owner_type,
        declaring_owner_type=declaring_owner_type,
        particle_element=_expanded(binding.particle_element_qname),
        compositor_path=list(binding.compositor_path),
        min_occurs=binding.min_occurs,
        max_occurs=binding.max_occurs,
        contextual_min_occurs=binding.contextual_min_occurs,
        contextual_max_occurs=binding.contextual_max_occurs,
        via_inheritance=binding.via_inheritance,
        via_substitution=binding.via_substitution,
        wildcard=binding.wildcard,
        wildcard_namespace=binding.wildcard_namespace,
        process_contents=binding.process_contents,
        element_abstract=binding.element_abstract,
        ordered_sequence_positions=list(binding.ordered_sequence_positions),
        exclusive_choice_branches=list(binding.exclusive_choice_branches),
        source_schema=binding.source_schema,
        source_line=binding.source_line,
    )


def _content_binding(
    child: BpmnNormativeOccurrenceV1,
) -> NormativeContentBinding | None:
    binding = child.compositor
    if binding is None:
        return None
    return NormativeContentBinding(
        format=binding.format,
        schema_bundle_sha256=binding.schema_bundle_sha256,
        registry_inventory_sha256=binding.registry_inventory_sha256,
        owner_type_qname=binding.owner_type.clark_name,
        declaring_owner_type_qname=binding.declaring_owner_type.clark_name,
        element_qname=child.name.clark_name,
        resolved_child_type_qname=(
            child.declared_type.clark_name if child.declared_type is not None else None
        ),
        particle_element_qname=(
            binding.particle_element.clark_name
            if binding.particle_element is not None
            else None
        ),
        compositor_path=tuple(binding.compositor_path),
        min_occurs=binding.min_occurs,
        max_occurs=binding.max_occurs,
        contextual_min_occurs=binding.contextual_min_occurs,
        contextual_max_occurs=binding.contextual_max_occurs,
        via_inheritance=binding.via_inheritance,
        via_substitution=binding.via_substitution,
        wildcard=binding.wildcard,
        wildcard_namespace=binding.wildcard_namespace,
        process_contents=binding.process_contents,
        element_abstract=binding.element_abstract,
        ordered_sequence_positions=tuple(binding.ordered_sequence_positions),
        exclusive_choice_branches=tuple(binding.exclusive_choice_branches),
        source_schema=binding.source_schema,
        source_line=binding.source_line,
    )


def resolve_normative_schema_placement(
    *,
    parent_type: BpmnExpandedNameV1,
    element_name: BpmnExpandedNameV1,
) -> BpmnSchemaPlacementV1:
    """Resolve one concrete child QName to an exact active schema particle."""

    binding = resolve_content_binding(
        parent_type_qname=parent_type.clark_name,
        child_element_qname=element_name.clark_name,
    )
    if binding is None:
        raise BpmnNormativeGraphOperationError(
            "schema_placement_not_found",
            f"No pinned-XSD particle accepts {element_name.clark_name!r} under {parent_type.clark_name!r}",
        )
    if binding.element_abstract:
        raise BpmnNormativeGraphOperationError(
            "schema_placement_abstract",
            f"The placement for {element_name.clark_name!r} is abstract",
        )
    return BpmnSchemaPlacementV1(
        element_name=element_name,
        declared_type=_expanded(binding.resolved_child_type_qname),
        binding=_binding_model(binding),
    )


def resolve_normative_child_placement(
    document: BpmnNormativeDocumentV1,
    *,
    parent_key: str,
    element_name: BpmnExpandedNameV1,
) -> BpmnSchemaPlacementV1:
    by_key = {item.key: item for item in document.occurrences}
    parent = by_key.get(parent_key)
    if parent is None:
        raise BpmnNormativeGraphOperationError(
            "parent_occurrence_not_found",
            f"Parent occurrence {parent_key!r} does not exist",
        )
    if parent.effective_type is None:
        raise BpmnNormativeGraphOperationError(
            "parent_type_unclassified",
            f"Parent occurrence {parent_key!r} has no pinned effective type",
        )
    return resolve_normative_schema_placement(
        parent_type=parent.effective_type,
        element_name=element_name,
    )


def _pinned_external_target(
    name: BpmnExpandedNameV1,
) -> BpmnNormativeExternalTargetV1 | None:
    registry = normative_xsd_registry()
    qname = name.clark_name
    if qname in registry.types:
        component_kind = "complexType"
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="complexType")
    elif qname in registry.simple_types:
        component_kind = "simpleType"
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="simpleType")
    elif qname in registry.elements:
        component_kind = "element"
        declared_type = _expanded(registry.element_type(qname))
    elif name.namespace == XSD_NS and name.local_name in _XSD_BUILTIN_TYPES:
        component_kind = "builtinType"
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="simpleType")
    else:
        return None
    return BpmnNormativeExternalTargetV1(
        kind="pinned_schema",
        name=name,
        component_kind=component_kind,
        declared_type=declared_type,
    )


def resolve_normative_external_qname_targets(
    document: BpmnNormativeDocumentV1,
    *,
    name: BpmnExpandedNameV1,
) -> tuple[BpmnNormativeExternalTargetV1, ...]:
    """Return exact pinned/import-receipt authority for one external QName."""

    pinned = _pinned_external_target(name)
    if pinned is not None:
        return (pinned,)
    registry = normative_xsd_registry()
    matches: list[BpmnNormativeExternalTargetV1] = []
    for receipt in document.import_receipts:
        root = safe_bpmn_xml_root(receipt.validated_xml)
        root_namespace, root_local = split_clark(str(root.tag))
        target_namespace = root.attrib.get("targetNamespace") or receipt.namespace
        if target_namespace != name.namespace:
            continue
        if root_namespace == BPMN_MODEL_NS and root_local == "definitions":
            for element in root.iter():
                xml_id = element.attrib.get("id")
                if xml_id != name.local_name:
                    continue
                matches.append(BpmnNormativeExternalTargetV1(
                    kind="imported_bpmn",
                    name=name,
                    import_namespace=receipt.namespace,
                    import_location=receipt.location,
                    content_sha256=receipt.content_sha256,
                    target_xml_id=xml_id,
                    component_kind=split_clark(str(element.tag))[1],
                    declared_type=_expanded(registry.element_type(str(element.tag))),
                ))
        elif root_namespace == XSD_NS and root_local == "schema":
            for element in root:
                if element.attrib.get("name") != name.local_name:
                    continue
                _namespace, declaration_kind = split_clark(str(element.tag))
                matches.append(BpmnNormativeExternalTargetV1(
                    kind="imported_xsd",
                    name=name,
                    import_namespace=receipt.namespace,
                    import_location=receipt.location,
                    content_sha256=receipt.content_sha256,
                    component_kind=declaration_kind,
                    declared_type=BpmnExpandedNameV1(
                        namespace=XSD_NS,
                        local_name=declaration_kind,
                    ),
                ))
    unique = {
        (
            item.kind,
            item.import_namespace,
            item.import_location,
            item.content_sha256,
            item.component_kind,
        ): item
        for item in matches
    }
    values = tuple(unique[key] for key in sorted(unique, key=lambda item: tuple(str(v) for v in item)))
    if not values:
        raise BpmnNormativeGraphOperationError(
            "external_qname_target_not_found",
            f"QName {name.clark_name!r} is absent from pinned schemas and persisted import receipts",
        )
    return values


def _simple_type_kind(type_qname: str | None, *, seen: frozenset[str] = frozenset()) -> str:
    if not type_qname or type_qname in seen:
        return "string"
    namespace, local_name = split_clark(type_qname)
    if namespace == XSD_NS:
        if local_name in {"QName", "ID", "IDREF", "IDREFS", "boolean", "decimal", "anyURI"}:
            return local_name
        if local_name in {
            "integer", "int", "long", "short", "byte", "nonNegativeInteger",
            "positiveInteger", "nonPositiveInteger", "negativeInteger",
            "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte",
        }:
            return "integer"
        if local_name in {"double", "float"}:
            return "decimal"
        return "string"
    simple = normative_xsd_registry().simple_types.get(type_qname)
    if simple is None:
        return "other"
    kinds = {
        _simple_type_kind(base, seen=seen | {type_qname})
        for base in simple.base_type_qnames
    }
    for candidate in (
        "QName", "ID", "IDREFS", "IDREF", "boolean", "integer", "decimal", "anyURI",
    ):
        if candidate in kinds:
            return candidate
    return "string"


def _scalar_value(lexical: str, type_qname: str | None) -> BpmnNormativeValueV1:
    kind = _simple_type_kind(type_qname)
    if kind in {"QName", "IDREF", "IDREFS"}:
        raise _Rejected(
            "reference_value_requires_target_operation",
            f"Typed {kind} values must be set with an occurrence-key/external-target operation",
        )
    normalized: str | None = None
    if kind == "ID":
        normalized = lexical.strip()
    elif kind == "boolean":
        normalized = "true" if lexical.strip() in {"true", "1"} else "false"
    elif kind in {"integer", "decimal", "anyURI"}:
        normalized = lexical.strip()
    return BpmnNormativeValueV1(
        lexical=lexical,
        kind=kind,  # type: ignore[arg-type]
        normalized=normalized,
        targets_resolved=True,
    )


@dataclass(frozen=True, slots=True)
class _AttributeAuthority:
    type_qname: str | None
    binding: BpmnAttributeBindingV1
    schema_default: str | None
    schema_fixed: str | None


def _attribute_authority(
    occurrence: BpmnNormativeOccurrenceV1,
    name: BpmnExpandedNameV1,
) -> _AttributeAuthority:
    effective_type = occurrence.effective_type.clark_name if occurrence.effective_type else None
    if name.namespace == _XSI_NS:
        raise _Rejected(
            "xsi_attribute_authoring_not_supported",
            "The first graph-authoring slice does not mutate xsi:* effective-type authority",
            occurrence_key=occurrence.key,
        )
    registry = normative_xsd_registry()
    matches = [
        item
        for item in registry.effective_attribute_placements(effective_type)
        if item.attribute_qname == name.clark_name
    ]
    if len(matches) != 1:
        raise _Rejected(
            "attribute_schema_placement_not_found",
            f"Attribute {name.clark_name!r} has no unique declared placement on {effective_type!r}",
            occurrence_key=occurrence.key,
        )
    placement = matches[0]
    rule = placement.rule
    return _AttributeAuthority(
        type_qname=rule.type_qname,
        binding=BpmnAttributeBindingV1(
            schema_bundle_sha256=registry.bundle_sha256,
            registry_inventory_sha256=registry.inventory_sha256,
            kind="declared",
            owner_type=_expanded(placement.owner_type_qname),
            declaring_owner_type=_expanded(placement.declaring_owner_type_qname),
            attribute_name=name,
            declared_type=_expanded(rule.type_qname),
            use=rule.use,
            schema_default=rule.default,
            schema_fixed=rule.fixed,
            enum_values=list(rule.enum_values),
            enum_is_exhaustive=rule.enum_is_exhaustive,
            via_inheritance=placement.via_inheritance,
            source_schema=rule.source_schema,
            source_line=rule.source_line,
        ),
        schema_default=rule.default,
        schema_fixed=rule.fixed,
    )


def _domain(namespace: str) -> Literal["semantic", "bpmndi", "di", "dc", "foreign"]:
    return {
        BPMN_MODEL_NS: "semantic",
        BPMN_DI_NS: "bpmndi",
        OMG_DI_NS: "di",
        OMG_DC_NS: "dc",
    }.get(namespace, "foreign")  # type: ignore[return-value]


class _GraphState:
    def __init__(self, document: BpmnNormativeDocumentV1) -> None:
        self.document = document
        self.by_key = {item.key: item for item in document.occurrences}
        self.ordered = list(document.occurrences)

    def require(self, key: str) -> BpmnNormativeOccurrenceV1:
        occurrence = self.by_key.get(key)
        if occurrence is None:
            raise _Rejected(
                "occurrence_not_found",
                f"Occurrence {key!r} does not exist",
                occurrence_key=key,
            )
        return occurrence

    def replace(self, occurrence: BpmnNormativeOccurrenceV1) -> None:
        self.by_key[occurrence.key] = occurrence

    def rebuild(self) -> None:
        root_key = self.document.definitions_key
        if root_key not in self.by_key:
            raise _Rejected("definitions_occurrence_removed", "The definitions root cannot be removed")
        ordered: list[BpmnNormativeOccurrenceV1] = []
        visiting: set[str] = set()
        visited: set[str] = set()

        # A recursive closure captures itself and this complete graph until
        # cyclic collection. Keep traversal on an explicit stack so releasing
        # the operation also releases its old revision immediately.
        pending = [(root_key, None, 0, 0, False)]
        while pending:
            key, parent_key, index, depth, leaving = pending.pop()
            if leaving:
                visiting.remove(key)
                visited.add(key)
                continue
            if key in visiting:
                raise _Rejected("occurrence_cycle", f"Occurrence ownership contains a cycle at {key!r}")
            if key in visited:
                raise _Rejected("occurrence_multiple_parents", f"Occurrence {key!r} has multiple parents")
            occurrence = self.require(key)
            visiting.add(key)
            updated = occurrence if (
                occurrence.parent_key == parent_key
                and occurrence.sibling_index == index
                and occurrence.depth == depth
            ) else occurrence.model_copy(update={
                "parent_key": parent_key,
                "sibling_index": index,
                "depth": depth,
            })
            self.by_key[key] = updated
            ordered.append(updated)
            pending.append((key, parent_key, index, depth, True))
            pending.extend(
                (child_key, key, child_index, depth + 1, False)
                for child_index, child_key in reversed(list(enumerate(updated.child_keys)))
            )

        if visited != set(self.by_key):
            orphaned = sorted(set(self.by_key) - visited)
            raise _Rejected(
                "occurrence_graph_not_closed",
                f"Occurrence graph contains unreachable keys: {orphaned!r}",
            )
        self.ordered = ordered

    def candidate(self) -> BpmnNormativeDocumentV1:
        self.rebuild()
        root = self.require(self.document.definitions_key)
        semantic_roots = [
            key for key in root.child_keys if self.require(key).domain == "semantic"
        ]
        di_roots = [
            key for key in root.child_keys if self.require(key).domain == "bpmndi"
        ]
        payload = self.document.model_dump(mode="json", exclude={"occurrences"})
        payload.update({
            "occurrences": [item.model_dump(mode="json") for item in self.ordered],
            "semantic_root_keys": semantic_roots,
            "di_root_keys": di_roots,
        })
        return BpmnNormativeDocumentV1.model_validate(payload)


def _assert_active_placement(
    parent: BpmnNormativeOccurrenceV1,
    supplied: BpmnSchemaPlacementV1,
) -> BpmnSchemaPlacementV1:
    if parent.effective_type is None:
        raise _Rejected(
            "parent_type_unclassified",
            f"Parent occurrence {parent.key!r} has no pinned effective type",
            occurrence_key=parent.key,
        )
    try:
        active = resolve_normative_schema_placement(
            parent_type=parent.effective_type,
            element_name=supplied.element_name,
        )
    except BpmnNormativeGraphOperationError as error:
        raise _Rejected(error.code, str(error), occurrence_key=parent.key) from error
    if active != supplied:
        raise _Rejected(
            "schema_placement_authority_mismatch",
            "The supplied child placement does not exactly match the active pinned registry",
            occurrence_key=parent.key,
        )
    if active.binding.wildcard:
        raise _Rejected(
            "wildcard_occurrence_authoring_not_supported",
            "The first graph-authoring slice does not create opaque wildcard subtrees",
            occurrence_key=parent.key,
        )
    return active


def _inferred_prefix(parent: BpmnNormativeOccurrenceV1, placement: BpmnSchemaPlacementV1) -> str:
    if parent.name.namespace == placement.element_name.namespace:
        return parent.preferred_prefix
    return {
        BPMN_MODEL_NS: "bpmn",
        BPMN_DI_NS: "bpmndi",
        OMG_DI_NS: "di",
        OMG_DC_NS: "dc",
    }.get(placement.element_name.namespace, "")


def _insert_or_upsert(
    state: _GraphState,
    operation: BpmnInsertOccurrenceV1 | BpmnUpsertOccurrenceV1,
    *,
    upsert: bool,
) -> None:
    parent = state.require(operation.parent_key)
    active = _assert_active_placement(parent, operation.placement)
    existing = state.by_key.get(operation.occurrence_key)
    child_keys = list(parent.child_keys)
    if existing is not None and not upsert:
        raise _Rejected(
            "occurrence_key_already_exists",
            f"Occurrence key {operation.occurrence_key!r} already exists",
            occurrence_key=operation.occurrence_key,
        )
    if existing is not None:
        if (
            existing.parent_key != parent.key
            or existing.name != active.element_name
            or existing.declared_type != active.declared_type
            or existing.compositor != active.binding
        ):
            raise _Rejected(
                "upsert_occurrence_identity_mismatch",
                "An upsert may only reuse the same parent, concrete QName, declared type, and exact particle",
                occurrence_key=existing.key,
            )
        child_keys.remove(existing.key)
        if operation.sibling_index > len(child_keys):
            raise _Rejected(
                "sibling_index_out_of_range",
                f"Sibling index {operation.sibling_index} exceeds {len(child_keys)}",
                occurrence_key=existing.key,
            )
        child_keys.insert(operation.sibling_index, existing.key)
        prefix = existing.preferred_prefix if operation.preferred_prefix is None else operation.preferred_prefix
        state.replace(existing.model_copy(update={"preferred_prefix": prefix}))
    else:
        if len(state.by_key) >= MAX_NORMATIVE_OCCURRENCES:
            raise _Rejected(
                "normative_occurrence_limit_exceeded",
                "The normative occurrence resource limit has been reached",
            )
        if operation.sibling_index > len(child_keys):
            raise _Rejected(
                "sibling_index_out_of_range",
                f"Sibling index {operation.sibling_index} exceeds {len(child_keys)}",
                occurrence_key=operation.occurrence_key,
            )
        prefix = (
            _inferred_prefix(parent, active)
            if operation.preferred_prefix is None
            else operation.preferred_prefix
        )
        child = BpmnNormativeOccurrenceV1(
            key=operation.occurrence_key,
            parent_key=parent.key,
            child_keys=[],
            sibling_index=operation.sibling_index,
            depth=parent.depth + 1,
            name=active.element_name,
            preferred_prefix=prefix,
            declared_type=active.declared_type,
            effective_type=active.declared_type,
            namespace_declarations=[],
            attributes=[],
            text=None,
            tail=None,
            xml_id=None,
            compositor=active.binding,
            foreign_authority_key=None,
            domain=_domain(active.element_name.namespace),
            source_line=None,
        )
        state.by_key[child.key] = child
        child_keys.insert(operation.sibling_index, child.key)
    state.replace(parent.model_copy(update={"child_keys": child_keys}))


def _remove_occurrence(state: _GraphState, operation: BpmnRemoveOccurrenceV1) -> None:
    occurrence = state.require(operation.occurrence_key)
    parent = state.require(operation.parent_key)
    _assert_active_placement(parent, operation.placement)
    if occurrence.parent_key != parent.key or occurrence.compositor != operation.placement.binding:
        raise _Rejected(
            "remove_occurrence_identity_mismatch",
            "Removal parent and exact particle do not identify the target occurrence",
            occurrence_key=occurrence.key,
        )
    if occurrence.name != operation.placement.element_name:
        raise _Rejected(
            "remove_occurrence_identity_mismatch",
            "Removal concrete QName does not identify the target occurrence",
            occurrence_key=occurrence.key,
        )
    removed: set[str] = set()
    stack = [occurrence.key]
    while stack:
        key = stack.pop()
        removed.add(key)
        stack.extend(state.require(key).child_keys)
    for key in removed:
        state.by_key.pop(key, None)
    state.replace(parent.model_copy(update={
        "child_keys": [key for key in parent.child_keys if key != occurrence.key],
    }))


def _set_attribute(state: _GraphState, operation: BpmnSetAttributeV1) -> None:
    occurrence = state.require(operation.occurrence_key)
    authority = _attribute_authority(occurrence, operation.name)
    rule = normative_xsd_registry().attribute_rule(
        type_qname=occurrence.effective_type.clark_name if occurrence.effective_type else None,
        namespace=operation.name.namespace,
        local_name=operation.name.local_name,
    )
    if rule is None:  # pragma: no cover - authority proves this
        raise _Rejected("attribute_schema_placement_not_found", "Attribute placement disappeared")
    value_error = normative_xsd_registry().attribute_value_error(rule, operation.lexical)
    if value_error is not None:
        raise _Rejected(
            "attribute_lexical_value_invalid",
            f"Attribute {operation.name.clark_name!r} {value_error}",
            occurrence_key=occurrence.key,
        )
    value = _scalar_value(operation.lexical, authority.type_qname)
    attribute = BpmnNormativeAttributeV1(
        name=operation.name,
        preferred_prefix=operation.preferred_prefix,
        value=value,
        declared_type=_expanded(authority.type_qname),
        binding=authority.binding,
        specified=True,
        schema_default=authority.schema_default,
        schema_fixed=authority.schema_fixed,
    )
    attributes = [item for item in occurrence.attributes if item.name != operation.name]
    attributes.append(attribute)
    attributes.sort(key=lambda item: item.name.clark_name)
    xml_id = occurrence.xml_id
    if value.kind == "ID":
        xml_id = value.normalized or value.lexical.strip()
    state.replace(occurrence.model_copy(update={"attributes": attributes, "xml_id": xml_id}))


def _remove_attribute(state: _GraphState, operation: BpmnRemoveAttributeV1) -> None:
    occurrence = state.require(operation.occurrence_key)
    _attribute_authority(occurrence, operation.name)
    removed = next((item for item in occurrence.attributes if item.name == operation.name), None)
    attributes = [item for item in occurrence.attributes if item.name != operation.name]
    xml_id = None if removed is not None and removed.value.kind == "ID" else occurrence.xml_id
    state.replace(occurrence.model_copy(update={"attributes": attributes, "xml_id": xml_id}))


def _di_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return format(value, ".6f").rstrip("0").rstrip(".")


def _translate_di_subtree(
    state: _GraphState,
    operation: BpmnTranslateDiSubtreeV1,
) -> None:
    root = state.require(operation.diagram_occurrence_key)
    if root.name.namespace != BPMN_DI_NS or root.name.local_name != "BPMNDiagram":
        raise _Rejected(
            "bpmn_di_aggregate_root_invalid",
            "The aggregate translation must target one BPMNDiagram occurrence",
            occurrence_key=root.key,
        )
    descendants: set[str] = set()
    stack = [root.key]
    while stack:
        key = stack.pop()
        if key in descendants:
            continue
        descendants.add(key)
        stack.extend(state.require(key).child_keys)

    translated = 0
    for key in descendants:
        occurrence = state.require(key)
        coordinate_names: tuple[str, ...] = ()
        if occurrence.name.namespace == OMG_DC_NS and occurrence.name.local_name == "Bounds":
            coordinate_names = ("x", "y")
        elif occurrence.name.namespace == OMG_DI_NS and occurrence.name.local_name == "waypoint":
            coordinate_names = ("x", "y")
        if not coordinate_names:
            continue
        for local_name, delta in zip(coordinate_names, (operation.dx, operation.dy), strict=True):
            attribute = next((
                item for item in occurrence.attributes
                if item.name.namespace == "" and item.name.local_name == local_name
            ), None)
            if attribute is None:
                raise _Rejected(
                    "bpmn_di_aggregate_coordinate_missing",
                    "A diagram coordinate required for aggregate translation is missing",
                    occurrence_key=occurrence.key,
                )
            try:
                coordinate = float(attribute.value.lexical) + delta
            except ValueError as error:
                raise _Rejected(
                    "bpmn_di_aggregate_coordinate_invalid",
                    "A diagram coordinate is not numeric",
                    occurrence_key=occurrence.key,
                ) from error
            if not -10_000_000 <= coordinate <= 10_000_000:
                raise _Rejected(
                    "bpmn_di_aggregate_coordinate_out_of_range",
                    "The aggregate translation would exceed the supported canvas range",
                    occurrence_key=occurrence.key,
                )
            _set_attribute(state, BpmnSetAttributeV1(
                occurrence_key=occurrence.key,
                name=attribute.name,
                lexical=_di_number(coordinate),
                preferred_prefix=attribute.preferred_prefix,
            ))
            translated += 1
    if translated == 0:
        raise _Rejected(
            "bpmn_di_aggregate_geometry_missing",
            "The selected BPMNDiagram has no coordinates to translate",
            occurrence_key=root.key,
        )


def _set_ordered_content(state: _GraphState, operation: BpmnSetOrderedContentV1) -> None:
    occurrence = state.require(operation.occurrence_key)
    expected = [None, *occurrence.child_keys]
    actual = [item.after_child_key for item in operation.segments]
    if actual != expected:
        def bounded_anchor_identity(values: list[str | None]) -> str:
            digest = hashlib.sha256()
            for index, value in enumerate(values):
                digest.update(str(index).encode())
                digest.update(b"\0")
                digest.update(json.dumps(value, separators=(",", ":")).encode())
                digest.update(b"\0")
            return (
                f"count={len(values)}, first={values[:8]!r}, "
                f"sha256={digest.hexdigest()}"
            )

        raise _Rejected(
            "ordered_content_slots_mismatch",
            "Ordered content anchors do not match the authoritative child slots "
            f"(expected {bounded_anchor_identity(expected)}; "
            f"received {bounded_anchor_identity(actual)})",
            occurrence_key=occurrence.key,
        )
    leading = operation.segments[0].text
    text_value = None
    if leading is not None:
        type_qname = occurrence.effective_type.clark_name if occurrence.effective_type else None
        text_value = _scalar_value(leading, type_qname)
    state.replace(occurrence.model_copy(update={"text": text_value}))
    for segment in operation.segments[1:]:
        child = state.require(segment.after_child_key or "")
        state.replace(child.model_copy(update={"tail": segment.text}))


def _namespace_context(state: _GraphState, occurrence_key: str) -> dict[str, str]:
    chain: list[BpmnNormativeOccurrenceV1] = []
    cursor: str | None = occurrence_key
    while cursor is not None:
        occurrence = state.require(cursor)
        chain.append(occurrence)
        cursor = occurrence.parent_key
    values: dict[str, str] = {}
    for occurrence in reversed(chain):
        for declaration in occurrence.namespace_declarations:
            values[declaration.prefix] = declaration.namespace
        if occurrence.name.namespace:
            values.setdefault(occurrence.preferred_prefix, occurrence.name.namespace)
        for attribute in occurrence.attributes:
            if attribute.name.namespace and attribute.preferred_prefix:
                values.setdefault(attribute.preferred_prefix, attribute.name.namespace)
    values.setdefault("xml", "http://www.w3.org/XML/1998/namespace")
    return values


def _qname_lexical(
    state: _GraphState,
    source_key: str,
    name: BpmnExpandedNameV1,
    *,
    preferred_base: str,
) -> str:
    if not name.namespace:
        return name.local_name
    namespaces = _namespace_context(state, source_key)
    matching = sorted(
        prefix for prefix, namespace in namespaces.items()
        if prefix and prefix not in {"xml", "xmlns"} and namespace == name.namespace
    )
    if matching:
        prefix = matching[0]
    else:
        prefix = preferred_base
        suffix = 1
        while prefix in namespaces and namespaces[prefix] != name.namespace:
            prefix = f"{preferred_base}{suffix}"
            suffix += 1
        occurrence = state.require(source_key)
        declarations = [
            item for item in occurrence.namespace_declarations if item.prefix != prefix
        ]
        declarations.append(BpmnNamespaceDeclarationV1(prefix=prefix, namespace=name.namespace))
        declarations.sort(key=lambda item: item.prefix)
        state.replace(occurrence.model_copy(update={"namespace_declarations": declarations}))
    return f"{prefix}:{name.local_name}"


def _reference_slot_authority(
    occurrence: BpmnNormativeOccurrenceV1,
    slot: BpmnValueSlotV1,
) -> tuple[str | None, _AttributeAuthority | None]:
    if slot.kind == "text":
        type_qname = occurrence.effective_type.clark_name if occurrence.effective_type else None
        return type_qname, None
    assert slot.attribute_name is not None  # model invariant
    authority = _attribute_authority(occurrence, slot.attribute_name)
    return authority.type_qname, authority


def _set_reference_slot(
    state: _GraphState,
    occurrence_key: str,
    slot: BpmnValueSlotV1,
    value: BpmnNormativeValueV1,
    authority: _AttributeAuthority | None,
) -> None:
    occurrence = state.require(occurrence_key)
    if slot.kind == "text":
        state.replace(occurrence.model_copy(update={"text": value}))
        return
    assert slot.attribute_name is not None and authority is not None
    attribute = BpmnNormativeAttributeV1(
        name=slot.attribute_name,
        preferred_prefix=slot.attribute_preferred_prefix,
        value=value,
        declared_type=_expanded(authority.type_qname),
        binding=authority.binding,
        specified=True,
        schema_default=authority.schema_default,
        schema_fixed=authority.schema_fixed,
    )
    attributes = [item for item in occurrence.attributes if item.name != slot.attribute_name]
    attributes.append(attribute)
    attributes.sort(key=lambda item: item.name.clark_name)
    state.replace(occurrence.model_copy(update={"attributes": attributes}))


def _definitions_target_namespace(state: _GraphState) -> str:
    root = state.require(state.document.definitions_key)
    return next((
        item.value.lexical
        for item in root.attributes
        if item.name.namespace == "" and item.name.local_name == "targetNamespace"
    ), "")


def _set_local_reference(state: _GraphState, operation: BpmnSetLocalReferenceV1) -> None:
    source = state.require(operation.occurrence_key)
    type_qname, authority = _reference_slot_authority(source, operation.slot)
    kind = _simple_type_kind(type_qname)
    targets = [state.require(key) for key in operation.target_occurrence_keys]
    if any(target.xml_id is None for target in targets):
        raise _Rejected(
            "local_reference_target_has_no_xml_id",
            "Every local reference target must carry a specified typed XML ID",
            occurrence_key=source.key,
        )
    ids = [target.xml_id or "" for target in targets]
    if kind == "IDREF" and len(targets) != 1:
        raise _Rejected(
            "local_reference_cardinality_invalid",
            "An IDREF slot requires exactly one occurrence target",
            occurrence_key=source.key,
        )
    if kind == "IDREFS":
        lexical = " ".join(ids)
        value = BpmnNormativeValueV1(
            lexical=lexical,
            kind="IDREFS",
            normalized=lexical,
            resolved_idrefs=ids,
            resolved_occurrence_keys=operation.target_occurrence_keys,
            targets_resolved=True,
        )
    elif kind == "IDREF":
        value = BpmnNormativeValueV1(
            lexical=ids[0],
            kind="IDREF",
            normalized=ids[0],
            resolved_idrefs=ids,
            resolved_occurrence_keys=operation.target_occurrence_keys,
            targets_resolved=True,
        )
    elif kind == "QName" and len(targets) == 1:
        qname = BpmnExpandedNameV1(
            namespace=_definitions_target_namespace(state),
            local_name=ids[0],
        )
        lexical = _qname_lexical(state, source.key, qname, preferred_base="tns")
        value = BpmnNormativeValueV1(
            lexical=lexical,
            kind="QName",
            resolved_qnames=[qname],
            resolved_occurrence_keys=operation.target_occurrence_keys,
            targets_resolved=True,
        )
    elif kind == "QName":
        raise _Rejected(
            "local_reference_cardinality_invalid",
            "A QName slot requires exactly one occurrence target",
            occurrence_key=source.key,
        )
    else:
        raise _Rejected(
            "slot_is_not_reference_typed",
            f"The selected slot has schema value kind {kind!r}, not QName/IDREF/IDREFS",
            occurrence_key=source.key,
        )
    _set_reference_slot(state, source.key, operation.slot, value, authority)


def _set_external_reference(
    state: _GraphState,
    operation: BpmnSetExternalQNameReferenceV1,
) -> None:
    source = state.require(operation.occurrence_key)
    type_qname, authority = _reference_slot_authority(source, operation.slot)
    if _simple_type_kind(type_qname) != "QName":
        raise _Rejected(
            "external_target_requires_qname_slot",
            "External targets can only be assigned to a schema-typed QName slot",
            occurrence_key=source.key,
        )
    name = operation.targets[0].name
    if any(item.name != name for item in operation.targets):
        raise _Rejected(
            "external_target_name_mismatch",
            "Every external component candidate must share one expanded QName",
            occurrence_key=source.key,
        )
    lexical = _qname_lexical(state, source.key, name, preferred_base="ref")
    value = BpmnNormativeValueV1(
        lexical=lexical,
        kind="QName",
        resolved_qnames=[name],
        external_targets=operation.targets,
        targets_resolved=True,
    )
    _set_reference_slot(state, source.key, operation.slot, value, authority)


def _apply_one(state: _GraphState, operation: BpmnNormativeGraphOperationV1) -> None:
    if isinstance(operation, BpmnInsertOccurrenceV1):
        _insert_or_upsert(state, operation, upsert=False)
    elif isinstance(operation, BpmnUpsertOccurrenceV1):
        _insert_or_upsert(state, operation, upsert=True)
    elif isinstance(operation, BpmnRemoveOccurrenceV1):
        _remove_occurrence(state, operation)
    elif isinstance(operation, BpmnSetAttributeV1):
        _set_attribute(state, operation)
    elif isinstance(operation, BpmnRemoveAttributeV1):
        _remove_attribute(state, operation)
    elif isinstance(operation, BpmnTranslateDiSubtreeV1):
        _translate_di_subtree(state, operation)
    elif isinstance(operation, BpmnSetOrderedContentV1):
        _set_ordered_content(state, operation)
    elif isinstance(operation, BpmnSetLocalReferenceV1):
        _set_local_reference(state, operation)
    elif isinstance(operation, BpmnSetExternalQNameReferenceV1):
        _set_external_reference(state, operation)
    else:  # pragma: no cover - type boundary guard
        raise _Rejected(
            "operation_type_unsupported",
            f"Unsupported normative graph operation type {type(operation).__name__!r}",
        )


def _content_diagnostics(
    document: BpmnNormativeDocumentV1,
) -> tuple[BpmnGraphOperationDiagnosticV1, ...]:
    by_key = {item.key: item for item in document.occurrences}
    diagnostics = _DiagnosticAccumulator()
    registry = normative_xsd_registry()
    for parent in document.occurrences:
        type_qname = parent.effective_type.clark_name if parent.effective_type else None
        if type_qname not in registry.types:
            continue
        children = [by_key[key] for key in parent.child_keys]
        if any(child.compositor is None for child in children):
            # Opaque descendants remain owned and validated by their wildcard boundary.
            continue
        report = validate_sibling_content(
            parent_element_qname=parent.name.clark_name,
            parent_type_qname=type_qname,
            child_element_qnames=[child.name.clark_name for child in children],
            supplied_bindings=[_content_binding(child) for child in children],
            child_xsi_type_qnames=[
                (
                    child.effective_type.clark_name
                    if child.effective_type is not None
                    and any(
                        attribute.name.namespace == _XSI_NS
                        and attribute.name.local_name == "type"
                        for attribute in child.attributes
                    )
                    else None
                )
                for child in children
            ],
        )
        for finding in report.errors:
            occurrence_key = (
                children[finding.sibling_index].key
                if finding.sibling_index is not None
                and finding.sibling_index < len(children)
                else parent.key
            )
            diagnostics.add(BpmnGraphOperationDiagnosticV1(
                code=finding.code,
                message=finding.message,
                occurrence_key=occurrence_key,
            ))
    return diagnostics.finish()


def _type_derives_from(type_qname: str | None, base_qname: str) -> bool:
    registry = normative_xsd_registry()
    seen: set[str] = set()
    current = type_qname
    while current is not None and current not in seen:
        if current == base_qname:
            return True
        seen.add(current)
        definition = registry.types.get(current)
        current = definition.base_type_qname if definition is not None else None
    return False


def _direct_children(
    occurrence: BpmnNormativeOccurrenceV1,
    by_key: dict[str, BpmnNormativeOccurrenceV1],
    local_name: str,
) -> list[BpmnNormativeOccurrenceV1]:
    return [
        by_key[key]
        for key in occurrence.child_keys
        if by_key[key].name.namespace == BPMN_MODEL_NS
        and by_key[key].name.local_name == local_name
    ]


def _resolved_child_targets(
    occurrence: BpmnNormativeOccurrenceV1,
    by_key: dict[str, BpmnNormativeOccurrenceV1],
    local_name: str,
) -> list[tuple[BpmnNormativeOccurrenceV1, str]]:
    values: list[tuple[BpmnNormativeOccurrenceV1, str]] = []
    for child in _direct_children(occurrence, by_key, local_name):
        if child.text is None:
            continue
        values.extend((child, key) for key in child.text.resolved_occurrence_keys)
    return values


def _attribute_value(
    occurrence: BpmnNormativeOccurrenceV1,
    local_name: str,
) -> BpmnNormativeValueV1 | None:
    attribute = next((
        item for item in occurrence.attributes
        if item.name.namespace == "" and item.name.local_name == local_name
    ), None)
    return attribute.value if attribute is not None else None


def _effective_boolean_attribute(
    occurrence: BpmnNormativeOccurrenceV1,
    local_name: str,
) -> bool | None:
    value = _attribute_value(occurrence, local_name)
    lexical: str | None = value.lexical if value is not None else None
    if lexical is None and occurrence.effective_type is not None:
        placement = next((
            item
            for item in normative_xsd_registry().effective_attribute_placements(
                occurrence.effective_type.clark_name
            )
            if item.attribute_qname == local_name
        ), None)
        if placement is not None:
            lexical = placement.rule.fixed or placement.rule.default
    if lexical is None:
        return None
    if lexical in {"true", "1"}:
        return True
    if lexical in {"false", "0"}:
        return False
    return None


def _item_subject_identity(
    occurrence: BpmnNormativeOccurrenceV1,
    by_key: dict[str, BpmnNormativeOccurrenceV1],
    *,
    seen: frozenset[str] = frozenset(),
) -> tuple[object, ...] | None:
    if occurrence.key in seen:
        return ("invalid_backing_cycle", occurrence.key)
    value = _attribute_value(occurrence, "itemSubjectRef")
    if value is not None:
        if value.resolved_occurrence_keys:
            return ("local", value.resolved_occurrence_keys[0])
        if value.external_targets:
            target = value.external_targets[0]
            return (
                target.kind,
                target.name.clark_name,
                target.import_namespace,
                target.import_location,
                target.content_sha256,
            )
        return ("expanded", value.resolved_qnames[0].clark_name)
    backing_name = {
        "dataObjectReference": "dataObjectRef",
        "dataStoreReference": "dataStoreRef",
    }.get(occurrence.name.local_name)
    if backing_name is None:
        return None
    backing = _attribute_value(occurrence, backing_name)
    if backing is None:
        return None
    if len(backing.resolved_occurrence_keys) == 1:
        target = by_key.get(backing.resolved_occurrence_keys[0])
        if target is None:
            return ("invalid_backing_target", backing.resolved_occurrence_keys[0])
        return _item_subject_identity(
            target,
            by_key,
            seen=seen | {occurrence.key},
        )
    if backing.external_targets:
        target = backing.external_targets[0]
        return (
            "external_backing",
            target.kind,
            target.name.clark_name,
            target.import_namespace,
            target.import_location,
            target.content_sha256,
        )
    return ("invalid_backing_ambiguity", occurrence.key)


def _semantic_authoring_diagnostics(
    document: BpmnNormativeDocumentV1,
) -> tuple[BpmnGraphOperationDiagnosticV1, ...]:
    """BPMN semantic constraints that XML Schema/IDREF typing cannot express."""

    by_key = {item.key: item for item in document.occurrences}
    diagnostics = _DiagnosticAccumulator()

    def append(
        code: str,
        message: str,
        occurrence_key: str,
        *,
        normative_rule_id: str | None = None,
    ) -> None:
        diagnostics.add(BpmnGraphOperationDiagnosticV1(
            code=code,
            message=message,
            occurrence_key=occurrence_key,
            normative_rule_id=normative_rule_id,
        ))

    # Bind prose-only semantic prohibitions to the same checksum-pinned rule
    # authority used by raw XML, native validation, and standard import.  Do
    # this before the ordinary Activity-IO checks so one forbidden placement
    # produces exactly one row-specific diagnostic rather than incidental
    # set/reference errors from its descendants.
    direct_io_rule = embedded_subprocess_direct_io_rule()
    prohibited_child_keys: set[str] = set()
    prohibited_subtree_keys: set[str] = set()
    for owner in document.occurrences:
        owner_type = owner.effective_type.clark_name if owner.effective_type else None
        for child_key in owner.child_keys:
            child = by_key[child_key]
            if not semantic_rule_applies_to_xml_child(
                direct_io_rule,
                owner_element_qname=owner.name.clark_name,
                child_element_qname=child.name.clark_name,
                owner_effective_type_qname=owner_type,
            ):
                continue
            prohibited_child_keys.add(child.key)
            append(
                "subprocess_direct_io_not_allowed",
                (
                    "Embedded SubProcess, AdHocSubProcess, and Transaction "
                    "owners cannot define direct Activity IO or "
                    "DataAssociations"
                ),
                child.key,
                normative_rule_id=direct_io_rule.rule_id,
            )
            pending = [child.key]
            while pending:
                occurrence_key = pending.pop()
                if occurrence_key in prohibited_subtree_keys:
                    continue
                prohibited_subtree_keys.add(occurrence_key)
                pending.extend(by_key[occurrence_key].child_keys)

    for io_item in (
        item for item in document.occurrences
        if item.name.namespace == BPMN_MODEL_NS
        and item.name.local_name in {"dataInput", "dataOutput"}
        and item.key not in prohibited_subtree_keys
    ):
        subject = _attribute_value(io_item, "itemSubjectRef")
        if subject is None or len(subject.resolved_occurrence_keys) != 1:
            continue
        item_definition = by_key.get(subject.resolved_occurrence_keys[0])
        if (
            item_definition is None
            or item_definition.name.namespace != BPMN_MODEL_NS
            or item_definition.name.local_name != "itemDefinition"
        ):
            continue
        io_collection = _effective_boolean_attribute(io_item, "isCollection")
        definition_collection = _effective_boolean_attribute(
            item_definition,
            "isCollection",
        )
        if (
            io_collection is not None
            and definition_collection is not None
            and io_collection != definition_collection
        ):
            append(
                "io_item_definition_collection_mismatch",
                "DataInput/DataOutput isCollection must equal its referenced ItemDefinition isCollection",
                io_item.key,
            )

    for io_specification in (
        item for item in document.occurrences
        if item.name.namespace == BPMN_MODEL_NS
        and item.name.local_name == "ioSpecification"
        and item.key not in prohibited_child_keys
    ):
        owner = by_key.get(io_specification.parent_key or "")
        owner_type = (
            owner.effective_type.clark_name
            if owner is not None and owner.effective_type is not None
            else None
        )
        if (
            owner is not None
            and _type_derives_from(
                owner_type,
                clark(BPMN_MODEL_NS, "tCallActivity"),
            )
            and _attribute_value(owner, "calledElement") is not None
        ):
            append(
                "call_activity_io_callable_match_unverified",
                "A CallActivity ioSpecification must exactly match its resolved CallableElement; this structural comparison is not yet supported",
                io_specification.key,
            )
        data_inputs = _direct_children(io_specification, by_key, "dataInput")
        data_outputs = _direct_children(io_specification, by_key, "dataOutput")
        input_sets = _direct_children(io_specification, by_key, "inputSet")
        output_sets = _direct_children(io_specification, by_key, "outputSet")
        input_keys = {item.key for item in data_inputs}
        output_keys = {item.key for item in data_outputs}
        input_set_keys = {item.key for item in input_sets}
        output_set_keys = {item.key for item in output_sets}
        covered_inputs: set[str] = set()
        covered_outputs: set[str] = set()
        input_to_output: set[tuple[str, str]] = set()
        output_to_input: set[tuple[str, str]] = set()

        for input_set in input_sets:
            primary = _resolved_child_targets(input_set, by_key, "dataInputRefs")
            primary_keys = {target for _site, target in primary if target in input_keys}
            covered_inputs.update(primary_keys)
            for site_name in (
                "dataInputRefs", "optionalInputRefs", "whileExecutingInputRefs",
            ):
                for site, target in _resolved_child_targets(input_set, by_key, site_name):
                    if target not in input_keys:
                        append(
                            "io_set_reference_owner_mismatch",
                            f"{site_name} must target a DataInput in the same ioSpecification",
                            site.key,
                        )
                    if site_name == "optionalInputRefs" and target not in primary_keys:
                        append(
                            "io_optional_input_not_primary",
                            "optionalInputRefs must be a subset of this InputSet's dataInputRefs",
                            site.key,
                        )
                    if site_name == "whileExecutingInputRefs" and target not in primary_keys:
                        append(
                            "io_while_executing_input_not_primary",
                            "whileExecutingInputRefs must be a subset of this InputSet's dataInputRefs",
                            site.key,
                        )
            for site, target in _resolved_child_targets(input_set, by_key, "outputSetRefs"):
                if target not in output_set_keys:
                    append(
                        "io_set_reference_owner_mismatch",
                        "outputSetRefs must target an OutputSet in the same ioSpecification",
                        site.key,
                    )
                else:
                    input_to_output.add((input_set.key, target))

        for output_set in output_sets:
            primary = _resolved_child_targets(output_set, by_key, "dataOutputRefs")
            primary_keys = {target for _site, target in primary if target in output_keys}
            covered_outputs.update(primary_keys)
            for site_name in (
                "dataOutputRefs", "optionalOutputRefs", "whileExecutingOutputRefs",
            ):
                for site, target in _resolved_child_targets(output_set, by_key, site_name):
                    if target not in output_keys:
                        append(
                            "io_set_reference_owner_mismatch",
                            f"{site_name} must target a DataOutput in the same ioSpecification",
                            site.key,
                        )
                    if site_name == "optionalOutputRefs" and target not in primary_keys:
                        append(
                            "io_optional_output_not_primary",
                            "optionalOutputRefs must be a subset of this OutputSet's dataOutputRefs",
                            site.key,
                        )
                    if site_name == "whileExecutingOutputRefs" and target not in primary_keys:
                        append(
                            "io_while_executing_output_not_primary",
                            "whileExecutingOutputRefs must be a subset of this OutputSet's dataOutputRefs",
                            site.key,
                        )
            for site, target in _resolved_child_targets(output_set, by_key, "inputSetRefs"):
                if target not in input_set_keys:
                    append(
                        "io_set_reference_owner_mismatch",
                        "inputSetRefs must target an InputSet in the same ioSpecification",
                        site.key,
                    )
                else:
                    output_to_input.add((output_set.key, target))

        for data_input in data_inputs:
            if data_input.key not in covered_inputs:
                append(
                    "io_data_input_not_in_input_set",
                    "Every DataInput must be referenced by dataInputRefs in at least one sibling InputSet",
                    data_input.key,
                )
        for data_output in data_outputs:
            if data_output.key not in covered_outputs:
                append(
                    "io_data_output_not_in_output_set",
                    "Every DataOutput must be referenced by dataOutputRefs in at least one sibling OutputSet",
                    data_output.key,
                )
        for input_key, output_key in sorted(input_to_output):
            if (output_key, input_key) not in output_to_input:
                append(
                    "io_set_cross_reference_not_reciprocal",
                    "InputSet.outputSetRefs requires the reciprocal OutputSet.inputSetRefs",
                    input_key,
                )
        for output_key, input_key in sorted(output_to_input):
            if (input_key, output_key) not in input_to_output:
                append(
                    "io_set_cross_reference_not_reciprocal",
                    "OutputSet.inputSetRefs requires the reciprocal InputSet.outputSetRefs",
                    output_key,
                )

    activity_type = clark(BPMN_MODEL_NS, "tActivity")
    for association in (
        item for item in document.occurrences
        if item.name.namespace == BPMN_MODEL_NS
        and item.name.local_name in {"dataInputAssociation", "dataOutputAssociation"}
        and item.key not in prohibited_child_keys
    ):
        source_refs = _resolved_child_targets(association, by_key, "sourceRef")
        target_refs = _resolved_child_targets(association, by_key, "targetRef")
        if len(source_refs) > 1 and not _direct_children(association, by_key, "transformation"):
            append(
                "data_association_multiple_sources_require_transformation",
                "A DataAssociation with more than one sourceRef requires a transformation",
                association.key,
            )
        if not _direct_children(association, by_key, "transformation"):
            endpoint_keys = [target for _site, target in (*source_refs, *target_refs)]
            subject_identities = {
                _item_subject_identity(by_key[target], by_key)
                for target in endpoint_keys
                if target in by_key
            }
            if any(
                identity is not None
                and str(identity[0]).startswith("invalid_backing_")
                for identity in subject_identities
            ):
                append(
                    "data_association_item_definition_unresolved",
                    "DataAssociation backing ItemDefinition authority is cyclic, ambiguous, or missing",
                    association.key,
                )
            if len(subject_identities) > 1:
                append(
                    "data_association_item_definition_mismatch",
                    "DataAssociation source/target ItemDefinitions must match unless a transformation is present",
                    association.key,
                )
        owner = by_key.get(association.parent_key or "")
        owner_type = owner.effective_type.clark_name if owner and owner.effective_type else None
        if owner is None or not _type_derives_from(owner_type, activity_type):
            continue
        io_items: dict[str, set[str]] = {"input": set(), "output": set()}
        for io_specification in _direct_children(owner, by_key, "ioSpecification"):
            io_items["input"].update(
                item.key for item in _direct_children(io_specification, by_key, "dataInput")
            )
            io_items["output"].update(
                item.key for item in _direct_children(io_specification, by_key, "dataOutput")
            )
        owned_sites = (
            target_refs
            if association.name.local_name == "dataInputAssociation"
            else source_refs
        )
        allowed = io_items[
            "input" if association.name.local_name == "dataInputAssociation" else "output"
        ]
        for site, target in owned_sites:
            if target not in allowed:
                append(
                    "activity_data_association_io_owner_mismatch",
                    "DataInputAssociation target must be an owned DataInput; DataOutputAssociation source must be an owned DataOutput",
                    site.key,
                )

    return diagnostics.finish()


def _codec_diagnostics(
    error: BpmnNormativeDocumentError,
) -> tuple[BpmnGraphOperationDiagnosticV1, ...]:
    diagnostics = _DiagnosticAccumulator()
    diagnostics.add(BpmnGraphOperationDiagnosticV1(
        code=error.code,
        message=str(error),
    ))
    for finding in error.findings:
        code = str(getattr(finding, "code", error.code))
        message = str(getattr(finding, "message", finding))
        element_refs = tuple(
            str(item)
            for item in (getattr(finding, "element_refs", ()) or ())[ :MAX_NORMATIVE_DIAGNOSTIC_REFS]
        )
        diagnostics.add(BpmnGraphOperationDiagnosticV1(
            code=code,
            message=message,
            element_refs=element_refs,
        ))
    return diagnostics.finish()


def _batch_resource_diagnostic(
    document: BpmnNormativeDocumentV1,
    batch: BpmnNormativeOperationBatchV1,
) -> BpmnGraphOperationDiagnosticV1 | None:
    """Bound aggregate work before allocating a mutable candidate graph."""

    encoded_bytes = len(batch.model_dump_json().encode("utf-8"))
    if encoded_bytes > MAX_NORMATIVE_BATCH_ENCODED_BYTES:
        return BpmnGraphOperationDiagnosticV1(
            code="normative_operation_batch_encoded_bytes_exceeded",
            message=(
                f"The canonical operation envelope is {encoded_bytes} bytes; "
                f"the aggregate limit is {MAX_NORMATIVE_BATCH_ENCODED_BYTES}"
            ),
        )
    reference_targets = sum(
        len(operation.target_occurrence_keys)
        if isinstance(operation, BpmnSetLocalReferenceV1)
        else len(operation.targets)
        if isinstance(operation, BpmnSetExternalQNameReferenceV1)
        else 0
        for operation in batch.operations
    )
    if reference_targets > MAX_NORMATIVE_BATCH_REFERENCE_TARGETS:
        return BpmnGraphOperationDiagnosticV1(
            code="normative_operation_batch_reference_limit_exceeded",
            message=(
                f"The batch contains {reference_targets} reference targets; "
                f"the aggregate limit is {MAX_NORMATIVE_BATCH_REFERENCE_TARGETS}"
            ),
        )
    text_segments = sum(
        len(operation.segments)
        for operation in batch.operations
        if isinstance(operation, BpmnSetOrderedContentV1)
    )
    if text_segments > MAX_NORMATIVE_BATCH_TEXT_SEGMENTS:
        return BpmnGraphOperationDiagnosticV1(
            code="normative_operation_batch_text_segment_limit_exceeded",
            message=(
                f"The batch contains {text_segments} ordered text segments; "
                f"the aggregate limit is {MAX_NORMATIVE_BATCH_TEXT_SEGMENTS}"
            ),
        )
    value_bytes = 0
    for operation in batch.operations:
        if isinstance(operation, BpmnSetAttributeV1):
            value_bytes += len(operation.lexical.encode("utf-8"))
        elif isinstance(operation, BpmnSetOrderedContentV1):
            value_bytes += sum(
                len(segment.text.encode("utf-8"))
                for segment in operation.segments
                if segment.text is not None
            )
        if value_bytes > MAX_NORMATIVE_BATCH_VALUE_BYTES:
            return BpmnGraphOperationDiagnosticV1(
                code="normative_operation_batch_value_bytes_exceeded",
                message=(
                    f"The batch scalar content exceeds the aggregate "
                    f"{MAX_NORMATIVE_BATCH_VALUE_BYTES}-byte limit"
                ),
            )

    by_key = {item.key: item for item in document.occurrences}
    descendant_sizes: dict[str, int] = {}

    def descendant_size(root_key: str) -> int:
        cached = descendant_sizes.get(root_key)
        if cached is not None:
            return cached
        root = by_key.get(root_key)
        if root is None:
            return 1
        seen: set[str] = set()
        stack = [root.key]
        while stack:
            key = stack.pop()
            if key in seen:
                continue
            seen.add(key)
            occurrence = by_key.get(key)
            if occurrence is not None:
                stack.extend(occurrence.child_keys)
        descendant_sizes[root_key] = len(seen)
        return len(seen)

    structural_touches = sum(
        descendant_size(operation.diagram_occurrence_key)
        if isinstance(operation, BpmnTranslateDiSubtreeV1)
        else descendant_size(operation.occurrence_key)
        if isinstance(operation, BpmnRemoveOccurrenceV1)
        else 1
        if isinstance(operation, (BpmnInsertOccurrenceV1, BpmnUpsertOccurrenceV1))
        else 0
        for operation in batch.operations
    )
    work_items = (
        len(batch.operations)
        + reference_targets
        + text_segments
        + structural_touches
    )
    if work_items > MAX_NORMATIVE_BATCH_WORK_ITEMS:
        return BpmnGraphOperationDiagnosticV1(
            code="normative_operation_batch_work_limit_exceeded",
            message=(
                f"The batch requires {work_items} bounded work items; "
                f"the aggregate limit is {MAX_NORMATIVE_BATCH_WORK_ITEMS}"
            ),
        )
    return None


def apply_verified_di_operations(
    document: BpmnNormativeDocumentV1,
    batch: BpmnNormativeOperationBatchV1,
    *,
    _verified_graph_sha256: str | None = None,
    _defer_result_digest: bool = False,
) -> BpmnGraphOperationResultV1 | None:
    """Internal fast path for compiled coordinates and waypoint list changes.

    Exact-delta proof, pinned attribute rules, XSD, reference checks and storage
    limits remain mandatory. Other structural changes use the full operation path.
    """
    from .normative_codec import _only_di_geometry_changed
    if not batch.operations or not all(isinstance(op, (BpmnSetAttributeV1, BpmnInsertOccurrenceV1, BpmnRemoveOccurrenceV1)) for op in batch.operations):
        return None
    if _batch_resource_diagnostic(document, batch) is not None:
        return None
    base_sha256 = _verified_graph_sha256 or normative_authoring_graph_sha256(document)
    if base_sha256 != batch.expected_graph_sha256:
        return None
    state = _GraphState(document)
    try:
        for operation in batch.operations:
            _apply_one(state, operation)
        state.rebuild()
        if len(state.ordered) > MAX_NORMATIVE_OCCURRENCES:
            return None
        candidate = document.model_copy(update={"occurrences": state.ordered})
        if not _only_di_geometry_changed(document, candidate):
            return None
        if candidate == document:
            return None
        serialized = serialize_bpmn_normative_document(
            candidate, verified_di_edit_from=document,
            _reuse_verified_reference_checks=_verified_graph_sha256 is not None,
            _check_storage_at_persistence=_verified_graph_sha256 is not None,
        )
    except (_Rejected, ValidationError, ValueError, BpmnNormativeDocumentError):
        return None
    raw = serialized.encode("utf-8")
    accepted = candidate.model_copy(update={"source_sha256": hashlib.sha256(raw).hexdigest(), "source_bytes": len(raw)})
    return BpmnGraphOperationResultV1(document=accepted, base_graph_sha256=base_sha256,
        result_graph_sha256="" if _defer_result_digest else normative_authoring_graph_sha256(accepted), applied=True, serialized_xml=serialized)


def apply_bpmn_normative_operations(
    document: BpmnNormativeDocumentV1,
    batch: BpmnNormativeOperationBatchV1,
) -> BpmnGraphOperationResultV1:
    """Apply a typed batch immutably and return deterministic fail-closed diagnostics.

    Required sibling groups may be assembled across several operations because
    the working graph is not published or serialized until the whole batch has
    been applied.  On any rejection, ``document`` is the exact input object.
    """

    base_sha256 = normative_authoring_graph_sha256(document)
    if batch.expected_graph_sha256 != base_sha256:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(BpmnGraphOperationDiagnosticV1(
                code="normative_graph_precondition_failed",
                message=(
                    "The operation batch expected graph SHA-256 "
                    f"{batch.expected_graph_sha256}, but the authoritative graph is {base_sha256}"
                ),
            ),),
            applied=False,
        )
    if not batch.operations:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(BpmnGraphOperationDiagnosticV1(
                code="normative_operation_batch_empty",
                message="A normative authoring batch must contain at least one operation",
            ),),
            applied=False,
        )
    resource_diagnostic = _batch_resource_diagnostic(document, batch)
    if resource_diagnostic is not None:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(resource_diagnostic,),
            applied=False,
        )
    state = _GraphState(document)
    for index, operation in enumerate(batch.operations):
        try:
            _apply_one(state, operation)
        except (_Rejected, ValidationError, ValueError) as error:
            code = getattr(error, "code", "operation_value_invalid")
            occurrence_key = getattr(error, "occurrence_key", None)
            return BpmnGraphOperationResultV1(
                document=document,
                base_graph_sha256=base_sha256,
                result_graph_sha256=base_sha256,
                diagnostics=(BpmnGraphOperationDiagnosticV1(
                    code=str(code),
                    message=str(error),
                    operation_index=index,
                    occurrence_key=occurrence_key,
                ),),
                applied=False,
            )
    try:
        candidate = state.candidate()
    except (ValidationError, ValueError) as error:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(BpmnGraphOperationDiagnosticV1(
                code="normative_graph_model_invalid",
                message=str(error),
            ),),
            applied=False,
        )
    candidate_sha256 = normative_authoring_graph_sha256(candidate)
    if (
        candidate_sha256 == base_sha256
        or (
            normative_graph_sha256(candidate) == normative_graph_sha256(document)
            and normative_lexical_graph_sha256(candidate)
            == normative_lexical_graph_sha256(document)
        )
    ):
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(BpmnGraphOperationDiagnosticV1(
                code="normative_operation_batch_no_effect",
                message="The operation batch does not change the authoritative occurrence graph",
            ),),
            applied=False,
        )
    content_diagnostics = _content_diagnostics(candidate)
    if content_diagnostics:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=content_diagnostics,
            applied=False,
        )
    semantic_diagnostics = _semantic_authoring_diagnostics(candidate)
    if semantic_diagnostics:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=semantic_diagnostics,
            applied=False,
        )
    try:
        serialized = serialize_bpmn_normative_document(candidate)
    except BpmnNormativeDocumentError as error:
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=_codec_diagnostics(error),
            applied=False,
        )
    raw = serialized.encode()
    try:
        accepted = candidate.model_copy(update={
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "source_bytes": len(raw),
        })
        # The validated candidate is unchanged apart from this computed receipt.
    except (ValidationError, ValueError) as error:  # pragma: no cover - serialization proved it
        return BpmnGraphOperationResultV1(
            document=document,
            base_graph_sha256=base_sha256,
            result_graph_sha256=base_sha256,
            diagnostics=(BpmnGraphOperationDiagnosticV1(
                code="accepted_graph_metadata_invalid",
                message=str(error),
            ),),
            applied=False,
        )
    return BpmnGraphOperationResultV1(
        document=accepted,
        base_graph_sha256=base_sha256,
        result_graph_sha256=normative_authoring_graph_sha256(accepted),
        applied=True,
        serialized_xml=serialized,
    )


__all__ = (
    "BpmnGraphOperationDiagnosticV1",
    "BpmnGraphOperationResultV1",
    "BpmnInsertOccurrenceV1",
    "BpmnNormativeGraphOperationError",
    "BpmnNormativeGraphOperationPayloadV1",
    "BpmnNormativeGraphOperationV1",
    "BpmnNormativeOperationBatchV1",
    "BpmnOrderedTextSegmentV1",
    "BpmnRemoveAttributeV1",
    "BpmnRemoveOccurrenceV1",
    "BpmnSchemaPlacementV1",
    "BpmnSetAttributeV1",
    "BpmnTranslateDiSubtreeV1",
    "BpmnSetExternalQNameReferenceV1",
    "BpmnSetLocalReferenceV1",
    "BpmnSetOrderedContentV1",
    "BpmnUpsertOccurrenceV1",
    "BpmnValueSlotV1",
    "apply_bpmn_normative_operations",
    "MAX_NORMATIVE_BATCH_OPERATIONS",
    "MAX_NORMATIVE_PUBLIC_OPERATIONS",
    "MAX_NORMATIVE_BATCH_ENCODED_BYTES",
    "MAX_NORMATIVE_BATCH_REFERENCE_TARGETS",
    "MAX_NORMATIVE_BATCH_TEXT_SEGMENTS",
    "MAX_NORMATIVE_BATCH_VALUE_BYTES",
    "MAX_NORMATIVE_BATCH_WORK_ITEMS",
    "normative_authoring_graph_sha256",
    "resolve_normative_child_placement",
    "resolve_normative_external_qname_targets",
    "resolve_normative_schema_placement",
)
