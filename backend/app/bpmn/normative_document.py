from __future__ import annotations

"""Versioned, schema-addressed BPMN XML infoset models.

This is the migration-free persistence contract for lossless standard BPMN.
It intentionally models XML occurrences rather than storing raw XML.  Native
``BpmnProcessDocument`` objects remain the canvas/API projection while this
graph records the complete semantic and DI authority needed for conformance.
"""

from collections import Counter
import hashlib
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from .xml_names import validate_xml_ncname
from .saved_schema_cache import validate_saved_schema


# The governed BPMN surface accepts at most 2 MB of source XML.  Structural
# limits must not narrow that accepted XML language, so their ceilings are
# derived from the same byte budget instead of independent product limits.
# The codec enforces the byte boundary both before parsing and after emitting.
MAX_NORMATIVE_SOURCE_BYTES = 2_000_000
MAX_NORMATIVE_OCCURRENCES = 50_000
MAX_NORMATIVE_DEPTH = 200
MAX_NORMATIVE_VALUE_BYTES = MAX_NORMATIVE_SOURCE_BYTES
MAX_NORMATIVE_ATTRIBUTES_PER_OCCURRENCE = 1_024
MAX_NORMATIVE_CHILDREN_PER_OCCURRENCE = MAX_NORMATIVE_OCCURRENCES
MAX_NORMATIVE_PERSISTED_BYTES = 32_000_000

NormativeKey = Annotated[
    str,
    StringConstraints(pattern=r"^occ_[0-9]{8}$"),
]
NormativeNcName = Annotated[
    str,
    StringConstraints(min_length=1),
    AfterValidator(validate_xml_ncname),
]


class _NormativeModel(BaseModel):
    # XML lexical values and mixed content are authoritative.  Never apply the
    # whitespace-stripping policy used by the ergonomic native authoring API.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, allow_inf_nan=False)


class _ImmutableSchemaValues(list):
    """JSON array semantics with immutable, shareable schema strings."""
    def _deny(self, *args, **kwargs):
        raise TypeError("Pinned schema metadata is immutable")

    def __deepcopy__(self, memo):
        return self  # Every entry is an already-validated immutable string.

    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = reverse = sort = __iadd__ = __imul__ = _deny


class BpmnExpandedNameV1(_NormativeModel):
    model_config = ConfigDict(frozen=True)
    namespace: str = Field(default="", max_length=4_096)
    local_name: NormativeNcName

    @property
    def clark_name(self) -> str:
        return f"{{{self.namespace}}}{self.local_name}" if self.namespace else self.local_name

    @model_validator(mode="wrap")
    @classmethod
    def saved_metadata(cls, value, handler, info):
        return validate_saved_schema(cls, value, handler, info, expanded_name=True)


class BpmnNamespaceDeclarationV1(_NormativeModel):
    prefix: str = Field(default="", max_length=512)
    namespace: str = Field(default="", max_length=4_096)

    @model_validator(mode="after")
    def prefix_is_ncname_or_default(self):
        if self.prefix:
            validate_xml_ncname(self.prefix)
        if self.prefix and not self.namespace:
            raise ValueError("Only the default namespace can be undeclared")
        if self.prefix == "xmlns":
            raise ValueError("The xmlns prefix cannot be rebound")
        if self.prefix == "xml" and self.namespace != "http://www.w3.org/XML/1998/namespace":
            raise ValueError("The xml prefix has a fixed namespace")
        return self


BpmnNormativeValueKind = Literal[
    "string",
    "QName",
    "ID",
    "IDREF",
    "IDREFS",
    "boolean",
    "integer",
    "decimal",
    "anyURI",
    "other",
]


class BpmnNormativeExternalTargetV1(_NormativeModel):
    """A validated QName target outside the owning BPMN document.

    Imported BPMN/XSD targets are bound to the exact persisted import content
    hash.  References into the checksum-pinned five-schema bundle use the
    ``pinned_schema`` kind and intentionally have no import location.
    """

    kind: Literal["pinned_schema", "imported_bpmn", "imported_xsd"]
    name: BpmnExpandedNameV1
    import_namespace: str | None = Field(default=None, max_length=4_096)
    import_location: str | None = Field(default=None, max_length=8_192)
    content_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    target_xml_id: NormativeNcName | None = None
    component_kind: str | None = Field(default=None, max_length=128)
    declared_type: BpmnExpandedNameV1 | None = None

    @model_validator(mode="after")
    def external_authority_is_complete(self):
        imported = self.kind.startswith("imported_")
        values = (
            self.import_namespace,
            self.import_location,
            self.content_sha256,
        )
        if imported and any(value is None for value in values):
            raise ValueError("Imported targets require namespace, location, and content hash")
        if not imported and any(value is not None for value in values):
            raise ValueError("Pinned-schema targets cannot carry import authority")
        return self


