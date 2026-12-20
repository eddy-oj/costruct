from __future__ import annotations

"""Safe XML <-> :class:`BpmnNormativeDocumentV1` graph codec."""

from collections.abc import Mapping, Sequence
from functools import lru_cache
import hashlib
import json
import math
import orjson
from typing import Any
from urllib.parse import urljoin

from lxml import etree
from pydantic import ValidationError

from .compact_metadata import shared_schema_projection
from .saved_schema_cache import saved_schema_validation_context
from .schema_payload import share_graph_schema_payload
from .normative_document import (
    BpmnAttributeBindingV1,
    BpmnCompositorBindingV1,
    BpmnExpandedNameV1,
    BpmnNamespaceDeclarationV1,
    BpmnNormativeAttributeV1,
    BpmnNormativeDocumentV1,
    BpmnNormativeExternalTargetV1,
    BpmnNormativeImportDependencyV1,
    BpmnNormativeImportReceiptV1,
    BpmnNormativeOccurrenceV1,
    BpmnNormativeValueV1,
    MAX_NORMATIVE_DEPTH,
    MAX_NORMATIVE_OCCURRENCES,
    MAX_NORMATIVE_PERSISTED_BYTES,
    MAX_NORMATIVE_SOURCE_BYTES,
)
from .normative_content_model import (
    NormativeContentBinding,
    _binding_resolution_scope,
    resolve_content_binding,
    validate_sibling_content,
    wildcard_namespace_allows,
)
from .reference_integrity import validate_bpmn_reference_integrity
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
from .xsd_validation import (
    PINNED_OMG_BPMN_202_XSD_VALIDATOR,
    verify_pinned_schema_bundle,
)
from .xml_names import is_ncname


XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XML_NS = "http://www.w3.org/XML/1998/namespace"
MAX_NORMATIVE_XML_BYTES = MAX_NORMATIVE_SOURCE_BYTES
MAX_NORMATIVE_IMPORT_DOCUMENTS = 16
_XSD_BUILTIN_TYPES = {
    "anyType", "anySimpleType", "string", "boolean", "decimal", "float", "double",
    "duration", "dateTime", "time", "date", "gYearMonth", "gYear", "gMonthDay",
    "gDay", "gMonth", "hexBinary", "base64Binary", "anyURI", "QName", "NOTATION",
    "normalizedString", "token", "language", "NMTOKEN", "NMTOKENS", "Name", "NCName",
    "ID", "IDREF", "IDREFS", "ENTITY", "ENTITIES", "integer", "nonPositiveInteger",
    "negativeInteger", "long", "int", "short", "byte", "nonNegativeInteger",
    "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte", "positiveInteger",
}


