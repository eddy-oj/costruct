from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Iterable

from lxml import etree

from .xsd_validation import SCHEMA_DIRECTORY, verify_pinned_schema_bundle


XSD_NS = "http://www.w3.org/2001/XMLSchema"
BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMN_DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
OMG_DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
OMG_DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
XSD_SCHEMA_NS = XSD_NS
XSD_FILES = ("BPMN20.xsd", "Semantic.xsd", "BPMNDI.xsd", "DC.xsd", "DI.xsd")
REGISTRY_FORMAT_VERSION = 1
_ANONYMOUS_TYPE_NS = "urn:costruct:bpmn-xsd-registry:anonymous-type"
_XSD = {"xsd": XSD_NS}


def clark(namespace: str, local_name: str) -> str:
    return f"{{{namespace}}}{local_name}" if namespace else local_name


def split_clark(value: str) -> tuple[str, str]:
    if value.startswith("{") and "}" in value:
        namespace, local_name = value[1:].split("}", 1)
        return namespace, local_name
    return "", value


def _qname(value: str | None, node: etree._Element) -> str | None:
    """Expand an XML Schema QName using the declaration's in-scope namespaces."""

    if not value:
        return None
    if ":" in value:
        prefix, local_name = value.split(":", 1)
        namespace = node.nsmap.get(prefix)
        if namespace is None:
            raise ValueError(f"Unbound QName prefix {prefix!r} in pinned XSD")
        return clark(str(namespace), local_name)
    # QName-valued attributes use the in-scope default namespace.  The schema's
    # target namespace is not a valid fallback when no default namespace exists.
    return clark(str(node.nsmap.get(None) or ""), value)


def _qnames(value: str | None, node: etree._Element) -> tuple[str, ...]:
    return tuple(item for token in (value or "").split() if (item := _qname(token, node)))


def _nearest_complex_type(node: etree._Element) -> etree._Element | None:
    cursor = node.getparent()
    while cursor is not None:
        if cursor.tag == clark(XSD_NS, "complexType"):
            return cursor
        cursor = cursor.getparent()
    return None


def _sibling_ordinal(node: etree._Element) -> int:
    return 1 + sum(1 for sibling in node.itersiblings(preceding=True) if sibling.tag == node.tag)


def _compositor_path(node: etree._Element, owner: etree._Element) -> tuple[str, ...]:
    """Return a stable, collision-resistant path through the owner's compositor."""

    values: list[str] = []
    cursor: etree._Element | None = node
    while cursor is not None and cursor is not owner:
        local_name = etree.QName(cursor).localname
        if local_name in {"sequence", "choice", "all", "element", "any"}:
            values.append(f"{local_name}[{_sibling_ordinal(cursor)}]")
        cursor = cursor.getparent()
    return tuple(reversed(values))


def _anonymous_type_qname(path: Path, node: etree._Element, kind: str, ordinal: int) -> str:
    # Anonymous schema components do not have XML QNames, but the registry
    # needs a stable checksum-bound identity for joins.  Keep that identity in
    # the private registry namespace and make its local part an XML NCName so
    # it can safely travel through the normative authority model.  The source
    # file, component kind, line, and sibling ordinal remain unambiguous.
    local_name = (
        f"{path.name}__{kind}__line_{int(node.sourceline or 0)}"
        f"__ordinal_{ordinal}"
    )
    return clark(_ANONYMOUS_TYPE_NS, local_name)


@dataclass(frozen=True, slots=True)
class XsdSchemaReference:
    kind: str
    namespace: str
    schema_location: str | None
    source_line: int


@dataclass(frozen=True, slots=True)
class XsdSchemaDocument:
    filename: str
    target_namespace: str
    element_form_default: str
    attribute_form_default: str
    references: tuple[XsdSchemaReference, ...]


@dataclass(frozen=True, slots=True)
class XsdElementDeclaration:
    qname: str
    type_qname: str | None
    abstract: bool
    substitution_head_qname: str | None
    source_schema: str
    source_line: int
    nillable: bool = False
    default: str | None = None
    fixed: str | None = None


@dataclass(frozen=True, slots=True)
class XsdGlobalAttributeDeclaration:
    qname: str
    type_qname: str | None
    default: str | None
    fixed: str | None
    enum_values: tuple[str, ...]
    enum_is_exhaustive: bool
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class XsdElementParticle:
    owner_type_qname: str
    element_qname: str
    declared_type_qname: str | None
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    source_schema: str
    source_line: int
    declaration_kind: str = "name"
    nillable: bool = False
    default: str | None = None
    fixed: str | None = None

    @property
    def required(self) -> bool:
        return self.min_occurs != "0"

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return self.element_qname, self.owner_type_qname, self.compositor_path


@dataclass(frozen=True, slots=True)
class XsdAttributeRule:
    owner_type_qname: str
    namespace: str
    local_name: str
    type_qname: str | None
    use: str
    default: str | None
    fixed: str | None
    enum_values: tuple[str, ...]
    source_schema: str
    source_line: int
    enum_is_exhaustive: bool = False
    declaration_kind: str = "name"

    @property
    def qname(self) -> str:
        return clark(self.namespace, self.local_name)

    @property
    def required(self) -> bool:
        return self.use == "required"

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return self.qname, self.owner_type_qname, ("@attribute",)