class BpmnNormativeValueV1(_NormativeModel):
    lexical: str = Field(max_length=MAX_NORMATIVE_VALUE_BYTES)
    kind: BpmnNormativeValueKind = "string"
    normalized: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    resolved_qnames: list[BpmnExpandedNameV1] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_SOURCE_BYTES,
    )
    resolved_idrefs: list[str] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_SOURCE_BYTES,
    )
    resolved_occurrence_keys: list[NormativeKey] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_OCCURRENCES,
    )
    external_targets: list[BpmnNormativeExternalTargetV1] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_OCCURRENCES,
    )
    targets_resolved: bool = True

    @model_validator(mode="after")
    def typed_resolution_matches_kind(self):
        if self.kind == "ID":
            normalized = self.normalized if self.normalized is not None else self.lexical.strip()
            validate_xml_ncname(normalized)
            if self.resolved_qnames or self.resolved_idrefs or self.resolved_occurrence_keys or self.external_targets:
                raise ValueError("ID values define identity and cannot carry reference targets")
        if self.kind == "QName":
            if len(self.resolved_qnames) != 1 or self.resolved_idrefs:
                raise ValueError("QName values require exactly one expanded QName")
        elif self.kind in {"IDREF", "IDREFS"}:
            if self.resolved_qnames:
                raise ValueError("IDREF values cannot carry expanded QName values")
            expected = 1 if self.kind == "IDREF" else None
            if expected is not None and len(self.resolved_idrefs) != expected:
                raise ValueError("IDREF values require exactly one referenced XML ID")
            for reference in self.resolved_idrefs:
                validate_xml_ncname(reference)
            if self.external_targets:
                raise ValueError("IDREF values are same-document references")
        elif self.kind != "ID" and (
            self.resolved_qnames
            or self.resolved_idrefs
            or self.resolved_occurrence_keys
            or self.external_targets
        ):
            raise ValueError("Only QName/IDREF values may carry resolved references")
        if self.targets_resolved and self.kind == "IDREF" and len(self.resolved_occurrence_keys) != 1:
            raise ValueError("IDREF values require exactly one occurrence target")
        if (
            self.targets_resolved
            and self.kind == "IDREFS"
            and len(self.resolved_occurrence_keys) != len(self.resolved_idrefs)
        ):
            raise ValueError("IDREFS occurrence targets must preserve lexical arity")
        if self.kind == "QName":
            if len(self.resolved_occurrence_keys) > 1 or (
                self.resolved_occurrence_keys and self.external_targets
            ):
                raise ValueError("A QName value cannot mix local and external targets")
            if self.external_targets:
                target_name = self.resolved_qnames[0]
                if any(item.name != target_name for item in self.external_targets):
                    raise ValueError("External QName candidates must share the expanded lexical name")
                identities = [
                    (
                        item.kind,
                        item.import_namespace,
                        item.import_location,
                        item.content_sha256,
                        item.component_kind,
                    )
                    for item in self.external_targets
                ]
                if len(identities) != len(set(identities)):
                    raise ValueError("External QName component candidates must be unique")
        return self