class BpmnNormativeDocumentError(ValueError):
    def __init__(self, code: str, message: str, *, findings: Sequence[object] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.findings = tuple(findings)


def _expanded(value: str | None) -> BpmnExpandedNameV1 | None:
    if not value:
        return None
    namespace, local_name = split_clark(value)
    return BpmnExpandedNameV1.model_validate(
        {"namespace": namespace, "local_name": local_name},
        context=saved_schema_validation_context(),
    )


def _domain(namespace: str) -> str:
    return {
        BPMN_MODEL_NS: "semantic",
        BPMN_DI_NS: "bpmndi",
        OMG_DI_NS: "di",
        OMG_DC_NS: "dc",
    }.get(namespace, "foreign")


def _qname_value(element: etree._Element, lexical: str) -> BpmnExpandedNameV1:
    value = lexical.strip()
    if not value:
        raise BpmnNormativeDocumentError("normative_qname_empty", "QName values cannot be empty")
    if ":" in value:
        prefix, local_name = value.split(":", 1)
        namespace = element.nsmap.get(prefix)
        if namespace is None:
            raise BpmnNormativeDocumentError(
                "normative_qname_prefix_unbound",
                f"QName prefix {prefix!r} is not bound in scope",
            )
    else:
        local_name = value
        namespace = element.nsmap.get(None) or ""
    if not is_ncname(local_name):
        raise BpmnNormativeDocumentError(
            "normative_qname_local_invalid",
            f"QName local part {local_name!r} is not an XML NCName",
        )
    return BpmnExpandedNameV1(namespace=namespace, local_name=local_name)


def _simple_type_kind(type_qname: str | None, *, _seen: frozenset[str] = frozenset()) -> str:
    if not type_qname or type_qname in _seen:
        return "string"
    namespace, local_name = split_clark(type_qname)
    if namespace == XSD_NS:
        if local_name == "QName":
            return "QName"
        if local_name == "ID":
            return "ID"
        if local_name == "IDREF":
            return "IDREF"
        if local_name == "IDREFS":
            return "IDREFS"
        if local_name == "boolean":
            return "boolean"
        if local_name in {
            "integer", "int", "long", "short", "byte", "nonNegativeInteger",
            "positiveInteger", "nonPositiveInteger", "negativeInteger",
            "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte",
        }:
            return "integer"
        if local_name in {"decimal", "double", "float"}:
            return "decimal"
        if local_name == "anyURI":
            return "anyURI"
        return "string"
    registry = normative_xsd_registry()
    simple = registry.simple_types.get(type_qname)
    if simple is not None:
        kinds = {
            _simple_type_kind(base, _seen=_seen | {type_qname})
            for base in simple.base_type_qnames
        }
        for candidate in ("QName", "ID", "IDREFS", "IDREF", "boolean", "integer", "decimal", "anyURI"):
            if candidate in kinds:
                return candidate
        return "string"
    return "other"


def _typed_value(
    element: etree._Element,
    lexical: str,
    type_qname: str | None,
) -> BpmnNormativeValueV1:
    kind = _simple_type_kind(type_qname)
    resolved_qnames: list[BpmnExpandedNameV1] = []
    resolved_idrefs: list[str] = []
    normalized: str | None = None
    if kind == "QName":
        resolved_qnames.append(_qname_value(element, lexical))
    elif kind == "IDREF":
        normalized = lexical.strip()
        resolved_idrefs.append(normalized)
    elif kind == "IDREFS":
        resolved_idrefs.extend(lexical.split())
        normalized = " ".join(resolved_idrefs)
    elif kind == "ID":
        normalized = lexical.strip()
    elif kind == "boolean":
        normalized = "true" if lexical.strip() in {"true", "1"} else "false"
    elif kind in {"integer", "decimal", "anyURI"}:
        normalized = lexical.strip()
    return BpmnNormativeValueV1(
        lexical=lexical,
        kind=kind,
        normalized=normalized,
        resolved_qnames=resolved_qnames,
        resolved_idrefs=resolved_idrefs,
        targets_resolved=kind not in {"QName", "IDREF", "IDREFS"},
    )


def _build_binding_model(binding: NormativeContentBinding) -> BpmnCompositorBindingV1:
    """Persist every checksum-bound matcher fact needed to reject drift."""

    owner_type = _expanded(binding.owner_type_qname)
    declaring_owner_type = _expanded(binding.declaring_owner_type_qname)
    if owner_type is None or declaring_owner_type is None:  # pragma: no cover - registry invariant
        raise BpmnNormativeDocumentError(
            "normative_content_binding_invalid",
            "Pinned content bindings require expanded effective and declaring owner types",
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


@lru_cache(maxsize=512)
def _pinned_binding_model(binding: NormativeContentBinding) -> BpmnCompositorBindingV1:
    # These complete frozen inputs come from the pinned content matcher, not
    # an occurrence's values or namespace context. Invalid results are not cached.
    return _build_binding_model(binding)


def _binding_model(binding: NormativeContentBinding) -> BpmnCompositorBindingV1:
    # Wildcards can carry document-specific vendor names. Keep them out of
    # the bounded cache of fixed schema placements.
    return _build_binding_model(binding) if binding.wildcard else _pinned_binding_model(binding)


@lru_cache(maxsize=512)
def _declared_attribute_binding(placement, bundle_sha256, inventory_sha256) -> BpmnAttributeBindingV1:
    # A placement and its rule are frozen registry dataclasses. Include all
    # of them, plus both checksums, rather than caching by a mutable identity.
    rule = placement.rule
    return BpmnAttributeBindingV1(
        schema_bundle_sha256=bundle_sha256,
        registry_inventory_sha256=inventory_sha256,
        kind="declared",
        owner_type=_expanded(placement.owner_type_qname),
        declaring_owner_type=_expanded(placement.declaring_owner_type_qname),
        attribute_name=_expanded(placement.attribute_qname),
        declared_type=_expanded(rule.type_qname),
        use=rule.use,
        schema_default=rule.default,
        schema_fixed=rule.fixed,
        enum_values=list(rule.enum_values),
        enum_is_exhaustive=rule.enum_is_exhaustive,
        via_inheritance=placement.via_inheritance,
        source_schema=rule.source_schema,
        source_line=rule.source_line,
    )


def _attribute(
    element: etree._Element,
    raw_name: str,
    lexical: str,
    *,
    effective_type_qname: str | None,
    foreign_opaque: bool = False,
) -> BpmnNormativeAttributeV1:
    registry = normative_xsd_registry()
    namespace, local_name = split_clark(raw_name)
    binding: BpmnAttributeBindingV1
    if namespace == XSI_NS:
        xsi_types = {
            "type": clark(XSD_NS, "QName"),
            "nil": clark(XSD_NS, "boolean"),
            "schemaLocation": clark(XSD_NS, "string"),
            "noNamespaceSchemaLocation": clark(XSD_NS, "anyURI"),
        }
        type_qname = xsi_types.get(local_name)
        if type_qname is None:
            raise BpmnNormativeDocumentError(
                "normative_xsi_attribute_unsupported",
                f"Unsupported XML Schema-instance attribute {local_name!r}",
            )
        default = fixed = None
        binding = BpmnAttributeBindingV1(
            schema_bundle_sha256=registry.bundle_sha256,
            registry_inventory_sha256=registry.inventory_sha256,
            kind="xsi_type" if local_name == "type" else "xsi_builtin",
            attribute_name=BpmnExpandedNameV1(namespace=namespace, local_name=local_name),
            declared_type=_expanded(type_qname),
        )
    elif foreign_opaque:
        # XML IDs on permissively admitted vendor elements still need stable
        # occurrence identity so BPMN DI QName references can bind to them.
        type_qname = clark(XSD_NS, "ID") if not namespace and local_name == "id" else None
        default = fixed = None
        binding = BpmnAttributeBindingV1(
            schema_bundle_sha256=registry.bundle_sha256,
            registry_inventory_sha256=registry.inventory_sha256,
            kind="foreign_opaque",
            attribute_name=BpmnExpandedNameV1(namespace=namespace, local_name=local_name),
        )
    else:
        placement = next(
            (
                item
                for item in registry.effective_attribute_placements(effective_type_qname)
                if item.attribute_qname == raw_name
            ),
            None,
        )
        if placement is not None:
            rule = placement.rule
            type_qname = rule.type_qname
            default = rule.default
            fixed = rule.fixed
            binding = _declared_attribute_binding(
                placement, registry.bundle_sha256, registry.inventory_sha256,
            )
        else:
            owner_type = effective_type_qname
            applicable = []
            for wildcard in registry.type_any_attributes(owner_type):
                target_namespace = registry.schemas[wildcard.source_schema].target_namespace
                if wildcard_namespace_allows(
                    wildcard.namespace_constraint,
                    candidate_namespace=namespace,
                    target_namespace=target_namespace,
                ):
                    applicable.append(wildcard)
            if len(applicable) != 1:
                raise BpmnNormativeDocumentError(
                    "normative_attribute_context_unmatched",
                    f"Attribute {raw_name!r} has no unique pinned-XSD authority on {effective_type_qname!r}",
                )
            wildcard = applicable[0]
            type_qname = None
            default = fixed = None
            binding = BpmnAttributeBindingV1(
                schema_bundle_sha256=registry.bundle_sha256,
                registry_inventory_sha256=registry.inventory_sha256,
                kind="wildcard",
                owner_type=_expanded(owner_type),
                declaring_owner_type=_expanded(wildcard.owner_type_qname),
                attribute_name=BpmnExpandedNameV1(namespace=namespace, local_name=local_name),
                wildcard_namespace=wildcard.namespace_constraint,
                process_contents=wildcard.process_contents,
                via_inheritance=wildcard.owner_type_qname != owner_type,
                source_schema=wildcard.source_schema,
                source_line=wildcard.source_line,
            )
    attribute_qname = element.xpath(
        "name(@*[namespace-uri()=$namespace and local-name()=$local_name])",
        namespace=namespace,
        local_name=local_name,
    ) if namespace else local_name
    preferred_prefix = (
        attribute_qname.split(":", 1)[0]
        if isinstance(attribute_qname, str) and ":" in attribute_qname
        else ""
    )
    return BpmnNormativeAttributeV1(
        name=_expanded(raw_name),
        preferred_prefix=preferred_prefix,
        value=_typed_value(element, lexical, type_qname),
        declared_type=_expanded(type_qname),
        binding=binding,
        schema_default=default,
        schema_fixed=fixed,
    )


def _safe_lxml_root(raw: bytes) -> etree._Element:
    if len(raw) > MAX_NORMATIVE_XML_BYTES:
        raise BpmnNormativeDocumentError(
            "normative_xml_too_large",
            "BPMN XML exceeds the 2 MB governed document boundary",
        )
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise BpmnNormativeDocumentError(
            "normative_xml_unsafe_declaration",
            "DOCTYPE and entity declarations are not accepted",
        )
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        # The source byte ceiling is the sole structural resource boundary.
        # libxml's default depth ceiling would reject XML that still fits that
        # public contract, so iterative graph construction is used below.
        huge_tree=True,
        recover=False,
        remove_comments=False,
        remove_pis=False,
    )
    try:
        root = etree.fromstring(raw, parser=parser)
    except etree.XMLSyntaxError as error:
        raise BpmnNormativeDocumentError(
            "normative_xml_parse_error",
            f"BPMN XML is not well formed: {error}",
        ) from error
    docinfo = root.getroottree().docinfo
    if docinfo.doctype or docinfo.internalDTD is not None:
        raise BpmnNormativeDocumentError(
            "normative_xml_unsafe_declaration",
            "DOCTYPE and entity declarations are not accepted",
        )
    for item in root.iter():
        if not isinstance(item.tag, str):
            raise BpmnNormativeDocumentError(
                "normative_xml_non_element_token_unsupported",
                "Comments and processing instructions are outside the normative BPMN graph",
            )
    occurrences = list(root.iter())
    if len(occurrences) > MAX_NORMATIVE_OCCURRENCES:
        raise BpmnNormativeDocumentError(
            "normative_occurrence_limit_exceeded",
            f"BPMN XML exceeds {MAX_NORMATIVE_OCCURRENCES} element occurrences",
        )
    max_depth = 0
    depth_by_identity: dict[int, int] = {}
    for item in occurrences:
        parent = item.getparent()
        depth = depth_by_identity.get(id(parent), -1) + 1 if parent is not None else 0
        depth_by_identity[id(item)] = depth
        max_depth = max(max_depth, depth)
    if max_depth > MAX_NORMATIVE_DEPTH:
        raise BpmnNormativeDocumentError(
            "normative_xml_depth_limit_exceeded",
            f"BPMN XML depth exceeds the explicit safety limit of {MAX_NORMATIVE_DEPTH}",
        )
    return root


def safe_bpmn_xml_root(xml: str | bytes) -> etree._Element:
    """Apply the governed byte/security boundary before any XML consumer.

    Callers that need a legacy XML view may derive it from this already-safe
    tree.  They must not parse the attacker-controlled source a second time.
    """

    raw = xml.encode() if isinstance(xml, str) else bytes(xml)
    return _safe_lxml_root(raw)


def _type_is_effectively_mixed(type_qname: str | None) -> bool:
    registry = normative_xsd_registry()
    seen: set[str] = set()
    current = type_qname
    while current and current not in seen:
        seen.add(current)
        definition = registry.types.get(current)
        if definition is None:
            return False
        if definition.mixed:
            return True
        current = definition.base_type_qname
    return False


def _import_receipts(
    root: etree._Element,
    import_catalog: Sequence[Mapping[str, object]] | None,
) -> tuple[list[BpmnNormativeImportReceiptV1], list[BpmnNormativeImportDependencyV1]]:
    if not import_catalog:
        return [], []
    if len(import_catalog) > MAX_NORMATIVE_IMPORT_DOCUMENTS:
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_count_exceeded",
            f"Import catalog exceeds {MAX_NORMATIVE_IMPORT_DOCUMENTS} documents",
        )
    if sum(
        len(item.get("xml", "").encode())
        for item in import_catalog
        if isinstance(item.get("xml"), str)
    ) > MAX_NORMATIVE_SOURCE_BYTES:
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_too_large",
            "Raw import catalog content exceeds the 2 MB boundary",
        )
    catalog_documents: dict[tuple[str, str], tuple[etree._Element, bytes]] = {}
    for raw_item in import_catalog:
        namespace = raw_item.get("namespace")
        location = raw_item.get("location")
        xml = raw_item.get("xml")
        if not isinstance(namespace, str) or not isinstance(location, str) or not isinstance(xml, str):
            raise BpmnNormativeDocumentError(
                "normative_import_catalog_invalid",
                "Each import catalog entry requires string namespace, location, and xml fields",
            )
        content = xml.encode()
        imported_root = _safe_lxml_root(content)
        catalog_documents[(namespace, location)] = (imported_root, content)

    def document_kind(document_root: etree._Element) -> str:
        namespace, local_name = split_clark(str(document_root.tag))
        if (namespace, local_name) == (BPMN_MODEL_NS, "definitions"):
            return BPMN_MODEL_NS
        if (namespace, local_name) == (XSD_NS, "schema"):
            return XSD_NS
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_kind_unsupported",
            f"Offline import root {document_root.tag!r} has no persisted normative document kind",
        )

    def declarations(
        owner_root: etree._Element,
        *,
        owner_location: str | None,
    ) -> list[tuple[str, str, str]]:
        owner_namespace, owner_local = split_clark(str(owner_root.tag))
        values: list[tuple[str, str, str]] = []
        if (owner_namespace, owner_local) == (BPMN_MODEL_NS, "definitions"):
            for element in owner_root.findall(clark(BPMN_MODEL_NS, "import")):
                namespace = element.attrib.get("namespace")
                location = element.attrib.get("location")
                import_type = element.attrib.get("importType")
                if namespace and location and import_type:
                    values.append((namespace, location, import_type))
        elif (owner_namespace, owner_local) == (XSD_NS, "schema"):
            owner_target = owner_root.attrib.get("targetNamespace") or ""
            for local_name in ("import", "include", "redefine"):
                for element in owner_root.findall(clark(XSD_NS, local_name)):
                    location = element.attrib.get("schemaLocation")
                    namespace = element.attrib.get("namespace") or owner_target
                    if namespace and location:
                        values.append((namespace, location, XSD_NS))
        return values

    def resolve_catalog_key(
        namespace: str,
        declaration_location: str,
        owner_location: str | None,
    ) -> tuple[str, str]:
        candidates = [declaration_location]
        if owner_location is not None:
            candidates.insert(0, urljoin(owner_location, declaration_location))
        for candidate in candidates:
            key = (namespace, candidate)
            if key in catalog_documents:
                return key
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_unbound",
            f"Import dependency {declaration_location!r} in namespace {namespace!r} has no supplied document",
        )

    dependencies: list[BpmnNormativeImportDependencyV1] = []
    queue: list[tuple[tuple[str, str], int]] = []
    visited_depth: dict[tuple[str, str], int] = {}
    for namespace, declaration_location, import_type in declarations(root, owner_location=None):
        key = resolve_catalog_key(namespace, declaration_location, None)
        dependencies.append(BpmnNormativeImportDependencyV1(
            owner_location=None,
            namespace=key[0],
            location=key[1],
            declaration_location=declaration_location,
            import_type=import_type,
            depth=1,
        ))
        queue.append((key, 1))
    while queue:
        key, depth = queue.pop(0)
        previous_depth = visited_depth.get(key)
        if previous_depth is not None and previous_depth <= depth:
            continue
        visited_depth[key] = depth
        imported_root, _content = catalog_documents[key]
        for namespace, declaration_location, import_type in declarations(
            imported_root,
            owner_location=key[1],
        ):
            child_key = resolve_catalog_key(namespace, declaration_location, key[1])
            dependency = BpmnNormativeImportDependencyV1(
                owner_location=key[1],
                namespace=child_key[0],
                location=child_key[1],
                declaration_location=declaration_location,
                import_type=import_type,
                depth=min(depth + 1, 16),
            )
            if dependency not in dependencies:
                dependencies.append(dependency)
            if child_key not in visited_depth:
                queue.append((child_key, depth + 1))
    unreachable = sorted(set(catalog_documents) - set(visited_depth))
    if unreachable:
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_unbound",
            f"Offline import catalog contains unreachable documents: {unreachable!r}",
        )

    values: list[BpmnNormativeImportReceiptV1] = []
    for (namespace, location), (imported_root, content) in catalog_documents.items():
        normalized = etree.tostring(
            imported_root,
            encoding="UTF-8",
            xml_declaration=False,
            pretty_print=False,
        )
        values.append(BpmnNormativeImportReceiptV1(
            namespace=namespace,
            location=location,
            import_type=document_kind(imported_root),
            content_sha256=hashlib.sha256(normalized).hexdigest(),
            source_content_sha256=hashlib.sha256(content).hexdigest(),
            content_bytes=len(normalized),
            validated_xml=normalized.decode(),
            target_namespace=imported_root.attrib.get("targetNamespace"),
            root_name=_expanded(imported_root.tag),
        ))
    return (
        sorted(values, key=lambda item: (item.namespace, item.location)),
        sorted(
            dependencies,
            key=lambda item: (
                item.depth,
                item.owner_location or "",
                item.namespace,
                item.location,
                item.declaration_location,
            ),
        ),
    )