@dataclass(frozen=True, slots=True)
class XsdElementWildcard:
    owner_type_qname: str
    compositor_path: tuple[str, ...]
    namespace_constraint: str
    process_contents: str
    min_occurs: str
    max_occurs: str
    source_schema: str
    source_line: int

    @property
    def required(self) -> bool:
        return self.min_occurs != "0"

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return "*", self.owner_type_qname, self.compositor_path


@dataclass(frozen=True, slots=True)
class XsdAnyAttributeRule:
    owner_type_qname: str
    namespace_constraint: str
    process_contents: str
    source_schema: str
    source_line: int

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return "@*", self.owner_type_qname, ("@anyAttribute",)


@dataclass(frozen=True, slots=True)
class XsdSimpleTypeDefinition:
    qname: str
    anonymous: bool
    variety: str
    base_type_qnames: tuple[str, ...]
    direct_enum_values: tuple[str, ...]
    enum_values: tuple[str, ...]
    enum_is_exhaustive: bool
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class XsdComplexTypeDefinition:
    qname: str
    base_type_qname: str | None
    derivation: str | None
    abstract: bool
    anonymous: bool
    mixed: bool
    particles: tuple[XsdElementParticle, ...]
    attributes: tuple[XsdAttributeRule, ...]
    element_wildcards: tuple[XsdElementWildcard, ...]
    any_attributes: tuple[XsdAnyAttributeRule, ...]
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class XsdEffectiveElementPlacement:
    owner_type_qname: str
    element_qname: str
    declared_type_qname: str | None
    compositor_path: tuple[str, ...]
    declaring_owner_type_qname: str
    particle_element_qname: str
    min_occurs: str
    max_occurs: str
    via_inheritance: bool
    via_substitution: bool
    abstract: bool
    source_schema: str
    source_line: int
    particle: XsdElementParticle

    @property
    def required(self) -> bool:
        return self.min_occurs != "0"

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return self.element_qname, self.owner_type_qname, self.compositor_path


@dataclass(frozen=True, slots=True)
class XsdEffectiveAttributePlacement:
    owner_type_qname: str
    attribute_qname: str
    declaring_owner_type_qname: str
    via_inheritance: bool
    rule: XsdAttributeRule

    @property
    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        return self.attribute_qname, self.owner_type_qname, ("@attribute",)


@dataclass(frozen=True, slots=True)
class XsdResolvedChild:
    element_qname: str
    type_qname: str | None
    particle: XsdElementParticle
    via_substitution: bool
    abstract: bool
    effective_placement: XsdEffectiveElementPlacement | None = None


@dataclass(frozen=True, slots=True)
class XsdReachableInventory:
    root_element_qname: str
    global_element_qnames: tuple[str, ...]
    type_qnames: tuple[str, ...]
    placement_identities: tuple[tuple[str, str, tuple[str, ...]], ...]


class XsdRegistryDriftError(AssertionError):
    """Raised when a checksum-bound inventory differs from its accepted baseline."""