class BpmnAttributeBindingV1(_NormativeModel):
    model_config = ConfigDict(frozen=True)
    """Checksum-bound effective attribute or wildcard authority."""

    format: Literal["costruct.bpmn.attribute-binding.v1"] = (
        "costruct.bpmn.attribute-binding.v1"
    )
    schema_bundle_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_inventory_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["declared", "wildcard", "xsi_type", "xsi_builtin", "foreign_opaque"]
    owner_type: BpmnExpandedNameV1 | None = None
    declaring_owner_type: BpmnExpandedNameV1 | None = None
    attribute_name: BpmnExpandedNameV1
    declared_type: BpmnExpandedNameV1 | None = None
    use: str | None = Field(default=None, max_length=32)
    schema_default: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    schema_fixed: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    enum_values: list[str] = Field(default_factory=list, max_length=MAX_NORMATIVE_SOURCE_BYTES)
    enum_is_exhaustive: bool = False
    via_inheritance: bool = False
    wildcard_namespace: str | None = Field(default=None, max_length=4_096)
    process_contents: str | None = Field(default=None, max_length=32)
    source_schema: str | None = Field(default=None, max_length=128)
    source_line: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def binding_authority_is_consistent(self):
        if self.kind == "declared":
            if self.owner_type is None or self.declaring_owner_type is None or self.source_schema is None:
                raise ValueError("Declared attributes require effective schema authority")
            if self.wildcard_namespace is not None or self.process_contents is not None:
                raise ValueError("Declared attributes cannot carry wildcard authority")
        elif self.kind == "wildcard":
            if (
                self.owner_type is None
                or self.declaring_owner_type is None
                or self.wildcard_namespace is None
                or self.process_contents is None
                or self.source_schema is None
            ):
                raise ValueError("Wildcard attributes require complete wildcard authority")
        elif self.kind == "foreign_opaque":
            if self.owner_type is not None or self.declaring_owner_type is not None:
                raise ValueError("Opaque foreign attributes inherit the boundary authority")
        if not isinstance(self.enum_values, _ImmutableSchemaValues):
            object.__setattr__(self, "enum_values", _ImmutableSchemaValues(self.enum_values))
        return self

    @model_validator(mode="wrap")
    @classmethod
    def saved_metadata(cls, value, handler, info):
        return validate_saved_schema(cls, value, handler, info)


class BpmnNormativeAttributeV1(_NormativeModel):
    name: BpmnExpandedNameV1
    preferred_prefix: str = Field(default="", max_length=512)
    value: BpmnNormativeValueV1
    declared_type: BpmnExpandedNameV1 | None = None
    binding: BpmnAttributeBindingV1
    specified: Literal[True] = True
    schema_default: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    schema_fixed: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)


class BpmnCompositorBindingV1(_NormativeModel):
    model_config = ConfigDict(frozen=True)
    format: Literal["costruct.bpmn.content-binding.v1"] = "costruct.bpmn.content-binding.v1"
    schema_bundle_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_inventory_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    owner_type: BpmnExpandedNameV1
    declaring_owner_type: BpmnExpandedNameV1
    particle_element: BpmnExpandedNameV1 | None = None
    compositor_path: list[str] = Field(default_factory=list, max_length=MAX_NORMATIVE_DEPTH)
    min_occurs: str = Field(default="0", max_length=32)
    max_occurs: str = Field(default="1", max_length=32)
    contextual_min_occurs: str = Field(default="0", max_length=32)
    contextual_max_occurs: str = Field(default="1", max_length=32)
    via_inheritance: bool = False
    via_substitution: bool = False
    wildcard: bool = False
    wildcard_namespace: str | None = Field(default=None, max_length=4_096)
    process_contents: str | None = Field(default=None, max_length=32)
    element_abstract: bool = False
    ordered_sequence_positions: list[str] = Field(default_factory=list, max_length=MAX_NORMATIVE_DEPTH)
    exclusive_choice_branches: list[str] = Field(default_factory=list, max_length=MAX_NORMATIVE_DEPTH)
    source_schema: str = Field(min_length=1, max_length=128)
    source_line: int = Field(ge=1)

    @model_validator(mode="after")
    def binding_shape_is_consistent(self):
        if self.wildcard:
            if self.particle_element is not None or self.wildcard_namespace is None:
                raise ValueError("Wildcard bindings require a namespace constraint and no particle element")
        elif self.particle_element is None:
            raise ValueError("Element bindings require a particle element")
        for field in ("compositor_path", "ordered_sequence_positions", "exclusive_choice_branches"):
            value = getattr(self, field)
            if not isinstance(value, _ImmutableSchemaValues):
                object.__setattr__(self, field, _ImmutableSchemaValues(value))
        return self

    @model_validator(mode="wrap")
    @classmethod
    def saved_metadata(cls, value, handler, info):
        return validate_saved_schema(cls, value, handler, info)