def _catalog_from_receipts(
    receipts: Sequence[BpmnNormativeImportReceiptV1],
) -> list[dict[str, str]]:
    return [
        {
            "namespace": item.namespace,
            "location": item.location,
            "xml": item.validated_xml,
        }
        for item in receipts
    ]


def normative_import_catalog(
    document: BpmnNormativeDocumentV1,
) -> list[dict[str, str]]:
    """Reconstruct the exact bounded offline catalog persisted by the graph."""

    return _catalog_from_receipts(document.import_receipts)


def _catalog_fingerprints(
    catalog: Sequence[Mapping[str, object]] | None,
) -> dict[tuple[str, str], str]:
    if catalog is not None and len(catalog) > MAX_NORMATIVE_IMPORT_DOCUMENTS:
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_count_exceeded",
            f"Import catalog exceeds {MAX_NORMATIVE_IMPORT_DOCUMENTS} documents",
        )
    raw_total = sum(
        len(item.get("xml", "").encode())
        for item in catalog or ()
        if isinstance(item.get("xml"), str)
    )
    if raw_total > MAX_NORMATIVE_SOURCE_BYTES:
        raise BpmnNormativeDocumentError(
            "normative_import_catalog_too_large",
            "Raw import catalog content exceeds the 2 MB boundary",
        )
    values: dict[tuple[str, str], str] = {}
    total_bytes = 0
    for item in catalog or ():
        namespace = item.get("namespace")
        location = item.get("location")
        xml = item.get("xml")
        if not isinstance(namespace, str) or not isinstance(location, str) or not isinstance(xml, str):
            raise BpmnNormativeDocumentError(
                "normative_import_catalog_invalid",
                "Each import catalog entry requires string namespace, location, and xml fields",
            )
        root = _safe_lxml_root(xml.encode())
        normalized = etree.tostring(root, encoding="UTF-8", xml_declaration=False, pretty_print=False)
        total_bytes += len(normalized)
        if total_bytes > MAX_NORMATIVE_SOURCE_BYTES:
            raise BpmnNormativeDocumentError(
                "normative_import_catalog_too_large",
                "Normalized import catalog content exceeds the 2 MB boundary",
            )
        identity = (namespace, location)
        if identity in values:
            raise BpmnNormativeDocumentError(
                "normative_import_catalog_duplicate",
                f"Import catalog repeats {namespace!r} at {location!r}",
            )
        values[identity] = hashlib.sha256(normalized).hexdigest()
    return values


def _external_target_index(
    receipts: Sequence[BpmnNormativeImportReceiptV1],
) -> dict[tuple[str, str], tuple[BpmnNormativeExternalTargetV1, ...]]:
    """Index only content already accepted by the bounded import validator."""

    registry = normative_xsd_registry()
    values: dict[tuple[str, str], list[BpmnNormativeExternalTargetV1]] = {}
    for receipt in receipts:
        root = _safe_lxml_root(receipt.validated_xml.encode())
        root_namespace, root_local = split_clark(str(root.tag))
        target_namespace = root.attrib.get("targetNamespace") or receipt.namespace
        if root_namespace == BPMN_MODEL_NS and root_local == "definitions":
            for element in root.iter():
                xml_id = element.attrib.get("id")
                if not xml_id:
                    continue
                normalized_id = xml_id.strip()
                target = BpmnNormativeExternalTargetV1(
                    kind="imported_bpmn",
                    name=BpmnExpandedNameV1(
                        namespace=target_namespace,
                        local_name=normalized_id,
                    ),
                    import_namespace=receipt.namespace,
                    import_location=receipt.location,
                    content_sha256=receipt.content_sha256,
                    target_xml_id=normalized_id,
                    component_kind=split_clark(str(element.tag))[1],
                    declared_type=_expanded(registry.element_type(str(element.tag))),
                )
                values.setdefault((target_namespace, normalized_id), []).append(target)
        elif root_namespace == XSD_NS and root_local == "schema":
            for element in root:
                name = element.attrib.get("name")
                if not name:
                    continue
                _namespace, declaration_kind = split_clark(str(element.tag))
                target = BpmnNormativeExternalTargetV1(
                    kind="imported_xsd",
                    name=BpmnExpandedNameV1(namespace=target_namespace, local_name=name),
                    import_namespace=receipt.namespace,
                    import_location=receipt.location,
                    content_sha256=receipt.content_sha256,
                    component_kind=declaration_kind,
                    declared_type=BpmnExpandedNameV1(
                        namespace=XSD_NS,
                        local_name=declaration_kind,
                    ),
                )
                values.setdefault((target_namespace, name), []).append(target)
    return {key: tuple(items) for key, items in values.items()}


