from __future__ import annotations

"""Exact XSD-context occurrence tracing for executable BPMN evidence runners.

An occurrence is not proof.  It only prevents a fixture that exercises one
family member or inherited context from claiming another row.  Stage runners
must still execute persistence, export/import, validation, and DI assertions.
"""

from dataclasses import asdict, dataclass
import hashlib
import json

from lxml import etree

from .capability_manifest import capability_manifest
from .xsd_registry import (
    BPMN_DI_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_NS,
    clark,
    normative_xsd_registry,
    split_clark,
)


XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


@dataclass(frozen=True, slots=True)
class CapabilityOccurrence:
    evidence_id: str
    row_kind: str
    xml_path: str
    facet: str
    token_sha256: str


@dataclass(frozen=True, slots=True)
class CapabilityOccurrenceTrace:
    source_sha256: str
    capability_manifest_sha256: str
    occurrences: tuple[CapabilityOccurrence, ...]
    unresolved_paths: tuple[str, ...]
    trace_sha256: str

    @property
    def evidence_ids(self) -> frozenset[str]:
        return frozenset(item.evidence_id for item in self.occurrences)

    def facets(self, evidence_id: str) -> frozenset[str]:
        return frozenset(
            item.facet for item in self.occurrences if item.evidence_id == evidence_id
        )

    def tokens(self, evidence_id: str) -> tuple[str, ...]:
        """Return the exact occurrence-token multiset for cross-artifact checks."""

        return tuple(sorted(
            item.token_sha256
            for item in self.occurrences
            if item.evidence_id == evidence_id
        ))


def _is_derived_type(candidate: str, declared: str) -> bool:
    registry = normative_xsd_registry()
    seen: set[str] = set()
    current: str | None = candidate
    while current and current in registry.types and current not in seen:
        if current == declared:
            return True
        seen.add(current)
        current = registry.types[current].base_type_qname
    return False


def _expanded_xsi_type(element: etree._Element, declared_type: str | None) -> str | None:
    value = element.get(clark(XSI_NS, "type"))
    if not value:
        return declared_type
    if ":" in value:
        prefix, local_name = value.split(":", 1)
        namespace = element.nsmap.get(prefix)
    else:
        local_name = value
        namespace = element.nsmap.get(None)
    if not namespace:
        return None
    candidate = clark(str(namespace), local_name)
    if candidate not in normative_xsd_registry().types:
        return None
    if declared_type and not _is_derived_type(candidate, declared_type):
        return None
    return candidate


def _child_path(parent_path: str, child: etree._Element) -> str:
    ordinal = 1 + sum(
        sibling.tag == child.tag for sibling in child.itersiblings(preceding=True)
    )
    return f"{parent_path}/{child.tag}[{ordinal}]"