BpmnNormativeDomain = Literal["semantic", "bpmndi", "di", "dc", "foreign"]


class BpmnNormativeOccurrenceV1(_NormativeModel):
    key: NormativeKey
    parent_key: NormativeKey | None = None
    child_keys: list[NormativeKey] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_CHILDREN_PER_OCCURRENCE,
    )
    sibling_index: int = Field(ge=0, le=MAX_NORMATIVE_CHILDREN_PER_OCCURRENCE)
    depth: int = Field(ge=0, le=MAX_NORMATIVE_DEPTH)
    name: BpmnExpandedNameV1
    preferred_prefix: str = Field(default="", max_length=512)
    declared_type: BpmnExpandedNameV1 | None = None
    effective_type: BpmnExpandedNameV1 | None = None
    namespace_declarations: list[BpmnNamespaceDeclarationV1] = Field(default_factory=list, max_length=256)
    attributes: list[BpmnNormativeAttributeV1] = Field(
        default_factory=list,
        max_length=MAX_NORMATIVE_ATTRIBUTES_PER_OCCURRENCE,
    )
    text: BpmnNormativeValueV1 | None = None
    tail: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    xml_id: str | None = Field(default=None, max_length=MAX_NORMATIVE_VALUE_BYTES)
    compositor: BpmnCompositorBindingV1 | None = None
    foreign_authority_key: NormativeKey | None = None
    domain: BpmnNormativeDomain
    source_line: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def occurrence_is_internally_consistent(self):
        declarations = [item.prefix for item in self.namespace_declarations]
        if len(declarations) != len(set(declarations)):
            raise ValueError("Namespace prefixes may be declared only once per occurrence")
        attribute_names = [item.name.clark_name for item in self.attributes]
        if len(attribute_names) != len(set(attribute_names)):
            raise ValueError("Attribute expanded names must be unique per occurrence")
        if self.parent_key is None:
            if (
                self.depth != 0
                or self.sibling_index != 0
                or self.compositor is not None
                or self.foreign_authority_key is not None
            ):
                raise ValueError("The document root has depth/index zero and no compositor binding")
        elif self.depth == 0 or (self.compositor is None) == (self.foreign_authority_key is None):
            raise ValueError(
                "Every non-root occurrence requires exactly one XSD compositor or foreign boundary authority"
            )
        id_values = [
            attribute.value.normalized or attribute.value.lexical.strip()
            for attribute in self.attributes
            if attribute.value.kind == "ID"
        ]
        if len(id_values) > 1:
            raise ValueError("An XML element cannot carry more than one typed ID")
        if self.xml_id != (id_values[0] if id_values else None):
            raise ValueError("xml_id must mirror the occurrence's specified typed ID attribute")
        return self


class BpmnNormativeImportReceiptV1(_NormativeModel):
    namespace: str = Field(min_length=1, max_length=4_096)
    location: str = Field(min_length=1, max_length=8_192)
    import_type: str = Field(min_length=1, max_length=4_096)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_bytes: int = Field(ge=1, le=MAX_NORMATIVE_SOURCE_BYTES)
    validated_xml: str = Field(min_length=1, max_length=MAX_NORMATIVE_SOURCE_BYTES)
    target_namespace: str | None = Field(default=None, max_length=4_096)
    root_name: BpmnExpandedNameV1 | None = None

    @model_validator(mode="after")
    def validated_content_matches_receipt(self):
        raw = self.validated_xml.encode()
        if len(raw) != self.content_bytes:
            raise ValueError("Import receipt byte count does not match validated content")
        if hashlib.sha256(raw).hexdigest() != self.content_sha256:
            raise ValueError("Import receipt hash does not match validated content")
        return self


class BpmnNormativeImportDependencyV1(_NormativeModel):
    """One exact edge in the bounded offline import/include graph."""

    owner_location: str | None = Field(default=None, max_length=8_192)
    namespace: str = Field(min_length=1, max_length=4_096)
    location: str = Field(min_length=1, max_length=8_192)
    declaration_location: str = Field(min_length=1, max_length=8_192)
    import_type: str = Field(min_length=1, max_length=4_096)
    depth: int = Field(ge=1, le=16)