def _pinned_external_target(
    name: BpmnExpandedNameV1,
) -> BpmnNormativeExternalTargetV1:
    registry = normative_xsd_registry()
    qname = name.clark_name
    declared_type: BpmnExpandedNameV1 | None = None
    component_kind: str
    if qname in registry.types:
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="complexType")
        component_kind = "complexType"
    elif qname in registry.simple_types:
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="simpleType")
        component_kind = "simpleType"
    elif qname in registry.elements:
        declared_type = _expanded(registry.element_type(qname))
        component_kind = "element"
    elif name.namespace == XSD_NS and name.local_name in _XSD_BUILTIN_TYPES:
        declared_type = BpmnExpandedNameV1(namespace=XSD_NS, local_name="simpleType")
        component_kind = "builtinType"
    else:
        raise BpmnNormativeDocumentError(
            "normative_pinned_qname_target_missing",
            f"QName {qname!r} does not identify a declaration in the pinned schema bundle",
        )
    return BpmnNormativeExternalTargetV1(
        kind="pinned_schema",
        name=name,
        component_kind=component_kind,
        declared_type=declared_type,
    )


def _validate_external_target_authority(document: BpmnNormativeDocumentV1) -> None:
    imported = _external_target_index(document.import_receipts)
    for occurrence in document.occurrences:
        values = [attribute.value for attribute in occurrence.attributes]
        if occurrence.text is not None:
            values.append(occurrence.text)
        for value in values:
            for target in value.external_targets:
                if target.kind == "pinned_schema":
                    expected = _pinned_external_target(target.name)
                    if target != expected:
                        raise BpmnNormativeDocumentError(
                            "normative_external_target_authority_mismatch",
                            "Pinned-schema QName target metadata was modified",
                        )
                    continue
                candidates = imported.get(
                    (target.name.namespace, target.name.local_name),
                    (),
                )
                if target not in candidates:
                    raise BpmnNormativeDocumentError(
                        "normative_external_target_authority_mismatch",
                        "Imported QName target metadata does not match its exact persisted receipt",
                    )


def _resolve_graph_references(
    occurrences: Sequence[BpmnNormativeOccurrenceV1],
    *,
    definitions_target_namespace: str,
    import_receipts: Sequence[BpmnNormativeImportReceiptV1],
) -> list[BpmnNormativeOccurrenceV1]:
    """Bind QName/IDREF lexical values to stable graph/import targets."""

    local_by_id = {
        item.xml_id: item
        for item in occurrences
        if item.xml_id is not None
    }
    external = _external_target_index(import_receipts)
    pinned_namespaces = {BPMN_MODEL_NS, BPMN_DI_NS, OMG_DI_NS, OMG_DC_NS, XSD_NS}

    def bind(value: BpmnNormativeValueV1) -> BpmnNormativeValueV1:
        occurrence_keys: list[str] = []
        external_targets: list[BpmnNormativeExternalTargetV1] = []
        if value.kind in {"IDREF", "IDREFS"}:
            for xml_id in value.resolved_idrefs:
                target = local_by_id.get(xml_id)
                if target is None:
                    raise BpmnNormativeDocumentError(
                        "normative_idref_target_missing",
                        f"IDREF {xml_id!r} has no same-document occurrence target",
                    )
                occurrence_keys.append(target.key)
        elif value.kind == "QName":
            target_name = value.resolved_qnames[0]
            local = local_by_id.get(target_name.local_name)
            if local is not None and (
                ":" not in value.lexical.strip()
                or target_name.namespace in {"", definitions_target_namespace}
            ):
                occurrence_keys.append(local.key)
            elif (target_name.namespace, target_name.local_name) in external:
                candidates = external[(target_name.namespace, target_name.local_name)]
                # XML Schema symbol spaces may legally contain, for example,
                # both a global element and complexType with the same QName.
                # BPMN declaration-valued sites such as ItemDefinition's
                # structureRef do not always narrow that symbol space.  Keep
                # every validated, component-kind-qualified candidate rather
                # than rejecting a valid import or selecting one by accident.
                external_targets.extend(candidates)
            elif target_name.namespace in pinned_namespaces:
                external_targets.append(_pinned_external_target(target_name))
            else:
                raise BpmnNormativeDocumentError(
                    "normative_qname_target_unclassified",
                    "QName target is neither a local occurrence, a validated import, nor the pinned schema bundle: "
                    f"{target_name.clark_name}",
                )
        return value.model_copy(update={
            "resolved_occurrence_keys": occurrence_keys,
            "external_targets": external_targets,
            "targets_resolved": True,
        })

    return [
        occurrence.model_copy(update={
            "attributes": [
                attribute.model_copy(update={"value": bind(attribute.value)})
                for attribute in occurrence.attributes
            ],
            "text": bind(occurrence.text) if occurrence.text is not None else None,
        })
        for occurrence in occurrences
    ]