def _sha256_json(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()


def _normalized_qname_value(element: etree._Element, value: str) -> str:
    if ":" not in value:
        return value
    prefix, local_name = value.split(":", 1)
    namespace = element.nsmap.get(prefix)
    return clark(str(namespace), local_name) if namespace else value


def _wildcard_namespace_allows(
    constraint: str,
    *,
    candidate_namespace: str,
    target_namespace: str,
) -> bool:
    tokens = constraint.split()
    if tokens == ["##any"]:
        return True
    if tokens == ["##other"]:
        return bool(candidate_namespace) and candidate_namespace != target_namespace
    allowed: set[str] = set()
    for token in tokens:
        if token == "##targetNamespace":
            allowed.add(target_namespace)
        elif token == "##local":
            allowed.add("")
        elif not token.startswith("##"):
            allowed.add(token)
    return candidate_namespace in allowed


def _element_token(element: etree._Element) -> str:
    """Hash a namespace-normalized XML subtree, excluding indentation tails."""

    def payload(item: etree._Element) -> object:
        attributes = []
        for name, value in sorted(item.attrib.items()):
            normalized = (
                _normalized_qname_value(item, value)
                if name == clark(XSI_NS, "type") else value
            )
            attributes.append((name, normalized))
        return {
            "tag": item.tag,
            "attributes": attributes,
            "text": (item.text or "").strip(),
            "children": [payload(child) for child in item if isinstance(child.tag, str)],
        }

    return _sha256_json(payload(element))


def _point_coordinate_occurrence(
    element: etree._Element,
    attribute_qname: str,
) -> tuple[str, str] | None:
    """Bind dc:Point coordinates to their actual edge and waypoint ordinal.

    ``dc:Point`` has a separate, unreachable global declaration, while the
    operational Process Modeling context is ``BPMNEdge/di:waypoint``.  A bare
    coordinate value therefore cannot identify the exact addressable token:
    the owning semantic edge reference and the waypoint's same-name ordinal
    are part of its identity.
    """

    if (
        element.tag != clark(OMG_DI_NS, "waypoint")
        or attribute_qname not in {"x", "y"}
    ):
        return None
    parent = element.getparent()
    if parent is None or parent.tag != clark(BPMN_DI_NS, "BPMNEdge"):
        return None
    owner_semantic_key = parent.get("bpmnElement")
    if not owner_semantic_key:
        return None
    ordinal = 1 + sum(
        sibling.tag == element.tag
        for sibling in element.itersiblings(preceding=True)
    )
    return (
        "attribute_present_in_bpmn_edge_owner_and_waypoint_ordinal_context",
        _sha256_json({
            "attribute": attribute_qname,
            "value": element.attrib[attribute_qname],
            "bpmn_edge_semantic_key": _normalized_qname_value(
                parent,
                owner_semantic_key,
            ),
            "waypoint_ordinal": ordinal,
        }),
    )


def trace_bpmn_capability_occurrences(xml: str | bytes) -> CapabilityOccurrenceTrace:
    """Resolve actual XML tokens to exact global/placement/attribute rows."""

    raw = xml.encode() if isinstance(xml, str) else bytes(xml)
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
        huge_tree=False,
    )
    root = etree.fromstring(raw, parser)
    xsd = normative_xsd_registry()
    manifest = capability_manifest()
    globals_by_qname = {
        item.element_qname: item.evidence.evidence_id
        for item in manifest.global_elements
    }
    placements_by_identity = {
        (item.element_qname, item.owner_type_qname, item.compositor_path): item
        for item in manifest.element_placements
    }
    attributes_by_identity = {
        (item.owner_type_qname, item.attribute_qname): item.evidence.evidence_id
        for item in manifest.attribute_placements
    }
    attribute_wildcards_by_owner = {
        item.owner_type_qname: item
        for item in manifest.wildcards
        if item.kind == "attribute"
    }
    compositor_by_branch = {
        branch.branch_id: item.evidence.evidence_id
        for item in manifest.compositors
        for branch in item.branches
    }
    occurrences: list[CapabilityOccurrence] = []
    unresolved: list[str] = []

    def add(
        evidence_id: str,
        row_kind: str,
        path: str,
        facet: str,
        token_sha256: str,
    ) -> None:
        occurrences.append(CapabilityOccurrence(
            evidence_id, row_kind, path, facet, token_sha256,
        ))

    root_declaration = xsd.elements.get(root.tag)
    root_path = f"/{root.tag}[1]"
    if root_declaration is None:
        unresolved.append(root_path)
        root_type = None
    else:
        if root.tag in globals_by_qname:
            add(
                globals_by_qname[root.tag], "global_element", root_path,
                "element_present", _sha256_json({"tag": root.tag}),
            )
        root_type = _expanded_xsi_type(root, root_declaration.type_qname)
        if root_type is None:
            unresolved.append(f"{root_path}/@xsi:type")

    def visit(element: etree._Element, element_type: str | None, path: str) -> None:
        if element_type:
            for attribute_qname in element.attrib:
                if attribute_qname == clark(XSI_NS, "type"):
                    continue
                evidence_id = attributes_by_identity.get((element_type, attribute_qname))
                if evidence_id:
                    point_coordinate = (
                        _point_coordinate_occurrence(element, attribute_qname)
                        if element_type == clark(OMG_DC_NS, "Point")
                        else None
                    )
                    if (
                        element_type == clark(OMG_DC_NS, "Point")
                        and attribute_qname in {"x", "y"}
                        and point_coordinate is None
                    ):
                        unresolved.append(f"{path}/@{attribute_qname}")
                        continue
                    facet, token_sha256 = point_coordinate or (
                        "attribute_present",
                        _sha256_json({"value": element.attrib[attribute_qname]}),
                    )
                    add(
                        evidence_id,
                        "attribute_placement",
                        f"{path}/@{attribute_qname}",
                        facet,
                        token_sha256,
                    )
                elif (
                    wildcard := attribute_wildcards_by_owner.get(element_type)
                ) is not None and _wildcard_namespace_allows(
                    wildcard.namespace_constraint,
                    candidate_namespace=split_clark(attribute_qname)[0],
                    target_namespace=split_clark(element_type)[0],
                ):
                    add(
                        wildcard.evidence.evidence_id,
                        "wildcard",
                        f"{path}/@{attribute_qname}",
                        "wildcard_attribute_present_in_exact_owner_context",
                        _sha256_json({
                            "name": attribute_qname,
                            "value": element.attrib[attribute_qname],
                        }),
                    )
                elif attribute_qname.startswith("{" + XSD_NS + "}"):
                    unresolved.append(f"{path}/@{attribute_qname}")
        for child in element:
            if not isinstance(child.tag, str):
                continue
            child_path = _child_path(path, child)
            resolved = xsd.resolve_child(
                parent_element_qname=element.tag,
                parent_type_qname=element_type,
                child_element_qname=child.tag,
            )
            if resolved is None or resolved.effective_placement is None:
                # Foreign extension content is deliberately not inferred into
                # a pinned wildcard row by this first native runner.
                if child.tag in xsd.elements or child.tag.startswith("{http://www.omg.org/"):
                    unresolved.append(child_path)
                continue
            placement = resolved.effective_placement
            capability = placements_by_identity.get(placement.identity)
            if capability is None:
                unresolved.append(child_path)
                continue
            add(
                capability.evidence.evidence_id,
                "element_placement",
                child_path,
                "element_present_in_exact_owner_context",
                _sha256_json({"tag": child.tag}),
            )
            if placement.particle.declaration_kind == "ref" and child.tag in globals_by_qname:
                add(
                    globals_by_qname[child.tag], "global_element", child_path,
                    "element_present", _sha256_json({"tag": child.tag}),
                )
            for branch_id in (
                *capability.ordered_sequence_positions,
                *capability.exclusive_choice_branches,
            ):
                compositor_id = compositor_by_branch[branch_id]
                add(
                    compositor_id, "compositor", child_path,
                    f"branch_exercised:{branch_id}", _element_token(child),
                )
            child_type = _expanded_xsi_type(child, resolved.type_qname)
            if child_type is None:
                unresolved.append(f"{child_path}/@xsi:type")
                continue
            visit(child, child_type, child_path)

    visit(root, root_type, root_path)
    unique = tuple(sorted(
        set(occurrences),
        key=lambda item: (
            item.evidence_id, item.facet, item.xml_path, item.token_sha256,
        ),
    ))
    payload = {
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "capability_manifest_sha256": manifest.manifest_sha256,
        "occurrences": [asdict(item) for item in unique],
        "unresolved_paths": sorted(set(unresolved)),
    }
    trace_sha256 = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    return CapabilityOccurrenceTrace(
        source_sha256=payload["source_sha256"],
        capability_manifest_sha256=manifest.manifest_sha256,
        occurrences=unique,
        unresolved_paths=tuple(sorted(set(unresolved))),
        trace_sha256=trace_sha256,
    )