class BpmnNormativeXsdRegistry:
    """Structural inventory of the checksum-pinned official BPMN 2.0.2 XSDs.

    This records normative declarations and placements only.  It deliberately
    has no implementation-support classification and never treats an unknown
    QName or context as pass-through support.
    """

    def __init__(self) -> None:
        before = verify_pinned_schema_bundle()
        self.bundle_sha256 = before
        self.schemas: dict[str, XsdSchemaDocument] = {}
        self.elements: dict[str, XsdElementDeclaration] = {}
        self.global_attributes: dict[str, XsdGlobalAttributeDeclaration] = {}
        self.types: dict[str, XsdComplexTypeDefinition] = {}
        self.simple_types: dict[str, XsdSimpleTypeDefinition] = {}
        self.simple_type_enums: dict[str, tuple[str, ...]] = {}
        self.substitution_heads: dict[str, str] = {}
        self.direct_particles: tuple[XsdElementParticle, ...] = ()
        self.direct_attributes: tuple[XsdAttributeRule, ...] = ()
        self.element_wildcards: tuple[XsdElementWildcard, ...] = ()
        self.any_attributes: tuple[XsdAnyAttributeRule, ...] = ()
        self._simple_type_nodes: dict[str, etree._Element] = {}
        self._simple_type_skeletons: dict[str, tuple[bool, str, tuple[str, ...], tuple[str, ...], str, int]] = {}
        self._parse_bundle()
        after = verify_pinned_schema_bundle()
        if after != before:
            raise XsdRegistryDriftError("Pinned XSD bundle changed while the registry was being built")

    @staticmethod
    def _parse_document(path: Path) -> etree._Element:
        parser = etree.XMLParser(
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            dtd_validation=False,
            huge_tree=False,
            recover=False,
        )
        return etree.parse(str(path), parser).getroot()

    def _parse_bundle(self) -> None:
        parsed: list[tuple[Path, etree._Element, str, str, str]] = []
        complex_node_qnames: dict[tuple[str, str], str] = {}
        simple_node_qnames: dict[tuple[str, str], str] = {}

        for filename in XSD_FILES:
            path = SCHEMA_DIRECTORY / filename
            root = self._parse_document(path)
            target_namespace = str(root.get("targetNamespace") or "")
            element_form = str(root.get("elementFormDefault") or "unqualified")
            attribute_form = str(root.get("attributeFormDefault") or "unqualified")
            references = tuple(
                XsdSchemaReference(
                    kind=etree.QName(item).localname,
                    namespace=(
                        str(item.get("namespace") or "")
                        if etree.QName(item).localname == "import"
                        else target_namespace
                    ),
                    schema_location=item.get("schemaLocation"),
                    source_line=int(item.sourceline or 0),
                )
                for item in root.xpath("./xsd:import | ./xsd:include", namespaces=_XSD)
            )
            self.schemas[filename] = XsdSchemaDocument(
                filename=filename,
                target_namespace=target_namespace,
                element_form_default=element_form,
                attribute_form_default=attribute_form,
                references=references,
            )
            parsed.append((path, root, target_namespace, element_form, attribute_form))

            anonymous_complex_ordinal = 0
            for item in root.xpath(".//xsd:complexType", namespaces=_XSD):
                name = item.get("name")
                if name:
                    qname = clark(target_namespace, str(name))
                else:
                    anonymous_complex_ordinal += 1
                    qname = _anonymous_type_qname(path, item, "complexType", anonymous_complex_ordinal)
                complex_node_qnames[(path.name, item.getroottree().getpath(item))] = qname

            anonymous_simple_ordinal = 0
            for item in root.xpath(".//xsd:simpleType", namespaces=_XSD):
                name = item.get("name")
                if name:
                    qname = clark(target_namespace, str(name))
                else:
                    anonymous_simple_ordinal += 1
                    qname = _anonymous_type_qname(path, item, "simpleType", anonymous_simple_ordinal)
                simple_node_qnames[(path.name, item.getroottree().getpath(item))] = qname
                self._simple_type_nodes[qname] = item

        def node_qname(path: Path, node: etree._Element, mapping: dict[tuple[str, str], str]) -> str:
            return mapping[(path.name, node.getroottree().getpath(node))]

        # First capture simple-type structure, then resolve aliases and unions.
        for path, root, _target_namespace, _element_form, _attribute_form in parsed:
            for simple_type in root.xpath(".//xsd:simpleType", namespaces=_XSD):
                type_qname = node_qname(path, simple_type, simple_node_qnames)
                restriction = simple_type.find(clark(XSD_NS, "restriction"))
                union = simple_type.find(clark(XSD_NS, "union"))
                list_node = simple_type.find(clark(XSD_NS, "list"))
                bases: list[str] = []
                direct_enums: tuple[str, ...] = ()
                if restriction is not None:
                    variety = "restriction"
                    base = _qname(restriction.get("base"), restriction)
                    if base:
                        bases.append(base)
                    direct_enums = tuple(
                        str(item.get("value"))
                        for item in restriction.xpath("./xsd:enumeration[@value]", namespaces=_XSD)
                    )
                    inline = restriction.find(clark(XSD_NS, "simpleType"))
                    if inline is not None:
                        bases.append(node_qname(path, inline, simple_node_qnames))
                elif union is not None:
                    variety = "union"
                    bases.extend(_qnames(union.get("memberTypes"), union))
                    bases.extend(
                        node_qname(path, item, simple_node_qnames)
                        for item in union.findall(clark(XSD_NS, "simpleType"))
                    )
                elif list_node is not None:
                    variety = "list"
                    item_type = _qname(list_node.get("itemType"), list_node)
                    if item_type:
                        bases.append(item_type)
                    inline = list_node.find(clark(XSD_NS, "simpleType"))
                    if inline is not None:
                        bases.append(node_qname(path, inline, simple_node_qnames))
                else:
                    variety = "unknown"
                self._simple_type_skeletons[type_qname] = (
                    simple_type.get("name") is None,
                    variety,
                    tuple(bases),
                    direct_enums,
                    path.name,
                    int(simple_type.sourceline or 0),
                )

        for type_qname, skeleton in sorted(self._simple_type_skeletons.items()):
            anonymous, variety, bases, direct_enums, source_schema, source_line = skeleton
            enum_values, exhaustive = self._resolved_enum(type_qname)
            self.simple_types[type_qname] = XsdSimpleTypeDefinition(
                qname=type_qname,
                anonymous=anonymous,
                variety=variety,
                base_type_qnames=bases,
                direct_enum_values=direct_enums,
                enum_values=enum_values,
                enum_is_exhaustive=exhaustive,
                source_schema=source_schema,
                source_line=source_line,
            )
        self.simple_type_enums = {
            qname: definition.enum_values for qname, definition in self.simple_types.items()
        }

        def declared_type(path: Path, node: etree._Element) -> str | None:
            explicit = _qname(node.get("type"), node)
            if explicit:
                return explicit
            complex_type = node.find(clark(XSD_NS, "complexType"))
            if complex_type is not None:
                return node_qname(path, complex_type, complex_node_qnames)
            simple_type = node.find(clark(XSD_NS, "simpleType"))
            if simple_type is not None:
                return node_qname(path, simple_type, simple_node_qnames)
            return None

        # Global declarations must be known before ref particles are parsed.
        for path, root, target_namespace, _element_form, _attribute_form in parsed:
            for element in root.xpath("./xsd:element[@name]", namespaces=_XSD):
                element_qname = clark(target_namespace, str(element.get("name")))
                declaration = XsdElementDeclaration(
                    qname=element_qname,
                    type_qname=declared_type(path, element),
                    abstract=element.get("abstract") in {"true", "1"},
                    substitution_head_qname=_qname(element.get("substitutionGroup"), element),
                    source_schema=path.name,
                    source_line=int(element.sourceline or 0),
                    nillable=element.get("nillable") in {"true", "1"},
                    default=element.get("default"),
                    fixed=element.get("fixed"),
                )
                self.elements[element_qname] = declaration
                if declaration.substitution_head_qname:
                    self.substitution_heads[element_qname] = declaration.substitution_head_qname

            for attribute in root.xpath("./xsd:attribute[@name]", namespaces=_XSD):
                attribute_qname = clark(target_namespace, str(attribute.get("name")))
                type_qname = declared_type(path, attribute)
                enum_values, exhaustive = self._enum_values(type_qname)
                self.global_attributes[attribute_qname] = XsdGlobalAttributeDeclaration(
                    qname=attribute_qname,
                    type_qname=type_qname,
                    default=attribute.get("default"),
                    fixed=attribute.get("fixed"),
                    enum_values=enum_values,
                    enum_is_exhaustive=exhaustive,
                    source_schema=path.name,
                    source_line=int(attribute.sourceline or 0),
                )

        all_particles: list[XsdElementParticle] = []
        all_attributes: list[XsdAttributeRule] = []
        all_element_wildcards: list[XsdElementWildcard] = []
        all_any_attributes: list[XsdAnyAttributeRule] = []

        for path, root, target_namespace, element_form, attribute_form in parsed:
            for complex_type in root.xpath(".//xsd:complexType", namespaces=_XSD):
                type_qname = node_qname(path, complex_type, complex_node_qnames)
                derivation_nodes = complex_type.xpath(
                    "./xsd:complexContent/xsd:extension | ./xsd:complexContent/xsd:restriction"
                    " | ./xsd:simpleContent/xsd:extension | ./xsd:simpleContent/xsd:restriction",
                    namespaces=_XSD,
                )
                derivation_node = derivation_nodes[0] if derivation_nodes else None
                base_type_qname = (
                    _qname(derivation_node.get("base"), derivation_node)
                    if derivation_node is not None
                    else None
                )
                derivation = etree.QName(derivation_node).localname if derivation_node is not None else None

                particles: list[XsdElementParticle] = []
                for element in complex_type.xpath(".//xsd:element[@name or @ref]", namespaces=_XSD):
                    if _nearest_complex_type(element) is not complex_type:
                        continue
                    is_ref = element.get("ref") is not None
                    if is_ref:
                        element_qname = _qname(element.get("ref"), element)
                        declaration = self.elements.get(element_qname or "")
                        type_for_element = declaration.type_qname if declaration else None
                    else:
                        namespace = (
                            target_namespace
                            if str(element.get("form") or element_form) == "qualified"
                            else ""
                        )
                        element_qname = clark(namespace, str(element.get("name")))
                        type_for_element = declared_type(path, element)
                    if not element_qname:
                        continue
                    particle = XsdElementParticle(
                        owner_type_qname=type_qname,
                        element_qname=element_qname,
                        declared_type_qname=type_for_element,
                        compositor_path=_compositor_path(element, complex_type),
                        min_occurs=str(element.get("minOccurs") or "1"),
                        max_occurs=str(element.get("maxOccurs") or "1"),
                        source_schema=path.name,
                        source_line=int(element.sourceline or 0),
                        declaration_kind="ref" if is_ref else "name",
                        nillable=element.get("nillable") in {"true", "1"},
                        default=element.get("default"),
                        fixed=element.get("fixed"),
                    )
                    particles.append(particle)
                    all_particles.append(particle)

                attributes: list[XsdAttributeRule] = []
                for attribute in complex_type.xpath(".//xsd:attribute[@name or @ref]", namespaces=_XSD):
                    if _nearest_complex_type(attribute) is not complex_type:
                        continue
                    is_ref = attribute.get("ref") is not None
                    global_declaration: XsdGlobalAttributeDeclaration | None = None
                    if is_ref:
                        attribute_qname = _qname(attribute.get("ref"), attribute) or ""
                        namespace, local_name = split_clark(attribute_qname)
                        global_declaration = self.global_attributes.get(attribute_qname)
                    else:
                        namespace = (
                            target_namespace
                            if str(attribute.get("form") or attribute_form) == "qualified"
                            else ""
                        )
                        local_name = str(attribute.get("name"))
                    attribute_type = declared_type(path, attribute)
                    if attribute_type is None and global_declaration is not None:
                        attribute_type = global_declaration.type_qname
                    enum_values, exhaustive = self._enum_values(attribute_type)
                    rule = XsdAttributeRule(
                        owner_type_qname=type_qname,
                        namespace=namespace,
                        local_name=local_name,
                        type_qname=attribute_type,
                        use=str(attribute.get("use") or "optional"),
                        default=attribute.get("default") or (
                            global_declaration.default if global_declaration else None
                        ),
                        fixed=attribute.get("fixed") or (
                            global_declaration.fixed if global_declaration else None
                        ),
                        enum_values=enum_values,
                        enum_is_exhaustive=exhaustive,
                        declaration_kind="ref" if is_ref else "name",
                        source_schema=path.name,
                        source_line=int(attribute.sourceline or 0),
                    )
                    attributes.append(rule)
                    all_attributes.append(rule)

                wildcards: list[XsdElementWildcard] = []
                for wildcard in complex_type.xpath(".//xsd:any", namespaces=_XSD):
                    if _nearest_complex_type(wildcard) is not complex_type:
                        continue
                    item = XsdElementWildcard(
                        owner_type_qname=type_qname,
                        compositor_path=_compositor_path(wildcard, complex_type),
                        namespace_constraint=str(wildcard.get("namespace") or "##any"),
                        process_contents=str(wildcard.get("processContents") or "strict"),
                        min_occurs=str(wildcard.get("minOccurs") or "1"),
                        max_occurs=str(wildcard.get("maxOccurs") or "1"),
                        source_schema=path.name,
                        source_line=int(wildcard.sourceline or 0),
                    )
                    wildcards.append(item)
                    all_element_wildcards.append(item)

                any_attributes: list[XsdAnyAttributeRule] = []
                for wildcard in complex_type.xpath(".//xsd:anyAttribute", namespaces=_XSD):
                    if _nearest_complex_type(wildcard) is not complex_type:
                        continue
                    item = XsdAnyAttributeRule(
                        owner_type_qname=type_qname,
                        namespace_constraint=str(wildcard.get("namespace") or "##any"),
                        process_contents=str(wildcard.get("processContents") or "strict"),
                        source_schema=path.name,
                        source_line=int(wildcard.sourceline or 0),
                    )
                    any_attributes.append(item)
                    all_any_attributes.append(item)

                self.types[type_qname] = XsdComplexTypeDefinition(
                    qname=type_qname,
                    base_type_qname=base_type_qname,
                    derivation=derivation,
                    abstract=complex_type.get("abstract") in {"true", "1"},
                    anonymous=complex_type.get("name") is None,
                    mixed=complex_type.get("mixed") in {"true", "1"},
                    particles=tuple(particles),
                    attributes=tuple(attributes),
                    element_wildcards=tuple(wildcards),
                    any_attributes=tuple(any_attributes),
                    source_schema=path.name,
                    source_line=int(complex_type.sourceline or 0),
                )

        self.direct_particles = tuple(all_particles)
        self.direct_attributes = tuple(all_attributes)
        self.element_wildcards = tuple(all_element_wildcards)
        self.any_attributes = tuple(all_any_attributes)

    @lru_cache(maxsize=None)
    def _resolved_enum(
        self,
        type_qname: str,
        seen: frozenset[str] = frozenset(),
    ) -> tuple[tuple[str, ...], bool]:
        if type_qname in seen:
            return (), False
        skeleton = self._simple_type_skeletons.get(type_qname)
        if skeleton is None:
            return (), False
        _anonymous, variety, bases, direct_enums, _source_schema, _source_line = skeleton
        if direct_enums:
            return direct_enums, True
        next_seen = seen | {type_qname}
        resolved = [self._resolved_enum(base, next_seen) for base in bases]
        values = tuple(dict.fromkeys(value for items, _closed in resolved for value in items))
        if variety == "union":
            return values, bool(resolved) and all(closed for _items, closed in resolved)
        if variety == "restriction" and len(resolved) == 1:
            return values, resolved[0][1]
        return values, False

    def _enum_values(self, type_qname: str | None) -> tuple[tuple[str, ...], bool]:
        if not type_qname:
            return (), False
        definition = self.simple_types.get(type_qname)
        if definition is not None:
            return definition.enum_values, definition.enum_is_exhaustive
        return self._resolved_enum(type_qname)

    def substitution_chain(self, element_qname: str) -> tuple[str, ...]:
        values: list[str] = []
        seen: set[str] = set()
        current = element_qname
        while current in self.substitution_heads:
            head = self.substitution_heads[current]
            if head in seen:
                raise XsdRegistryDriftError(f"Substitution-group cycle at {head}")
            values.append(head)
            seen.add(head)
            current = head
        return tuple(values)

    @lru_cache(maxsize=None)
    def substitution_members(self, head_qname: str, *, transitive: bool = True) -> tuple[str, ...]:
        members = [
            qname
            for qname in self.substitution_heads
            if (
                head_qname in self.substitution_chain(qname)
                if transitive
                else self.substitution_heads[qname] == head_qname
            )
        ]
        return tuple(sorted(members))

    def _type_lineage(self, type_qname: str | None, *, content: bool = False) -> tuple[str, ...]:
        if not type_qname:
            return ()
        reverse: list[str] = []
        seen: set[str] = set()
        current_qname: str | None = type_qname
        while current_qname and current_qname in self.types:
            if current_qname in seen:
                raise XsdRegistryDriftError(f"Complex-type inheritance cycle at {current_qname}")
            seen.add(current_qname)
            definition = self.types[current_qname]
            reverse.append(current_qname)
            if content and definition.derivation == "restriction":
                break
            current_qname = definition.base_type_qname
        return tuple(reversed(reverse))

    def type_particles(self, type_qname: str | None) -> tuple[XsdElementParticle, ...]:
        return tuple(
            particle
            for current_qname in self._type_lineage(type_qname, content=True)
            for particle in self.types[current_qname].particles
        )

    def type_attributes(self, type_qname: str | None) -> tuple[XsdAttributeRule, ...]:
        values: dict[str, XsdAttributeRule] = {}
        for current_qname in self._type_lineage(type_qname):
            for rule in self.types[current_qname].attributes:
                if rule.use == "prohibited":
                    values.pop(rule.qname, None)
                else:
                    values[rule.qname] = rule
        return tuple(values[qname] for qname in sorted(values))

    def type_element_wildcards(self, type_qname: str | None) -> tuple[XsdElementWildcard, ...]:
        return tuple(
            wildcard
            for current_qname in self._type_lineage(type_qname, content=True)
            for wildcard in self.types[current_qname].element_wildcards
        )

    def type_any_attributes(self, type_qname: str | None) -> tuple[XsdAnyAttributeRule, ...]:
        return tuple(
            wildcard
            for current_qname in self._type_lineage(type_qname)
            for wildcard in self.types[current_qname].any_attributes
        )

    def element_type(self, element_qname: str) -> str | None:
        declaration = self.elements.get(element_qname)
        return declaration.type_qname if declaration else None

    def element_is_abstract(self, element_qname: str) -> bool:
        declaration = self.elements.get(element_qname)
        if declaration is None:
            return False
        definition = self.types.get(declaration.type_qname or "")
        return declaration.abstract or bool(definition and definition.abstract)

    @lru_cache(maxsize=None)
    def effective_element_placements(
        self,
        owner_type_qname: str | None,
    ) -> tuple[XsdEffectiveElementPlacement, ...]:
        if not owner_type_qname or owner_type_qname not in self.types:
            return ()
        placements: dict[tuple[str, str, tuple[str, ...]], XsdEffectiveElementPlacement] = {}
        for declaring_qname in self._type_lineage(owner_type_qname, content=True):
            inherited = declaring_qname != owner_type_qname
            for particle in self.types[declaring_qname].particles:
                candidates = (particle.element_qname,)
                if particle.declaration_kind == "ref":
                    candidates += self.substitution_members(particle.element_qname)
                for candidate_qname in candidates:
                    via_substitution = candidate_qname != particle.element_qname
                    declaration = self.elements.get(candidate_qname)
                    resolved_type = (
                        declaration.type_qname
                        if via_substitution and declaration is not None
                        else particle.declared_type_qname
                        or (declaration.type_qname if declaration is not None else None)
                    )
                    path = particle.compositor_path
                    if inherited:
                        path = (f"inherited[{declaring_qname}]",) + path
                    placement = XsdEffectiveElementPlacement(
                        owner_type_qname=owner_type_qname,
                        element_qname=candidate_qname,
                        declared_type_qname=resolved_type,
                        compositor_path=path,
                        declaring_owner_type_qname=declaring_qname,
                        particle_element_qname=particle.element_qname,
                        min_occurs=particle.min_occurs,
                        max_occurs=particle.max_occurs,
                        via_inheritance=inherited,
                        via_substitution=via_substitution,
                        abstract=(
                            self.element_is_abstract(candidate_qname)
                            if particle.declaration_kind == "ref" or via_substitution
                            else bool(
                                resolved_type in self.types and self.types[resolved_type].abstract
                            )
                        ),
                        source_schema=particle.source_schema,
                        source_line=particle.source_line,
                        particle=particle,
                    )
                    if placement.identity in placements:
                        previous = placements[placement.identity]
                        raise XsdRegistryDriftError(
                            "Duplicate effective element placement identity "
                            f"{placement.identity!r} at {previous.source_schema}:{previous.source_line} "
                            f"and {placement.source_schema}:{placement.source_line}"
                        )
                    placements[placement.identity] = placement
        return tuple(placements[key] for key in sorted(placements))

    @lru_cache(maxsize=None)
    def effective_attribute_placements(
        self,
        owner_type_qname: str | None,
    ) -> tuple[XsdEffectiveAttributePlacement, ...]:
        if not owner_type_qname or owner_type_qname not in self.types:
            return ()
        values: dict[str, XsdEffectiveAttributePlacement] = {}
        for declaring_qname in self._type_lineage(owner_type_qname):
            for rule in self.types[declaring_qname].attributes:
                if rule.use == "prohibited":
                    values.pop(rule.qname, None)
                    continue
                values[rule.qname] = XsdEffectiveAttributePlacement(
                    owner_type_qname=owner_type_qname,
                    attribute_qname=rule.qname,
                    declaring_owner_type_qname=declaring_qname,
                    via_inheritance=declaring_qname != owner_type_qname,
                    rule=rule,
                )
        return tuple(values[qname] for qname in sorted(values))

    def all_effective_element_placements(self) -> tuple[XsdEffectiveElementPlacement, ...]:
        return tuple(
            placement
            for type_qname in sorted(self.types)
            for placement in self.effective_element_placements(type_qname)
        )

    def all_effective_attribute_placements(self) -> tuple[XsdEffectiveAttributePlacement, ...]:
        return tuple(
            placement
            for type_qname in sorted(self.types)
            for placement in self.effective_attribute_placements(type_qname)
        )

    def resolve_child(
        self,
        *,
        parent_element_qname: str | None = None,
        parent_type_qname: str | None = None,
        child_element_qname: str,
    ) -> XsdResolvedChild | None:
        effective_parent_type = parent_type_qname or self.element_type(parent_element_qname or "")
        for placement in self.effective_element_placements(effective_parent_type):
            if placement.element_qname != child_element_qname:
                continue
            return XsdResolvedChild(
                element_qname=child_element_qname,
                type_qname=placement.declared_type_qname,
                particle=placement.particle,
                via_substitution=placement.via_substitution,
                abstract=placement.abstract,
                effective_placement=placement,
            )
        return None

    def element_attribute_rules(self, element_qname: str) -> tuple[XsdAttributeRule, ...]:
        return self.type_attributes(self.element_type(element_qname))

    def attribute_rule(
        self,
        *,
        element_qname: str | None = None,
        type_qname: str | None = None,
        namespace: str,
        local_name: str,
    ) -> XsdAttributeRule | None:
        effective_type = type_qname or self.element_type(element_qname or "")
        attribute_qname = clark(namespace, local_name)
        for placement in self.effective_attribute_placements(effective_type):
            if placement.attribute_qname == attribute_qname:
                return placement.rule
        return None

    @staticmethod
    def attribute_value_error(rule: XsdAttributeRule, value: str) -> str | None:
        if rule.fixed is not None and value != rule.fixed:
            return f"must equal the fixed XSD value {rule.fixed!r}"
        if rule.enum_is_exhaustive and value not in rule.enum_values:
            return "must be one of " + ", ".join(repr(item) for item in rule.enum_values)
        if rule.type_qname == clark(XSD_NS, "boolean") and value not in {"true", "false", "1", "0"}:
            return "must be an XML Schema boolean (true, false, 1, or 0)"
        return None

    @lru_cache(maxsize=None)
    def reachable_inventory(
        self,
        root_element_qname: str = clark(BPMN_MODEL_NS, "definitions"),
    ) -> XsdReachableInventory:
        root = self.elements.get(root_element_qname)
        if root is None:
            return XsdReachableInventory(root_element_qname, (), (), ())
        global_elements: set[str] = {root_element_qname}
        types: set[str] = set()
        expanded_types: set[str] = set()
        placement_identities: set[tuple[str, str, tuple[str, ...]]] = set()
        pending = [root.type_qname] if root.type_qname else []
        while pending:
            type_qname = pending.pop()
            if type_qname in expanded_types or type_qname not in self.types:
                continue
            expanded_types.add(type_qname)
            # Reachability of a derived complex type necessarily reaches its
            # complete base lineage.  Effective placements already expand
            # inherited content, but the registry's type inventory must also
            # retain those base identities (notably di:Diagram/Shape/Edge).
            types.update(self._type_lineage(type_qname))
            for placement in self.effective_element_placements(type_qname):
                placement_identities.add(placement.identity)
                if placement.particle.declaration_kind == "ref":
                    global_elements.add(placement.element_qname)
                if placement.declared_type_qname and placement.declared_type_qname not in expanded_types:
                    pending.append(placement.declared_type_qname)
        return XsdReachableInventory(
            root_element_qname=root_element_qname,
            global_element_qnames=tuple(sorted(global_elements)),
            type_qnames=tuple(sorted(types)),
            placement_identities=tuple(sorted(placement_identities)),
        )

    def reachable_global_elements(
        self,
        root_element_qname: str = clark(BPMN_MODEL_NS, "definitions"),
        *,
        concrete_only: bool = False,
    ) -> tuple[XsdElementDeclaration, ...]:
        qnames = self.reachable_inventory(root_element_qname).global_element_qnames
        return tuple(
            self.elements[qname]
            for qname in qnames
            if not concrete_only or not self.element_is_abstract(qname)
        )

    def inventory_counts(self) -> dict[str, int]:
        effective_elements = self.all_effective_element_placements()
        effective_attributes = self.all_effective_attribute_placements()
        reachable = self.reachable_inventory()
        return {
            "schema_documents": len(self.schemas),
            "schema_references": sum(len(item.references) for item in self.schemas.values()),
            "global_elements": len(self.elements),
            "global_attributes": len(self.global_attributes),
            "complex_types": len(self.types),
            "named_complex_types": sum(not item.anonymous for item in self.types.values()),
            "anonymous_complex_types": sum(item.anonymous for item in self.types.values()),
            "simple_types": len(self.simple_types),
            "named_simple_types": sum(not item.anonymous for item in self.simple_types.values()),
            "anonymous_simple_types": sum(item.anonymous for item in self.simple_types.values()),
            "closed_enum_simple_types": sum(item.enum_is_exhaustive for item in self.simple_types.values()),
            "direct_element_particles": len(self.direct_particles),
            "required_direct_element_particles": sum(item.required for item in self.direct_particles),
            "defaulted_direct_element_particles": sum(item.default is not None for item in self.direct_particles),
            "direct_attributes": len(self.direct_attributes),
            "required_direct_attributes": sum(item.required for item in self.direct_attributes),
            "defaulted_direct_attributes": sum(item.default is not None for item in self.direct_attributes),
            "fixed_direct_attributes": sum(item.fixed is not None for item in self.direct_attributes),
            "element_wildcards": len(self.element_wildcards),
            "any_attributes": len(self.any_attributes),
            "substitution_edges": len(self.substitution_heads),
            "effective_element_placements": len(effective_elements),
            "effective_substitution_placements": sum(item.via_substitution for item in effective_elements),
            "effective_inherited_element_placements": sum(item.via_inheritance for item in effective_elements),
            "effective_attribute_placements": len(effective_attributes),
            "effective_inherited_attribute_placements": sum(item.via_inheritance for item in effective_attributes),
            "reachable_global_elements": len(reachable.global_element_qnames),
            "reachable_complex_types": len(reachable.type_qnames),
            "reachable_element_placements": len(reachable.placement_identities),
        }

    def _inventory_payload(self) -> dict[str, object]:
        return {
            "format_version": REGISTRY_FORMAT_VERSION,
            "bundle_sha256": self.bundle_sha256,
            "schemas": [asdict(self.schemas[key]) for key in sorted(self.schemas)],
            "global_elements": [asdict(self.elements[key]) for key in sorted(self.elements)],
            "global_attributes": [
                asdict(self.global_attributes[key]) for key in sorted(self.global_attributes)
            ],
            "complex_types": [asdict(self.types[key]) for key in sorted(self.types)],
            "simple_types": [asdict(self.simple_types[key]) for key in sorted(self.simple_types)],
            "substitution_heads": [list(item) for item in sorted(self.substitution_heads.items())],
            "effective_element_placements": [
                asdict(item) for item in self.all_effective_element_placements()
            ],
            "effective_attribute_placements": [
                asdict(item) for item in self.all_effective_attribute_placements()
            ],
            "reachable_from_definitions": asdict(self.reachable_inventory()),
        }

    @cached_property
    def inventory_sha256(self) -> str:
        encoded = json.dumps(
            self._inventory_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def inventory_manifest(self) -> dict[str, object]:
        return {
            "standard": "BPMN 2.0.2",
            "registry_format_version": REGISTRY_FORMAT_VERSION,
            "schema_bundle_sha256": self.bundle_sha256,
            "inventory_sha256": self.inventory_sha256,
            "counts": self.inventory_counts(),
        }

    def assert_inventory_baseline(
        self,
        *,
        bundle_sha256: str,
        inventory_sha256: str,
        counts: dict[str, int],
    ) -> None:
        differences: list[str] = []
        if self.bundle_sha256 != bundle_sha256:
            differences.append(
                f"bundle_sha256 expected {bundle_sha256}, got {self.bundle_sha256}"
            )
        if self.inventory_sha256 != inventory_sha256:
            differences.append(
                f"inventory_sha256 expected {inventory_sha256}, got {self.inventory_sha256}"
            )
        actual_counts = self.inventory_counts()
        if actual_counts != counts:
            missing = sorted(set(counts) - set(actual_counts))
            extra = sorted(set(actual_counts) - set(counts))
            changed = {
                key: (counts[key], actual_counts[key])
                for key in sorted(set(counts) & set(actual_counts))
                if counts[key] != actual_counts[key]
            }
            differences.append(
                f"counts changed={changed!r}, missing={missing!r}, extra={extra!r}"
            )
        if differences:
            raise XsdRegistryDriftError("BPMN XSD registry drift: " + "; ".join(differences))


@lru_cache(maxsize=1)
def normative_xsd_registry() -> BpmnNormativeXsdRegistry:
    return BpmnNormativeXsdRegistry()


def qnames_for_namespace(namespace: str, local_names: Iterable[str]) -> tuple[str, ...]:
    return tuple(clark(namespace, item) for item in local_names)