def _parse_bpmn_normative_document(
    xml: str | bytes,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    validate_references: bool = True,
    allow_schema_errors: bool = False,
) -> BpmnNormativeDocumentV1:
    """Parse XSD-valid BPMN into a complete ordered, typed occurrence graph."""

    raw = xml.encode() if isinstance(xml, str) else bytes(xml)
    # Size/DTD/entity/catalog checks must happen before either compiled-XSD or
    # reference validation gets access to attacker-controlled input.
    root = _safe_lxml_root(raw)
    _catalog_fingerprints(import_catalog)
    xsd_findings = PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(raw)
    if xsd_findings and not allow_schema_errors:
        raise BpmnNormativeDocumentError(
            "normative_xsd_validation_failed",
            "BPMN XML failed the pinned official OMG BPMN 2.0.2 XSD bundle",
            findings=xsd_findings,
        )
    # Reference findings remain part of the preview report. In permissive
    # ingestion mode their lexical values are retained by the graph even when
    # the pinned type system cannot classify them.
    reference_findings = validate_bpmn_reference_integrity(
        raw,
        import_catalog=import_catalog,
    )
    if reference_findings and not allow_schema_errors:
        raise BpmnNormativeDocumentError(
            "normative_reference_integrity_failed",
            "BPMN XML contains unresolved or incorrectly typed QName/IDREF associations",
            findings=reference_findings,
        )
    import_receipts, import_dependencies = _import_receipts(root, import_catalog)
    all_elements = list(root.iter())
    key_by_identity = {
        id(element): f"occ_{index:08d}"
        for index, element in enumerate(all_elements, start=1)
    }
    sibling_index_by_identity: dict[int, int] = {}
    sibling_qnames_by_parent_identity: dict[int, tuple[str, ...]] = {}
    for parent_element in all_elements:
        children = list(parent_element)
        if not children:
            continue
        sibling_qnames_by_parent_identity[id(parent_element)] = tuple(
            str(child.tag) for child in children
        )
        for child_index, child in enumerate(children):
            sibling_index_by_identity[id(child)] = child_index
    registry = normative_xsd_registry()
    occurrences: list[BpmnNormativeOccurrenceV1] = []
    effective_type_by_identity: dict[int, str | None] = {}
    xsi_type_by_identity: dict[int, str | None] = {}
    matcher_binding_by_identity: dict[int, NormativeContentBinding] = {}
    depth_by_identity: dict[int, int] = {}
    foreign_authority_by_identity: dict[int, str] = {}

    for element in all_elements:
        parent = element.getparent()
        sibling_index = sibling_index_by_identity.get(id(element), 0)
        depth = depth_by_identity.get(id(parent), -1) + 1 if parent is not None else 0
        depth_by_identity[id(element)] = depth
        key = key_by_identity[id(element)]
        element_qname = str(element.tag)
        element_namespace, _element_local = split_clark(element_qname)
        foreign_authority_key: str | None = None
        permissive_foreign_boundary = False
        if parent is None:
            binding = None
            declared_type_qname = registry.element_type(element_qname)
        elif id(parent) in foreign_authority_by_identity and effective_type_by_identity[id(parent)] is None:
            # Once an xsd:any boundary admits an undeclared foreign subtree,
            # its descendants are opaque ordered XML owned by that exact
            # boundary.  Do not invent BPMN particles for vendor content.
            binding = None
            declared_type_qname = None
            foreign_authority_key = foreign_authority_by_identity[id(parent)]
        else:
            sibling_qnames = sibling_qnames_by_parent_identity[id(parent)]
            matcher_binding = resolve_content_binding(
                parent_element_qname=str(parent.tag),
                parent_type_qname=effective_type_by_identity[id(parent)],
                child_element_qname=element_qname,
                sibling_index=sibling_index,
                sibling_element_qnames=sibling_qnames,
            )
            if matcher_binding is None:
                if allow_schema_errors and element_namespace not in {
                    BPMN_MODEL_NS, BPMN_DI_NS, OMG_DI_NS, OMG_DC_NS,
                }:
                    binding = None
                    declared_type_qname = None
                    permissive_foreign_boundary = True
                else:
                    raise BpmnNormativeDocumentError(
                        "normative_child_context_unmatched",
                        f"Element {element_qname!r} has no pinned-XSD placement below {parent.tag!r}",
                    )
            else:
                matcher_binding_by_identity[id(element)] = matcher_binding
                binding = _binding_model(matcher_binding)
                declared_type_qname = matcher_binding.resolved_child_type_qname
        xsi_type = element.attrib.get(clark(XSI_NS, "type"))
        resolved_xsi_type_qname = (
            _qname_value(element, xsi_type).clark_name if xsi_type is not None else None
        )
        xsi_type_by_identity[id(element)] = resolved_xsi_type_qname
        effective_type_qname = resolved_xsi_type_qname or declared_type_qname
        effective_type_by_identity[id(element)] = effective_type_qname
        is_foreign_boundary = (
            binding is not None
            and binding.wildcard
            and element_namespace not in {BPMN_MODEL_NS, BPMN_DI_NS, OMG_DI_NS, OMG_DC_NS}
            and effective_type_qname is None
        )
        if is_foreign_boundary or permissive_foreign_boundary:
            # This occurrence is the schema-boundary root. Descendants point
            # directly to it, while the boundary retains its real wildcard.
            foreign_authority_by_identity[id(element)] = key
            if permissive_foreign_boundary:
                foreign_authority_key = key
        elif foreign_authority_key is not None:
            foreign_authority_by_identity[id(element)] = foreign_authority_key
        parent_nsmap = parent.nsmap if parent is not None else {}
        declarations = [
            BpmnNamespaceDeclarationV1(prefix=prefix or "", namespace=namespace)
            for prefix, namespace in element.nsmap.items()
            if parent_nsmap.get(prefix) != namespace
        ]
        attributes = [
            _attribute(
                element,
                str(name),
                value,
                effective_type_qname=effective_type_qname,
                foreign_opaque=(
                    foreign_authority_key is not None
                    or is_foreign_boundary
                    or permissive_foreign_boundary
                ),
            )
            for name, value in element.attrib.items()
        ]
        xml_ids = [
            item.value.normalized or item.value.lexical.strip()
            for item in attributes
            if item.value.kind == "ID"
        ]
        text_value = (
            _typed_value(element, element.text, effective_type_qname)
            if element.text is not None else None
        )
        children = list(element)
        namespace, _local = split_clark(element_qname)
        occurrence = BpmnNormativeOccurrenceV1(
            key=key,
            parent_key=key_by_identity[id(parent)] if parent is not None else None,
            child_keys=[key_by_identity[id(child)] for child in children],
            sibling_index=sibling_index,
            depth=depth,
            name=_expanded(element_qname),
            preferred_prefix=element.prefix or "",
            declared_type=_expanded(declared_type_qname),
            effective_type=_expanded(effective_type_qname),
            namespace_declarations=declarations,
            attributes=attributes,
            text=text_value,
            tail=element.tail,
            xml_id=xml_ids[0] if xml_ids else None,
            compositor=binding,
            foreign_authority_key=foreign_authority_key,
            domain=_domain(namespace),
            source_line=element.sourceline,
        )
        occurrences.append(occurrence)

    # Registry bindings are persisted per occurrence; this second check proves
    # their ordered sibling set still matches the active checksum-bound
    # registry.  Complete choice/group validity remains proven by XSD above.
    for parent in all_elements:
        children = list(parent)
        if not children:
            continue
        if any(id(item) not in matcher_binding_by_identity for item in children):
            # A foreign wildcard subtree is validated as an opaque ordered
            # subtree by the compiled XSD boundary and lossless graph codec.
            continue
        report = validate_sibling_content(
            parent_element_qname=str(parent.tag),
            parent_type_qname=effective_type_by_identity[id(parent)],
            child_element_qnames=[str(item.tag) for item in children],
            supplied_bindings=[matcher_binding_by_identity[id(item)] for item in children],
            child_xsi_type_qnames=[xsi_type_by_identity[id(item)] for item in children],
        )
        if not report.valid:
            raise BpmnNormativeDocumentError(
                "normative_content_binding_invalid",
                "Pinned content-model binding rejected an XSD-valid sibling sequence: "
                + "; ".join(item.message for item in report.errors),
            )

    target_namespace = root.attrib.get("targetNamespace", "")
    occurrences = _resolve_graph_references(
        occurrences,
        definitions_target_namespace=target_namespace,
        import_receipts=import_receipts,
    )
    root_occurrence = occurrences[0]
    occurrences_by_key = {item.key: item for item in occurrences}
    direct_children = [occurrences_by_key[key] for key in root_occurrence.child_keys]
    document = BpmnNormativeDocumentV1(
        schema_bundle_sha256=verify_pinned_schema_bundle(),
        source_sha256=hashlib.sha256(raw).hexdigest(),
        source_bytes=len(raw),
        definitions_key=root_occurrence.key,
        semantic_root_keys=[
            item.key for item in direct_children if item.name.namespace == BPMN_MODEL_NS
        ],
        di_root_keys=[
            item.key for item in direct_children if item.name.namespace == BPMN_DI_NS
        ],
        occurrences=occurrences,
        import_receipts=import_receipts,
        import_dependencies=import_dependencies,
        source_conformance_valid=not bool(xsd_findings or reference_findings),
    )
    document = _validated_graph_copy(document)
    _validate_external_target_authority(document)
    return document


def parse_bpmn_normative_document(
    xml: str | bytes,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    validate_references: bool = True,
    allow_schema_errors: bool = False,
) -> BpmnNormativeDocumentV1:
    """Public parser with a stable, code-bearing failure contract."""

    try:
        with _binding_resolution_scope():
            return _parse_bpmn_normative_document(
                xml,
                import_catalog=import_catalog,
                validate_references=validate_references,
                allow_schema_errors=allow_schema_errors,
            )
    except BpmnNormativeDocumentError:
        raise
    except ValidationError as error:
        raise BpmnNormativeDocumentError(
            "normative_graph_model_invalid",
            f"BPMN XML could not be represented by the normative graph: {error}",
        ) from error


def _new_element(
    occurrence: BpmnNormativeOccurrenceV1,
    *,
    parent: etree._Element | None,
) -> etree._Element:
    nsmap_values = {
        (item.prefix or None): item.namespace
        for item in occurrence.namespace_declarations
    }
    if occurrence.name.namespace:
        nsmap_values.setdefault(
            occurrence.preferred_prefix or None,
            occurrence.name.namespace,
        )
    for attribute in occurrence.attributes:
        if attribute.name.namespace and attribute.preferred_prefix:
            nsmap_values.setdefault(attribute.preferred_prefix, attribute.name.namespace)
    nsmap = nsmap_values or None
    if parent is None:
        element = etree.Element(occurrence.name.clark_name, nsmap=nsmap)
    else:
        element = etree.SubElement(parent, occurrence.name.clark_name, nsmap=nsmap)
    return element


def _validated_graph_copy(document: BpmnNormativeDocumentV1) -> BpmnNormativeDocumentV1:
    payload = document.model_dump(mode="json")
    # This closed graph contains bounded integers and XML lexical strings.
    encoded = orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)
    if len(encoded) > MAX_NORMATIVE_PERSISTED_BYTES:
        raise BpmnNormativeDocumentError(
            "normative_graph_storage_limit_exceeded",
            "Expanded normative graph exceeds the 32 MB persistence safety boundary",
        )
    try:
        # Size was checked on the full expanded graph above. Equal immutable
        # schema payloads may now share their strict keys within this copy.
        share_graph_schema_payload(document, payload)
        # Reuse only fully checked frozen schema metadata. Every occurrence,
        # lexical value, import receipt and cross-graph invariant still runs
        # through the normal document validators on this fresh mutable copy.
        return BpmnNormativeDocumentV1.model_validate(payload, context=saved_schema_validation_context())
    except ValueError as error:
        raise BpmnNormativeDocumentError(
            "normative_graph_invalid",
            f"Normative graph failed closed validation: {error}",
        ) from error


def _validate_import_receipt_metadata(
    receipts: Sequence[BpmnNormativeImportReceiptV1],
) -> None:
    for receipt in receipts:
        root = _safe_lxml_root(receipt.validated_xml.encode())
        if _expanded(str(root.tag)) != receipt.root_name:
            raise BpmnNormativeDocumentError(
                "normative_import_receipt_root_mismatch",
                f"Import receipt {receipt.location!r} root QName does not match validated content",
            )
        if root.attrib.get("targetNamespace") != receipt.target_namespace:
            raise BpmnNormativeDocumentError(
                "normative_import_receipt_namespace_mismatch",
                f"Import receipt {receipt.location!r} targetNamespace does not match validated content",
            )