class BpmnNormativeDocumentV1(_NormativeModel):
    format: Literal["costruct.bpmn.normative.v1"] = "costruct.bpmn.normative.v1"
    schema_bundle_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_bytes: int = Field(ge=1, le=MAX_NORMATIVE_SOURCE_BYTES)
    source_conformance_valid: bool = True
    definitions_key: NormativeKey
    semantic_root_keys: list[NormativeKey] = Field(default_factory=list, max_length=MAX_NORMATIVE_OCCURRENCES)
    di_root_keys: list[NormativeKey] = Field(default_factory=list, max_length=MAX_NORMATIVE_OCCURRENCES)
    occurrences: list[BpmnNormativeOccurrenceV1] = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_OCCURRENCES,
    )
    import_receipts: list[BpmnNormativeImportReceiptV1] = Field(default_factory=list, max_length=16)
    import_dependencies: list[BpmnNormativeImportDependencyV1] = Field(
        default_factory=list,
        max_length=256,
    )

    @model_validator(mode="after")
    def graph_is_closed_and_ordered(self):
        keys = [item.key for item in self.occurrences]
        if len(keys) != len(set(keys)):
            raise ValueError("Normative occurrence keys must be unique")
        by_key = {item.key: item for item in self.occurrences}
        root = by_key.get(self.definitions_key)
        if root is None or root.parent_key is not None:
            raise ValueError("definitions_key must identify the one graph root")
        if root.name.namespace != "http://www.omg.org/spec/BPMN/20100524/MODEL" or root.name.local_name != "definitions":
            raise ValueError("The normative graph root must be BPMN definitions")
        if keys[0] != self.definitions_key:
            raise ValueError("Occurrences must be stored in deterministic pre-order")

        parent_claims: Counter[str] = Counter()
        for occurrence in self.occurrences:
            if len(occurrence.child_keys) != len(set(occurrence.child_keys)):
                raise ValueError(f"Occurrence {occurrence.key} repeats a child key")
            for index, child_key in enumerate(occurrence.child_keys):
                child = by_key.get(child_key)
                if child is None:
                    raise ValueError(f"Occurrence {occurrence.key} references missing child {child_key}")
                parent_claims[child_key] += 1
                if child.parent_key != occurrence.key or child.sibling_index != index:
                    raise ValueError("Parent/child ownership or sibling order is inconsistent")
                if child.depth != occurrence.depth + 1:
                    raise ValueError("Occurrence depth does not match parent ownership")
        for occurrence in self.occurrences:
            expected = 0 if occurrence.key == self.definitions_key else 1
            if parent_claims[occurrence.key] != expected:
                raise ValueError(f"Occurrence {occurrence.key} must have exactly {expected} parent claims")

        seen: list[str] = []
        stack = [self.definitions_key]
        while stack:
            key = stack.pop()
            seen.append(key)
            stack.extend(reversed(by_key[key].child_keys))
        if seen != keys:
            raise ValueError("Occurrences must be a closed deterministic pre-order traversal")

        xml_ids = [item.xml_id for item in self.occurrences if item.xml_id is not None]
        if len(xml_ids) != len(set(xml_ids)):
            raise ValueError("Specified XML IDs must be globally unique")
        root_children = set(root.child_keys)
        if not set(self.semantic_root_keys).issubset(root_children):
            raise ValueError("Semantic roots must be direct children of definitions")
        if not set(self.di_root_keys).issubset(root_children):
            raise ValueError("DI roots must be direct children of definitions")
        if set(self.semantic_root_keys) & set(self.di_root_keys):
            raise ValueError("Semantic and DI roots cannot overlap")
        expected_semantic_roots = [
            key for key in root.child_keys if by_key[key].domain == "semantic"
        ]
        expected_di_roots = [
            key for key in root.child_keys if by_key[key].domain == "bpmndi"
        ]
        if self.semantic_root_keys != expected_semantic_roots:
            raise ValueError("semantic_root_keys must exactly list direct BPMN semantic roots")
        if self.di_root_keys != expected_di_roots:
            raise ValueError("di_root_keys must exactly list direct BPMNDI roots")
        receipts = [(item.namespace, item.location) for item in self.import_receipts]
        if len(receipts) != len(set(receipts)):
            raise ValueError("Import receipts must be unique by namespace and location")
        receipt_locations = {item.location for item in self.import_receipts}
        dependency_identities = [
            (item.owner_location, item.namespace, item.location, item.declaration_location)
            for item in self.import_dependencies
        ]
        if len(dependency_identities) != len(set(dependency_identities)):
            raise ValueError("Import dependency edges must be unique")
        if {item.location for item in self.import_dependencies} != receipt_locations:
            raise ValueError("Every persisted import document must be reachable by a dependency edge")
        if any(
            item.owner_location is not None and item.owner_location not in receipt_locations
            for item in self.import_dependencies
        ):
            raise ValueError("Import dependency owners must identify persisted catalog documents")

        lexical_bytes = sum(
            len(value.encode("utf-8"))
            for occurrence in self.occurrences
            for value in (
                *[attribute.value.lexical for attribute in occurrence.attributes],
                occurrence.text.lexical if occurrence.text is not None else "",
                occurrence.tail or "",
            )
        )
        if lexical_bytes > MAX_NORMATIVE_SOURCE_BYTES:
            raise ValueError("Normative graph lexical content exceeds the 2 MB resource boundary")
        if sum(item.content_bytes for item in self.import_receipts) > MAX_NORMATIVE_SOURCE_BYTES:
            raise ValueError("Normative import content exceeds the 2 MB catalog boundary")
        receipt_hashes = {
            (item.namespace, item.location): item.content_sha256
            for item in self.import_receipts
        }
        for occurrence in self.occurrences:
            if occurrence.foreign_authority_key is not None:
                authority = by_key.get(occurrence.foreign_authority_key)
                permissive_authority = bool(
                    not self.source_conformance_valid
                    and authority is not None
                    and authority.domain == "foreign"
                    and authority.foreign_authority_key == authority.key
                )
                if (
                    authority is None
                    or authority.domain != "foreign"
                    or (
                        not permissive_authority
                        and (
                            authority.compositor is None
                            or not authority.compositor.wildcard
                            or authority.foreign_authority_key is not None
                        )
                    )
                ):
                    raise ValueError("Foreign descendants require an in-graph foreign authority")
                if permissive_authority and occurrence.key == authority.key:
                    continue
                ancestors: list[str] = []
                parent_key = occurrence.parent_key
                while parent_key is not None:
                    ancestors.append(parent_key)
                    parent_key = by_key[parent_key].parent_key
                if authority.key not in ancestors:
                    raise ValueError("Foreign authority must be a strict ancestor")
                nearest_boundary = next(
                    (
                        key for key in ancestors
                        if by_key[key].compositor is not None
                        and by_key[key].compositor.wildcard
                        and by_key[key].domain == "foreign"
                    ),
                    None,
                )
                if not permissive_authority and nearest_boundary != authority.key:
                    raise ValueError("Foreign descendants must bind to the nearest wildcard boundary")
            for value in (
                *[attribute.value for attribute in occurrence.attributes],
                *([occurrence.text] if occurrence.text is not None else []),
            ):
                if not value.targets_resolved:
                    raise ValueError("Persisted normative reference values must be fully resolved")
                for target in value.external_targets:
                    if target.kind.startswith("imported_") and receipt_hashes.get(
                        (target.import_namespace or "", target.import_location or "")
                    ) != target.content_sha256:
                        raise ValueError("External QName target is not bound to persisted import content")
                for target_key in value.resolved_occurrence_keys:
                    if target_key not in by_key:
                        raise ValueError("Normative reference targets a missing occurrence key")
                if value.kind in {"IDREF", "IDREFS"}:
                    targets = [by_key[key] for key in value.resolved_occurrence_keys]
                    if [item.xml_id for item in targets] != value.resolved_idrefs:
                        raise ValueError("IDREF lexical tokens and occurrence targets disagree")
                if value.kind == "QName":
                    qname = value.resolved_qnames[0]
                    if value.resolved_occurrence_keys:
                        target = by_key[value.resolved_occurrence_keys[0]]
                        if target.xml_id != qname.local_name:
                            raise ValueError("Local QName lexical target and occurrence identity disagree")
                    elif value.external_targets and any(
                        item.name != qname for item in value.external_targets
                    ):
                        raise ValueError("External QName target and expanded lexical QName disagree")
        return self