def _only_existing_names_changed(baseline: BpmnNormativeDocumentV1, candidate: BpmnNormativeDocumentV1) -> bool:
    """Prove the only delta from a caller-verified graph is string name values."""
    if not baseline.source_conformance_valid or len(baseline.occurrences) != len(candidate.occurrences):
        return False
    restored = []
    for before, after in zip(baseline.occurrences, candidate.occurrences, strict=True):
        if before is after or before == after:
            restored.append(before)
            continue
        if before.name.namespace != BPMN_MODEL_NS or len(before.attributes) != len(after.attributes):
            return False
        attributes = []
        for old, new in zip(before.attributes, after.attributes, strict=True):
            if old != new:
                if (old.name.namespace != "" or old.name.local_name != "name"
                    or old.value.kind != "string" or new.value.kind != "string"
                    or old.schema_fixed is not None
                    or new.value.normalized is not None
                    or new.value.resolved_qnames or new.value.resolved_idrefs
                    or new.value.resolved_occurrence_keys or new.value.external_targets
                    or not new.value.targets_resolved
                    or new.model_copy(update={"value": old.value}) != old):
                    return False
            attributes.append(old)
        if after.model_copy(update={"attributes": attributes}) != before:
            return False
        restored.append(before)
    return candidate.model_copy(update={"occurrences": restored, "source_sha256": baseline.source_sha256, "source_bytes": baseline.source_bytes}) == baseline


def _only_existing_di_values_changed(baseline: BpmnNormativeDocumentV1, candidate: BpmnNormativeDocumentV1) -> bool:
    """Prove that only finite coordinates of existing native DI points changed."""
    if not baseline.source_conformance_valid or len(baseline.occurrences) != len(candidate.occurrences):
        return False
    restored = []
    for before, after in zip(baseline.occurrences, candidate.occurrences, strict=True):
        if before is after or before == after:
            restored.append(before)
            continue
        allowed = ({"x", "y", "width", "height"} if before.name.clark_name == clark(OMG_DC_NS, "Bounds")
                   else {"x", "y"} if before.name.clark_name == clark(OMG_DI_NS, "waypoint") else set())
        if (not allowed or before.compositor is None or before.compositor.wildcard
            or before.compositor.particle_element != before.name):
            return False
        old_attributes = {a.name.clark_name: a for a in before.attributes}
        new_attributes = {a.name.clark_name: a for a in after.attributes}
        if (len(old_attributes) != len(before.attributes) or len(new_attributes) != len(after.attributes)
            or old_attributes.keys() != new_attributes.keys()):
            return False
        for key, old in old_attributes.items():
            new = new_attributes[key]
            if old == new:
                continue
            if (old.name.namespace or old.name.local_name not in allowed or old.schema_fixed is not None
                or old.value.kind not in {"string", "decimal", "integer"} or new.value.kind != old.value.kind
                or new.value.normalized not in {None, new.value.lexical.strip()}
                or new.value.resolved_qnames or new.value.resolved_idrefs or new.value.resolved_occurrence_keys
                or new.value.external_targets or not new.value.targets_resolved
                or new.model_copy(update={"value": old.value}) != old):
                return False
            try:
                value = float(new.value.lexical)
            except ValueError:
                return False
            if not math.isfinite(value) or abs(value) > 10_000_000 or (old.name.local_name in {"width", "height"} and value <= 0):
                return False
        if after.model_copy(update={"attributes": before.attributes}) != before:
            return False
        restored.append(before)
    return candidate.model_copy(update={"occurrences": restored, "source_sha256": baseline.source_sha256, "source_bytes": baseline.source_bytes}) == baseline


def _only_di_geometry_changed(baseline: BpmnNormativeDocumentV1, candidate: BpmnNormativeDocumentV1) -> bool:
    """Also allow schema-bound waypoint insertion/removal under existing edges."""
    if _only_existing_di_values_changed(baseline, candidate):
        return True
    if not baseline.source_conformance_valid:
        return False
    old = {o.key: o for o in baseline.occurrences}
    new = {o.key: o for o in candidate.occurrences}
    if len(new) != len(candidate.occurrences):
        return False
    # The only allowed topology change is a closed, ordered waypoint list.
    ordered = []
    pending = [candidate.definitions_key]
    visited = set()
    while pending:
        key = pending.pop()
        if key in visited or key not in new:
            return False
        visited.add(key)
        occurrence = new[key]
        ordered.append(key)
        for index, child_key in enumerate(occurrence.child_keys):
            child = new.get(child_key)
            if child is None or child.parent_key != key or child.sibling_index != index or child.depth != occurrence.depth + 1:
                return False
        pending.extend(reversed(occurrence.child_keys))
    if ordered != [o.key for o in candidate.occurrences] or len(ordered) > MAX_NORMATIVE_OCCURRENCES:
        return False
    edges = {o.key for o in baseline.occurrences if o.name.clark_name == clark(BPMN_DI_NS, "BPMNEdge")}
    def point(o):
        return o.name.clark_name == clark(OMG_DI_NS, "waypoint") and o.parent_key in edges
    templates = {}
    for occurrence in baseline.occurrences:
        if point(occurrence):
            templates.setdefault(occurrence.parent_key, occurrence)
    for key in new.keys() - old.keys():
        occurrence = new[key]
        template = templates.get(occurrence.parent_key)
        if not point(occurrence) or template is None:
            return False
        try:
            # Validate the newly generated records without recopying the
            # thousands of unchanged authority records.
            type(occurrence).model_validate(occurrence.model_dump(mode="json"))
        except (ValueError, TypeError):
            return False
        # New points must have exactly the same pinned schema metadata as an
        # existing sibling; only coordinates and generated location differ.
        restored = occurrence.model_copy(update={"key": template.key, "sibling_index": template.sibling_index,
            "source_line": template.source_line, "tail": template.tail})
        tiny_before = baseline.model_copy(update={"occurrences": [template]})
        tiny_after = baseline.model_copy(update={"occurrences": [restored]})
        if not _only_existing_di_values_changed(tiny_before, tiny_after):
            return False
    restored_occurrences = []
    for before in baseline.occurrences:
        after = new.get(before.key)
        if after is None:
            if not point(before):
                return False
            restored_occurrences.append(before)
            continue
        updates = {}
        if before.key in edges:
            old_children = [key for key in before.child_keys if not point(old[key])]
            new_children = [key for key in after.child_keys if key in new and not point(new[key])]
            if old_children != new_children or any(key not in new for key in after.child_keys):
                return False
            updates["child_keys"] = before.child_keys
        if before.parent_key in edges:
            updates["sibling_index"] = before.sibling_index
        restored_occurrences.append(after.model_copy(update=updates) if updates else after)
    restored = candidate.model_copy(update={"occurrences": restored_occurrences})
    return _only_existing_di_values_changed(baseline, restored)


def serialize_bpmn_normative_document(
    document: BpmnNormativeDocumentV1,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    validate_references: bool = True,
    verified_name_edit_from: BpmnNormativeDocumentV1 | None = None,
    verified_di_edit_from: BpmnNormativeDocumentV1 | None = None,
    _reuse_verified_reference_checks: bool = False,
    _check_storage_at_persistence: bool = False,
) -> str:
    """Serialize the authoritative occurrence graph and revalidate the result."""

    name_only = verified_name_edit_from is not None and _only_existing_names_changed(verified_name_edit_from, document)
    di_only = verified_di_edit_from is not None and _only_di_geometry_changed(verified_di_edit_from, document)
    if not (name_only or di_only):
        document = _validated_graph_copy(document)
    elif not _check_storage_at_persistence and len(document.model_dump_json().encode("utf-8")) > MAX_NORMATIVE_PERSISTED_BYTES:
        raise BpmnNormativeDocumentError("normative_graph_storage_limit_exceeded", "Expanded normative graph exceeds the 32 MB persistence safety boundary")
    _validate_external_target_authority(document)
    if document.schema_bundle_sha256 != verify_pinned_schema_bundle():
        raise BpmnNormativeDocumentError(
            "normative_schema_bundle_drift",
            "The graph was not built against the active checksum-pinned XSD bundle",
        )
    _validate_import_receipt_metadata(document.import_receipts)
    receipt_fingerprints = {
        (item.namespace, item.location): item.content_sha256
        for item in document.import_receipts
    }
    if import_catalog is not None:
        supplied_fingerprints = _catalog_fingerprints(import_catalog)
        if supplied_fingerprints != receipt_fingerprints:
            raise BpmnNormativeDocumentError(
                "normative_import_catalog_receipt_mismatch",
                "Supplied import catalog content does not exactly match persisted receipts",
            )
        effective_catalog = import_catalog
    else:
        effective_catalog = _catalog_from_receipts(document.import_receipts)

    by_key = {item.key: item for item in document.occurrences}
    elements: dict[str, etree._Element] = {}
    root: etree._Element | None = None
    for occurrence in document.occurrences:
        parent = elements.get(occurrence.parent_key) if occurrence.parent_key is not None else None
        element = _new_element(occurrence, parent=parent)
        elements[occurrence.key] = element
        if parent is None:
            root = element
        for attribute in occurrence.attributes:
            element.set(attribute.name.clark_name, attribute.value.lexical)
        if occurrence.text is not None:
            element.text = occurrence.text.lexical
        element.tail = occurrence.tail
    if root is None:  # pragma: no cover - model validation guarantees a root
        raise BpmnNormativeDocumentError("normative_graph_root_missing", "Normative graph has no root")
    raw = etree.tostring(
        root,
        encoding="UTF-8",
        xml_declaration=True,
        pretty_print=False,
    )
    if len(raw) > MAX_NORMATIVE_XML_BYTES:
        raise BpmnNormativeDocumentError(
            "normative_xml_too_large",
            "Normative graph serializes beyond the 2 MB governed document boundary",
        )
    if document.source_conformance_valid:
        findings = PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(raw)
        if findings:
            raise BpmnNormativeDocumentError(
                "normative_graph_xsd_invalid",
                "The normative occurrence graph serialized to XSD-invalid BPMN",
                findings=findings,
            )
        # The locked transaction has verified the baseline references. Exact
        # name/DI proof leaves every reference token and import unchanged.
        # Other callers, including unproven edits, always run this check.
        reference_findings = [] if (
            _reuse_verified_reference_checks and (name_only or di_only)
        ) else validate_bpmn_reference_integrity(
            raw,
            import_catalog=effective_catalog,
        )
        if reference_findings:
            raise BpmnNormativeDocumentError(
                "normative_graph_reference_invalid",
                "The normative occurrence graph serialized with invalid references",
                findings=reference_findings,
            )
    if name_only or di_only:
        return raw.decode("utf-8")
    # Reparse the emitted body and compare expanded authority. This validates
    # every persisted particle/attribute binding against the active registry,
    # catches forged mutable nested models, and proves that no graph token was
    # silently dropped by serialization.
    reparsed = parse_bpmn_normative_document(
        raw,
        import_catalog=effective_catalog,
        allow_schema_errors=not document.source_conformance_valid,
    )
    if not normative_graph_equivalent(document, reparsed):
        raise BpmnNormativeDocumentError(
            "normative_graph_round_trip_mismatch",
            "Serialized BPMN does not reproduce the authoritative expanded occurrence graph",
        )
    return raw.decode()


def _descendant_keys(
    roots: Sequence[str],
    by_key: Mapping[str, BpmnNormativeOccurrenceV1],
) -> set[str]:
    values: set[str] = set()
    stack = list(reversed(roots))
    while stack:
        key = stack.pop()
        if key in values:
            continue
        values.add(key)
        stack.extend(reversed(by_key[key].child_keys))
    return values


def _expanded_name_payload(value: BpmnExpandedNameV1 | None) -> str | None:
    return value.clark_name if value is not None else None


def _expanded_value_payload(
    value: BpmnNormativeValueV1,
    *,
    key_ordinal: Mapping[str, str],
    by_key: Mapping[str, BpmnNormativeOccurrenceV1],
    lexical: bool,
) -> dict[str, object]:
    if lexical:
        scalar: object = value.lexical
    elif value.kind == "QName":
        scalar = [item.clark_name for item in value.resolved_qnames]
    elif value.kind in {"IDREF", "IDREFS"}:
        scalar = list(value.resolved_idrefs)
    elif value.kind in {"ID", "boolean", "integer", "decimal", "anyURI"}:
        scalar = value.normalized
    else:
        scalar = value.lexical
    # Empty tuples encode to the same JSON arrays without allocating thousands
    # of identical temporary lists for coordinate values during every save.
    internal_targets: list[object] | None = None
    for key in value.resolved_occurrence_keys:
        if internal_targets is None:
            internal_targets = []
        if key in key_ordinal:
            internal_targets.append(key_ordinal[key])
        else:
            target = by_key[key]
            internal_targets.append({
                "name": target.name.clark_name,
                "xml_id": target.xml_id,
            })
    return {
        "kind": value.kind,
        "value": scalar,
        "internal_targets": internal_targets if internal_targets is not None else (),
        "external_targets": [
            {
                "kind": item.kind,
                "name": item.name.clark_name,
                "import_namespace": item.import_namespace,
                "import_location": item.import_location,
                # Imported documents are deliberately opaque, bounded,
                # content-addressed dependencies.  A shallow expanded-token
                # canonicalizer cannot safely normalize XSD XPath values,
                # annotations, or every external format's mixed content.
                "content_sha256": item.content_sha256,
                "target_xml_id": item.target_xml_id,
                "component_kind": item.component_kind,
                "declared_type": _expanded_name_payload(item.declared_type),
            }
            for item in value.external_targets
        ] if value.external_targets else (),
    }


def _binding_payload(binding: BpmnCompositorBindingV1 | None) -> object:
    if binding is None:
        return None
    return shared_schema_projection(binding, "content", _binding_payload_uncached)


def _binding_payload_uncached(binding: BpmnCompositorBindingV1) -> dict[str, object]:
    return {
        "format": binding.format,
        "schema_bundle_sha256": binding.schema_bundle_sha256,
        "registry_inventory_sha256": binding.registry_inventory_sha256,
        "owner_type": binding.owner_type.clark_name,
        "declaring_owner_type": binding.declaring_owner_type.clark_name,
        "particle_element": _expanded_name_payload(binding.particle_element),
        "compositor_path": binding.compositor_path,
        "min_occurs": binding.min_occurs,
        "max_occurs": binding.max_occurs,
        "contextual_min_occurs": binding.contextual_min_occurs,
        "contextual_max_occurs": binding.contextual_max_occurs,
        "via_inheritance": binding.via_inheritance,
        "via_substitution": binding.via_substitution,
        "wildcard": binding.wildcard,
        "wildcard_namespace": binding.wildcard_namespace,
        "process_contents": binding.process_contents,
        "element_abstract": binding.element_abstract,
        "ordered_sequence_positions": binding.ordered_sequence_positions,
        "exclusive_choice_branches": binding.exclusive_choice_branches,
        "source_schema": binding.source_schema,
        "source_line": binding.source_line,
    }


def _attribute_binding_payload(binding: BpmnAttributeBindingV1) -> dict[str, object]:
    return shared_schema_projection(binding, "attribute", _attribute_binding_payload_uncached)


def _attribute_binding_payload_uncached(binding: BpmnAttributeBindingV1) -> dict[str, object]:
    return {
        "format": binding.format,
        "schema_bundle_sha256": binding.schema_bundle_sha256,
        "registry_inventory_sha256": binding.registry_inventory_sha256,
        "kind": binding.kind,
        "owner_type": _expanded_name_payload(binding.owner_type),
        "declaring_owner_type": _expanded_name_payload(binding.declaring_owner_type),
        "attribute_name": binding.attribute_name.clark_name,
        "declared_type": _expanded_name_payload(binding.declared_type),
        "use": binding.use,
        "schema_default": binding.schema_default,
        "schema_fixed": binding.schema_fixed,
        "enum_values": binding.enum_values,
        "enum_is_exhaustive": binding.enum_is_exhaustive,
        "via_inheritance": binding.via_inheritance,
        "wildcard_namespace": binding.wildcard_namespace,
        "process_contents": binding.process_contents,
        "source_schema": binding.source_schema,
        "source_line": binding.source_line,
    }


def _graph_projection(
    document: BpmnNormativeDocumentV1,
    *,
    scope: str,
    lexical: bool,
    _stream_occurrences: bool = False,
) -> dict[str, object]:
    by_key = {item.key: item for item in document.occurrences}
    if scope == "semantic":
        selected = {document.definitions_key} | _descendant_keys(document.semantic_root_keys, by_key)
    elif scope == "di":
        selected = _descendant_keys(document.di_root_keys, by_key)
    else:
        selected = set(by_key)
    ordered = [item for item in document.occurrences if item.key in selected]
    key_ordinal = {item.key: f"n{index:08d}" for index, item in enumerate(ordered, start=1)}
    projected_children = {
        item.key: tuple(key for key in item.child_keys if key in selected)
        for item in ordered
    }
    projected_roots = [
        item.key for item in ordered
        if item.parent_key is None or item.parent_key not in selected
    ]
    projected_sibling_index = {
        key: index for children in projected_children.values()
        for index, key in enumerate(children)
    }
    projected_sibling_index.update({key: index for index, key in enumerate(projected_roots)})
    projected_depth: dict[str, int] = {}
    for item in ordered:
        projected_depth[item.key] = (
            projected_depth[item.parent_key] + 1
            if item.parent_key in projected_depth
            else 0
        )

    registry = normative_xsd_registry()

    def mixed_or_simple(occurrence: BpmnNormativeOccurrenceV1 | None) -> bool:
        if occurrence is None:
            return False
        type_qname = occurrence.effective_type.clark_name if occurrence.effective_type else None
        if type_qname in registry.simple_types:
            return True
        if _type_is_effectively_mixed(type_qname):
            return True
        return occurrence.foreign_authority_key is not None or bool(
            occurrence.compositor is not None
            and occurrence.compositor.wildcard
            and occurrence.domain == "foreign"
        )

    def occurrence_payloads():
        for occurrence in ordered:
            attributes = [
                {
                    "name": attribute.name.clark_name,
                    **({"preferred_prefix": attribute.preferred_prefix} if lexical else {}),
                    "declared_type": _expanded_name_payload(attribute.declared_type),
                    "specified": attribute.specified,
                    "schema_default": attribute.schema_default,
                    "schema_fixed": attribute.schema_fixed,
                    "binding": _attribute_binding_payload(attribute.binding),
                    "value": _expanded_value_payload(
                        attribute.value,
                        key_ordinal=key_ordinal,
                        by_key=by_key,
                        lexical=lexical,
                    ),
                }
                for attribute in occurrence.attributes
            ]
            if not lexical:
                attributes.sort(key=lambda item: str(item["name"]))
            text_payload: object = None
            if occurrence.text is not None:
                if lexical or occurrence.text.lexical.strip() or mixed_or_simple(occurrence):
                    text_payload = _expanded_value_payload(
                        occurrence.text,
                        key_ordinal=key_ordinal,
                        by_key=by_key,
                        lexical=lexical,
                    )
            parent_occurrence = by_key.get(occurrence.parent_key or "")
            tail = (
                occurrence.tail
                if lexical
                or (occurrence.tail and occurrence.tail.strip())
                or (occurrence.tail is not None and mixed_or_simple(parent_occurrence))
                else None
            )
            payload: dict[str, object] = {
                "key": key_ordinal[occurrence.key],
                "parent": key_ordinal.get(occurrence.parent_key or ""),
                "children": [key_ordinal[key] for key in projected_children[occurrence.key]] if projected_children[occurrence.key] else (),
                "sibling_index": projected_sibling_index[occurrence.key],
                "depth": projected_depth[occurrence.key],
                "name": occurrence.name.clark_name,
                "declared_type": _expanded_name_payload(occurrence.declared_type),
                "effective_type": _expanded_name_payload(occurrence.effective_type),
                "attributes": attributes,
                "text": text_payload,
                "tail": tail,
                "xml_id": occurrence.xml_id,
                "compositor": _binding_payload(occurrence.compositor),
                "foreign_authority": key_ordinal.get(occurrence.foreign_authority_key or ""),
                "domain": occurrence.domain,
            }
            if lexical:
                payload["preferred_prefix"] = occurrence.preferred_prefix
                payload["namespace_declarations"] = [
                    [item.prefix, item.namespace] for item in occurrence.namespace_declarations
                ]
            yield payload

    roots = (
        document.semantic_root_keys
        if scope == "semantic"
        else document.di_root_keys
        if scope == "di"
        else [*document.semantic_root_keys, *document.di_root_keys]
    )
    payload = {
        "format": document.format,
        "schema_bundle_sha256": document.schema_bundle_sha256,
        "scope": scope,
        "roots": [key_ordinal[key] for key in roots if key in key_ordinal],
        "occurrences": occurrence_payloads() if _stream_occurrences else list(occurrence_payloads()),
    }
    if scope in {"semantic", "all"}:
        payload["imports"] = [
            {
                "namespace": item.namespace,
                "location": item.location,
                "import_type": item.import_type,
                "content_sha256": item.content_sha256,
                "target_namespace": item.target_namespace,
                "root_name": _expanded_name_payload(item.root_name),
                **({"validated_xml": item.validated_xml} if lexical else {}),
            }
            for item in document.import_receipts
        ]
        payload["import_dependencies"] = [
            item.model_dump(mode="json")
            for item in document.import_dependencies
        ]
    return payload


def _projection_sha256(payload: Mapping[str, object]) -> str:
    from types import GeneratorType
    if not isinstance(payload.get("occurrences"), GeneratorType):
        return hashlib.sha256(orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)).hexdigest()
    # Match the exact canonical JSON contract while releasing each temporary
    # occurrence before building the next one. Keeping the whole projection
    # alive caused large cyclic-GC pauses during otherwise small canvas edits.
    digest = hashlib.sha256()
    digest.update(b"{")
    for index, key in enumerate(sorted(payload)):
        if index:
            digest.update(b",")
        digest.update(orjson.dumps(key))
        digest.update(b":")
        value = payload[key]
        if key == "occurrences":
            digest.update(b"[")
            for row_index, row in enumerate(value):
                if row_index:
                    digest.update(b",")
                digest.update(orjson.dumps(row, option=orjson.OPT_SORT_KEYS))
            digest.update(b"]")
        else:
            digest.update(orjson.dumps(value, option=orjson.OPT_SORT_KEYS))
    digest.update(b"}")
    return digest.hexdigest()


def normative_graph_sha256(document: BpmnNormativeDocumentV1) -> str:
    """Hash the full expanded graph, ignoring prefixes, source lines and key spelling."""

    return _projection_sha256(_graph_projection(document, scope="all", lexical=False, _stream_occurrences=True))


def normative_semantic_graph_sha256(document: BpmnNormativeDocumentV1) -> str:
    """Hash semantic ancestry only; DI geometry/identities cannot affect it."""

    return _projection_sha256(_graph_projection(document, scope="semantic", lexical=False, _stream_occurrences=True))


def normative_di_graph_sha256(document: BpmnNormativeDocumentV1) -> str:
    """Hash BPMNDI/DI/DC ancestry and its stable semantic target identities."""

    return _projection_sha256(_graph_projection(document, scope="di", lexical=False, _stream_occurrences=True))


def normative_lexical_graph_sha256(document: BpmnNormativeDocumentV1) -> str:
    """Hash exact prefixes, namespace placement, lexical values and mixed whitespace."""

    return _projection_sha256(_graph_projection(document, scope="all", lexical=True, _stream_occurrences=True))


def translate_bpmn_normative_di(
    document: BpmnNormativeDocumentV1,
    *,
    dx: float,
    dy: float,
    diagram_occurrence_key: str | None = None,
) -> BpmnNormativeDocumentV1:
    """Rigidly translate one selected Diagram view (or every view if omitted)."""

    if not all(math.isfinite(value) for value in (dx, dy)):
        raise BpmnNormativeDocumentError(
            "normative_di_translation_invalid",
            "Normative DI translation requires finite offsets",
        )
    document = _validated_graph_copy(document)
    by_key = {item.key: item for item in document.occurrences}
    selected_roots = document.di_root_keys
    if diagram_occurrence_key is not None:
        selected = by_key.get(diagram_occurrence_key)
        if (
            selected is None
            or diagram_occurrence_key not in document.di_root_keys
            or selected.name.clark_name != clark(BPMN_DI_NS, "BPMNDiagram")
        ):
            raise BpmnNormativeDocumentError(
                "normative_di_translation_selection_invalid",
                "DI translation selection must identify a direct BPMNDiagram root",
            )
        selected_roots = [diagram_occurrence_key]
    di_keys = _descendant_keys(selected_roots, by_key)

    def number(value: float) -> str:
        # Coordinates are xsd:double. Preserve the shortest decimal that
        # round-trips to the exact binary64 value used by the native
        # projection; 15 significant digits can shift click-placed geometry
        # by a few ulps and break strict graph-to-native equivalence.
        return str(int(value)) if float(value).is_integer() else repr(float(value))

    occurrences: list[BpmnNormativeOccurrenceV1] = []
    for occurrence in document.occurrences:
        binding = occurrence.compositor
        genuine_geometry = bool(
            binding is not None
            and not binding.wildcard
            and binding.particle_element is not None
            and binding.particle_element.clark_name == occurrence.name.clark_name
            and occurrence.name.clark_name in {
                clark(OMG_DC_NS, "Bounds"),
                clark(OMG_DI_NS, "waypoint"),
            }
        )
        if occurrence.key not in di_keys or not genuine_geometry:
            occurrences.append(occurrence)
            continue
        attributes: list[BpmnNormativeAttributeV1] = []
        for attribute in occurrence.attributes:
            if (
                attribute.name.namespace
                or attribute.name.local_name not in {"x", "y"}
                or attribute.binding.kind != "declared"
            ):
                attributes.append(attribute)
                continue
            offset = dx if attribute.name.local_name == "x" else dy
            lexical = number(float(attribute.value.lexical) + offset)
            value_payload = attribute.value.model_dump(mode="json")
            value_payload.update({"lexical": lexical, "normalized": lexical})
            attributes.append(attribute.model_copy(update={
                "value": BpmnNormativeValueV1.model_validate(value_payload),
            }))
        occurrences.append(occurrence.model_copy(update={"attributes": attributes}))
    payload = document.model_dump(mode="json")
    payload["occurrences"] = [item.model_dump(mode="json") for item in occurrences]
    return _validated_graph_copy(BpmnNormativeDocumentV1.model_validate(payload))


def normative_graph_equivalent(
    left: BpmnNormativeDocumentV1,
    right: BpmnNormativeDocumentV1,
) -> bool:
    return normative_graph_sha256(left) == normative_graph_sha256(right)


__all__ = (
    "BpmnNormativeDocumentError",
    "normative_graph_equivalent",
    "normative_graph_sha256",
    "normative_semantic_graph_sha256",
    "normative_di_graph_sha256",
    "normative_lexical_graph_sha256",
    "normative_import_catalog",
    "parse_bpmn_normative_document",
    "safe_bpmn_xml_root",
    "serialize_bpmn_normative_document",
    "translate_bpmn_normative_di",
)
