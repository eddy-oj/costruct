from __future__ import annotations

"""Explicit BPMN 2.0.2 capability and evidence manifest.

This is deliberately separate from the normative XSD inventory.  A construct
being legal in the OMG schemas does not mean Costruct can author, address,
persist, import, export, validate, and render it.  Every schema-derived global
element, effective element placement, effective attribute placement, and
effective wildcard is classified here without a catch-all fallback.
"""

from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from typing import Literal

from lxml import etree

from .xsd_validation import SCHEMA_DIRECTORY
from .xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_FILES,
    XSD_NS,
    BpmnNormativeXsdRegistry,
    XsdAnyAttributeRule,
    XsdElementWildcard,
    clark,
    normative_xsd_registry,
    split_clark,
)


EXPECTED_SCHEMA_BUNDLE_SHA256 = (
    "69ad0e70b82a2ae1481ccb4b8448834bc9be43c4ec3c62fb09d48538864e0a87"
)
EXPECTED_XSD_INVENTORY_SHA256 = (
    "aaaf7217fffd85ee020d776dca9d13cdbcf874d27345252e5d16ed5ccd0911a7"
)
EXPECTED_CAPABILITY_MANIFEST_SHA256 = (
    "f79f406e995b91436f71bb08928a88e680dc5fbc4f77b51f1ea82f38e34f5b86"
)
CAPABILITY_MANIFEST_FORMAT_VERSION = 1

CapabilityClass = Literal[
    "native_visual",
    "lossless_semantic_only",
    "infrastructure",
    "excluded_choreography",
    "excluded_execution",
]
Addressability = Literal[
    "semantic_key",
    "owner_semantic_key_and_ordinal",
    "normative_occurrence_key",
    "generated_without_semantic_anchor",
    "schema_only",
    "infrastructure_only",
    "excluded",
]
EvidenceState = Literal["proven", "missing", "not_applicable"]


# These sets are reviewed declarations, not inference hints.  The manifest
# builder proves their exact union against all QNames in the pinned registry
# and raises on missing or stale entries.
NATIVE_VISUAL_MODEL_ELEMENTS = frozenset({
    "adHocSubProcess", "association", "boundaryEvent", "businessRuleTask",
    "callActivity", "callConversation", "complexGateway", "conversation",
    "conversationLink", "dataInput", "dataInputAssociation", "dataObjectReference",
    "dataOutput", "dataOutputAssociation", "dataStoreReference", "endEvent",
    "eventBasedGateway", "exclusiveGateway", "group", "inclusiveGateway",
    "intermediateCatchEvent", "intermediateThrowEvent", "lane", "manualTask",
    "messageFlow", "parallelGateway", "participant", "process", "receiveTask",
    "scriptTask", "sendTask", "sequenceFlow", "serviceTask", "startEvent",
    "subConversation", "subProcess", "task", "textAnnotation", "transaction", "userTask",
})

INFRASTRUCTURE_MODEL_ELEMENTS = frozenset({
    "activity", "artifact", "baseElement", "baseElementWithMixedContent",
    "callableElement", "catchEvent", "conditionExpression", "conversationNode",
    "childLaneSet", "dataAssociation", "definitions", "documentation", "event",
    "eventDefinition", "eventDefinitionRef", "expression",
    "extension", "extensionElements", "flowElement", "flowNode", "flowNodeRef",
    "gateway", "incoming", "laneSet", "loopCharacteristics", "messageFlowRef", "outgoing", "participantRef",
    "resourceRef", "rootElement", "sourceRef", "targetRef", "throwEvent",
    "dataInputRefs", "dataOutputRefs",
})

EXCLUDED_CHOREOGRAPHY_MODEL_ELEMENTS = frozenset({
    "callChoreography", "choreography", "choreographyActivity", "choreographyRef", "choreographyTask",
    "globalChoreographyTask", "subChoreography",
})

LOSSLESS_SEMANTIC_MODEL_ELEMENTS = frozenset({
    "activationCondition", "assignment", "auditing", "categoryValueRef",
    "cancelEventDefinition", "category", "categoryValue", "collaboration",
    "compensateEventDefinition", "conditionalEventDefinition", "correlationKey",
    "completionCondition", "complexBehaviorDefinition", "condition",
    "conversationAssociation", "correlationProperty", "correlationPropertyBinding",
    "correlationPropertyRef", "correlationPropertyRetrievalExpression",
    "correlationSubscription", "dataObject", "dataPath", "dataState", "dataStore",
    "endPoint", "endPointRef", "error", "errorEventDefinition", "errorRef", "escalation",
    "escalationEventDefinition", "formalExpression", "from", "globalBusinessRuleTask",
    "globalConversation", "globalManualTask", "globalScriptTask", "globalTask",
    "globalUserTask", "implicitThrowEvent", "import", "inMessageRef",
    "humanPerformer", "innerParticipantRef", "inputDataItem", "inputSet", "inputSetRefs",
    "interface", "interfaceRef", "ioBinding", "ioSpecification", "itemDefinition",
    "linkEventDefinition", "loopCardinality", "loopCondition",
    "loopDataInputRef", "loopDataOutputRef", "messageFlowAssociation", "messagePath",
    "message", "messageEventDefinition", "monitoring", "multiInstanceLoopCharacteristics",
    "operation", "operationRef", "optionalInputRefs",
    "optionalOutputRefs", "outMessageRef", "outerParticipantRef", "outputDataItem",
    "outputSet", "outputSetRefs", "participantAssociation", "participantMultiplicity",
    "partitionElement", "partnerEntity", "partnerRole", "performer", "potentialOwner",
    "property", "relationship", "rendering", "resource", "resourceAssignmentExpression", "resourceParameter",
    "resourceParameterBinding", "resourceRole", "script", "source",
    "signal", "signalEventDefinition", "standardLoopCharacteristics", "supportedInterfaceRef",
    "supports", "target", "terminateEventDefinition", "text", "timeCycle", "timeDate",
    "timeDuration", "timerEventDefinition", "to", "transformation", "whileExecutingInputRefs",
    "whileExecutingOutputRefs",
})

NATIVE_VISUAL_NON_MODEL_ELEMENTS = frozenset({
    clark(BPMN_DI_NS, "BPMNDiagram"),
    clark(BPMN_DI_NS, "BPMNEdge"),
    clark(BPMN_DI_NS, "BPMNLabel"),
    clark(BPMN_DI_NS, "BPMNLabelStyle"),
    clark(BPMN_DI_NS, "BPMNPlane"),
    clark(BPMN_DI_NS, "BPMNShape"),
    clark(OMG_DC_NS, "Bounds"),
    clark(OMG_DC_NS, "Font"),
    clark(OMG_DC_NS, "Point"),
    clark(OMG_DI_NS, "waypoint"),
})

INFRASTRUCTURE_NON_MODEL_ELEMENTS = frozenset({
    clark(OMG_DI_NS, "Diagram"),
    clark(OMG_DI_NS, "DiagramElement"),
    clark(OMG_DI_NS, "Edge"),
    clark(OMG_DI_NS, "Label"),
    clark(OMG_DI_NS, "LabeledEdge"),
    clark(OMG_DI_NS, "LabeledShape"),
    clark(OMG_DI_NS, "Node"),
    clark(OMG_DI_NS, "Plane"),
    clark(OMG_DI_NS, "Shape"),
    clark(OMG_DI_NS, "Style"),
    clark(OMG_DI_NS, "extension"),
})

# These XML elements are currently generated as implementation details or
# excluded from the semantic-key resolver.  Calling them "native" must never
# imply that a user or binding can address them independently.
GENERATED_WITHOUT_SEMANTIC_ANCHOR = frozenset({
    "BPMNDiagram", "BPMNEdge", "BPMNLabel", "BPMNLabelStyle", "BPMNPlane",
    "BPMNShape", "Bounds", "Font", "waypoint",
    "cancelEventDefinition", "category", "categoryValue", "childLaneSet",
    "collaboration", "compensateEventDefinition", "conditionalEventDefinition",
    "correlationKey", "dataInput", "dataObject", "dataOutput", "dataStore", "error",
    "errorEventDefinition", "escalation", "escalationEventDefinition", "inputSet",
    "ioSpecification", "laneSet", "linkEventDefinition", "messageEventDefinition",
    "multiInstanceLoopCharacteristics", "outputSet", "signal", "signalEventDefinition",
    "standardLoopCharacteristics", "terminateEventDefinition", "timerEventDefinition", "event",
})

SEMANTIC_KEY_MODEL_ELEMENTS = frozenset({
    "adHocSubProcess", "association", "boundaryEvent", "businessRuleTask",
    "callActivity", "callConversation", "complexGateway", "conversation",
    "conversationLink", "dataInputAssociation", "dataObjectReference",
    "dataOutputAssociation", "dataStoreReference", "endEvent", "eventBasedGateway",
    "exclusiveGateway", "group", "humanPerformer", "inclusiveGateway",
    "intermediateCatchEvent", "intermediateThrowEvent", "lane", "manualTask", "message",
    "messageFlow", "parallelGateway", "participant", "performer", "potentialOwner",
    "process", "receiveTask", "resource", "scriptTask", "sendTask", "sequenceFlow",
    "serviceTask", "startEvent", "subConversation", "subProcess", "task",
    "textAnnotation", "transaction", "userTask",
})


@dataclass(frozen=True, slots=True)
class CapabilityEvidence:
    evidence_id: str
    addressability: Addressability
    author: EvidenceState
    persist: EvidenceState
    export: EvidenceState
    import_: EvidenceState
    validate: EvidenceState
    di: EvidenceState
    complete: bool
    gap: str


@dataclass(frozen=True, slots=True)
class GlobalElementCapability:
    element_qname: str
    declared_type_qname: str | None
    abstract: bool
    substitution_head_qname: str | None
    classification: CapabilityClass
    evidence: CapabilityEvidence
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class ElementPlacementCapability:
    owner_type_qname: str
    element_qname: str
    declared_type_qname: str | None
    declaring_owner_type_qname: str
    particle_element_qname: str
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    contextual_min_occurs: str
    contextual_max_occurs: str
    context_required: bool
    ordered_sequence_positions: tuple[str, ...]
    exclusive_choice_branches: tuple[str, ...]
    nillable: bool
    default: str | None
    fixed: str | None
    via_inheritance: bool
    via_substitution: bool
    abstract: bool
    classification: CapabilityClass
    evidence: CapabilityEvidence
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class AttributePlacementCapability:
    owner_type_qname: str
    attribute_qname: str
    declared_type_qname: str | None
    declaring_owner_type_qname: str
    use: str
    default: str | None
    fixed: str | None
    enum_values: tuple[str, ...]
    enum_is_exhaustive: bool
    via_inheritance: bool
    declaration_kind: str
    classification: CapabilityClass
    evidence: CapabilityEvidence
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class WildcardCapability:
    owner_type_qname: str
    declaring_owner_type_qname: str
    kind: Literal["element", "attribute"]
    compositor_path: tuple[str, ...]
    namespace_constraint: str
    process_contents: str
    min_occurs: str | None
    max_occurs: str | None
    via_inheritance: bool
    classification: CapabilityClass
    evidence: CapabilityEvidence
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class CompositorBranch:
    branch_id: str
    position: int
    particle_kind: str
    particle_name: str | None
    source_line: int


@dataclass(frozen=True, slots=True)
class CompositorCapability:
    compositor_id: str
    owner_type_qname: str
    declaring_owner_type_qname: str
    kind: Literal["sequence", "choice", "all"]
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    semantics: Literal["ordered", "exclusive", "unordered"]
    branches: tuple[CompositorBranch, ...]
    via_inheritance: bool
    classification: CapabilityClass
    evidence: CapabilityEvidence
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class BpmnCapabilityManifest:
    standard: str
    format_version: int
    schema_bundle_sha256: str
    xsd_inventory_sha256: str
    manifest_sha256: str
    global_elements: tuple[GlobalElementCapability, ...]
    element_placements: tuple[ElementPlacementCapability, ...]
    attribute_placements: tuple[AttributePlacementCapability, ...]
    compositors: tuple[CompositorCapability, ...]
    wildcards: tuple[WildcardCapability, ...]
    conformance_ready: bool
    gap_evidence_ids: tuple[str, ...]

    def counts(self) -> dict[str, int]:
        rows = (
            *self.global_elements,
            *self.element_placements,
            *self.attribute_placements,
            *self.compositors,
            *self.wildcards,
        )
        return {
            "global_elements": len(self.global_elements),
            "effective_element_placements": len(self.element_placements),
            "effective_attribute_placements": len(self.attribute_placements),
            "effective_compositors": len(self.compositors),
            "effective_wildcards": len(self.wildcards),
            "classified_rows": len(rows),
            "complete_evidence_rows": sum(item.evidence.complete for item in rows),
            "missing_evidence_rows": sum(not item.evidence.complete for item in rows),
        }


def _classification_for_element_qname(qname: str) -> CapabilityClass:
    namespace, local_name = split_clark(qname)
    if namespace == BPMN_MODEL_NS:
        matches: list[CapabilityClass] = []
        if local_name in NATIVE_VISUAL_MODEL_ELEMENTS:
            matches.append("native_visual")
        if local_name in LOSSLESS_SEMANTIC_MODEL_ELEMENTS:
            matches.append("lossless_semantic_only")
        if local_name in INFRASTRUCTURE_MODEL_ELEMENTS:
            matches.append("infrastructure")
        if local_name in EXCLUDED_CHOREOGRAPHY_MODEL_ELEMENTS:
            matches.append("excluded_choreography")
        if len(matches) != 1:
            raise AssertionError(
                f"BPMN element classification must be explicit and unique for {qname!r}; got {matches!r}"
            )
        return matches[0]
    if qname in NATIVE_VISUAL_NON_MODEL_ELEMENTS:
        return "native_visual"
    if qname in INFRASTRUCTURE_NON_MODEL_ELEMENTS:
        return "infrastructure"
    raise AssertionError(f"No explicit BPMN/DD element classification for {qname!r}")


def _type_classifications(
    registry: BpmnNormativeXsdRegistry,
) -> dict[str, CapabilityClass]:
    values: dict[str, CapabilityClass] = {}
    for declaration in registry.elements.values():
        if declaration.type_qname is None:
            continue
        classification = _classification_for_element_qname(declaration.qname)
        previous = values.get(declaration.type_qname)
        if previous is not None and previous != classification:
            raise AssertionError(
                f"Conflicting BPMN type classifications for {declaration.type_qname}: "
                f"{previous!r} and {classification!r}"
            )
        values[declaration.type_qname] = classification
    # The only anonymous type in the official bundle is DI extension content.
    anonymous = [item.qname for item in registry.types.values() if item.anonymous]
    if len(anonymous) != 1:
        raise AssertionError(f"Expected one reviewed anonymous DI type, got {anonymous!r}")
    values[anonymous[0]] = "infrastructure"
    missing = sorted(set(registry.types) - set(values))
    extra = sorted(set(values) - set(registry.types))
    if missing or extra:
        raise AssertionError(
            f"BPMN type classification drift; missing={missing!r}, extra={extra!r}"
        )
    return values


def _type_anchor_qname(
    registry: BpmnNormativeXsdRegistry,
    type_qname: str,
) -> str | None:
    candidates = [
        item
        for item in registry.elements.values()
        if item.type_qname == type_qname
    ]
    candidates.sort(key=lambda item: (item.abstract, item.qname))
    return candidates[0].qname if candidates else None


def _evidence_id(kind: str, identity: tuple[object, ...]) -> str:
    encoded = json.dumps([kind, *identity], sort_keys=True, separators=(",", ":")).encode()
    return "bpmn-2.0.2-capability-" + hashlib.sha256(encoded).hexdigest()[:20]


def _evidence(
    *,
    kind: str,
    identity: tuple[object, ...],
    classification: CapabilityClass,
    element_qname: str | None = None,
    requires_di: bool | None = None,
    addressability_override: Addressability | None = None,
) -> CapabilityEvidence:
    local_name = split_clark(element_qname)[1] if element_qname else None
    if requires_di is None:
        requires_di = classification == "native_visual"
    if addressability_override not in {
        None,
        "owner_semantic_key_and_ordinal",
        "normative_occurrence_key",
    }:
        raise AssertionError(
            f"Unsupported addressability override {addressability_override!r}"
        )
    if addressability_override is not None and classification in {
        "excluded_choreography", "excluded_execution", "infrastructure",
    }:
        raise AssertionError(
            f"Addressability override {addressability_override!r} is invalid for "
            f"classification {classification!r}"
        )
    if classification in {"excluded_choreography", "excluded_execution"}:
        addressability: Addressability = "excluded"
        gap = "Outside the declared Process Modeling target or explicitly excluded execution behavior."
        di: EvidenceState = "not_applicable"
    elif classification == "infrastructure":
        addressability = "infrastructure_only"
        gap = "Schema infrastructure is not an independently addressable user construct."
        di = "not_applicable"
    elif addressability_override == "owner_semantic_key_and_ordinal":
        addressability = addressability_override
        gap = (
            "The waypoint coordinate is addressable through its containing BPMNEdge "
            "semantic key and waypoint ordinal, but its complete six-stage evidence "
            "record is missing."
        )
        di = "missing" if requires_di else "not_applicable"
    elif addressability_override == "normative_occurrence_key":
        addressability = addressability_override
        gap = (
            "The exact owner/particle occurrence is addressable through the "
            "public checksum-bound normative graph contract, but its complete "
            "stage evidence record is missing."
        )
        di = "missing" if requires_di else "not_applicable"
    elif local_name in GENERATED_WITHOUT_SEMANTIC_ANCHOR:
        addressability = "generated_without_semantic_anchor"
        gap = "Generated XML/DI has no independent semantic key and binding anchor."
        di = "missing" if requires_di else "not_applicable"
    elif local_name in SEMANTIC_KEY_MODEL_ELEMENTS:
        addressability = "semantic_key"
        gap = "A stable key exists, but a complete six-stage evidence record is not registered for this exact XSD context."
        di = "missing" if requires_di else "not_applicable"
    else:
        addressability = "schema_only"
        gap = "The schema row is inventoried but only semantic pass-through/schema support is currently evidenced."
        di = "not_applicable"

    # Evidence is fail-closed at row granularity.  Existing feature tests may
    # prove individual examples, but no row is complete until one stable
    # evidence bundle covers author, persist, export, import, validation, and
    # (where visual) DI for this exact effective context.
    return CapabilityEvidence(
        evidence_id=_evidence_id(kind, identity),
        addressability=addressability,
        author="missing",
        persist="missing",
        export="missing",
        import_="missing",
        validate="missing",
        di=di,
        complete=False,
        gap=gap,
    )


def _lineage(
    registry: BpmnNormativeXsdRegistry,
    owner_type_qname: str,
    *,
    content: bool,
) -> tuple[str, ...]:
    reverse: list[str] = []
    seen: set[str] = set()
    current: str | None = owner_type_qname
    while current and current in registry.types:
        if current in seen:
            raise AssertionError(f"Complex-type inheritance cycle at {current}")
        seen.add(current)
        definition = registry.types[current]
        reverse.append(current)
        if content and definition.derivation == "restriction":
            break
        current = definition.base_type_qname
    return tuple(reversed(reverse))


@dataclass(frozen=True, slots=True)
class _DirectCompositor:
    declaring_owner_type_qname: str
    kind: Literal["sequence", "choice", "all"]
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    branches: tuple[CompositorBranch, ...]
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class _DirectParticleContext:
    compositor_paths: tuple[tuple[str, ...], ...]
    compositor_kinds: tuple[str, ...]
    compositor_min_occurs: tuple[str, ...]
    compositor_max_occurs: tuple[str, ...]
    branch_positions: tuple[int, ...]
    branch_counts: tuple[int, ...]


def _xsd_sibling_ordinal(node: etree._Element) -> int:
    return 1 + sum(
        sibling.tag == node.tag
        for sibling in node.itersiblings(preceding=True)
    )


def _nearest_xsd_complex_type(node: etree._Element) -> etree._Element | None:
    cursor = node.getparent()
    while cursor is not None:
        if cursor.tag == clark(XSD_NS, "complexType"):
            return cursor
        cursor = cursor.getparent()
    return None


def _xsd_compositor_path(
    node: etree._Element,
    owner: etree._Element,
) -> tuple[str, ...]:
    values: list[str] = []
    cursor: etree._Element | None = node
    while cursor is not None and cursor is not owner:
        local_name = etree.QName(cursor).localname
        if local_name in {"sequence", "choice", "all"}:
            values.append(f"{local_name}[{_xsd_sibling_ordinal(cursor)}]")
        cursor = cursor.getparent()
    return tuple(reversed(values))


def _particle_children(compositor: etree._Element) -> tuple[etree._Element, ...]:
    particle_names = {"element", "any", "sequence", "choice", "all", "group"}
    return tuple(
        item
        for item in compositor
        if isinstance(item.tag, str) and etree.QName(item).localname in particle_names
    )


def _choice_or_sequence_branch_position(
    compositor: etree._Element,
    descendant: etree._Element,
) -> int:
    cursor = descendant
    while cursor.getparent() is not compositor:
        parent = cursor.getparent()
        if parent is None:
            raise AssertionError("XSD particle is not contained by its compositor")
        cursor = parent
    children = _particle_children(compositor)
    return children.index(cursor) + 1


@lru_cache(maxsize=1)
def _direct_particle_inventory() -> tuple[
    tuple[_DirectCompositor, ...],
    dict[tuple[str, int, str], _DirectParticleContext],
]:
    """Parse compositor/branch context from all five pinned official XSDs."""

    registry = normative_xsd_registry()
    owner_by_source = {
        (item.source_schema, item.source_line): item.qname
        for item in registry.types.values()
    }
    compositors: list[_DirectCompositor] = []
    contexts: dict[tuple[str, int, str], _DirectParticleContext] = {}
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
        huge_tree=False,
    )
    for filename in XSD_FILES:
        root = etree.parse(str(SCHEMA_DIRECTORY / filename), parser).getroot()
        for compositor in root.xpath(
            ".//xsd:sequence | .//xsd:choice | .//xsd:all",
            namespaces={"xsd": XSD_NS},
        ):
            owner = _nearest_xsd_complex_type(compositor)
            if owner is None:
                continue
            owner_qname = owner_by_source[(filename, int(owner.sourceline or 0))]
            kind = etree.QName(compositor).localname
            path = _xsd_compositor_path(compositor, owner)
            compositor_seed = (owner_qname, path, filename, int(compositor.sourceline or 0))
            compositor_id = _evidence_id("compositor", compositor_seed)
            branches = tuple(
                CompositorBranch(
                    branch_id=f"{compositor_id}:branch:{position}",
                    position=position,
                    particle_kind=etree.QName(child).localname,
                    particle_name=(
                        str(child.get("name") or child.get("ref"))
                        if child.get("name") or child.get("ref")
                        else None
                    ),
                    source_line=int(child.sourceline or 0),
                )
                for position, child in enumerate(_particle_children(compositor), start=1)
            )
            compositors.append(_DirectCompositor(
                declaring_owner_type_qname=owner_qname,
                kind=kind,  # type: ignore[arg-type]
                compositor_path=path,
                min_occurs=str(compositor.get("minOccurs") or "1"),
                max_occurs=str(compositor.get("maxOccurs") or "1"),
                branches=branches,
                source_schema=filename,
                source_line=int(compositor.sourceline or 0),
            ))

        for particle in root.xpath(
            ".//xsd:element[@name or @ref] | .//xsd:any",
            namespaces={"xsd": XSD_NS},
        ):
            owner = _nearest_xsd_complex_type(particle)
            if owner is None:
                continue
            owner_qname = owner_by_source[(filename, int(owner.sourceline or 0))]
            ancestors: list[etree._Element] = []
            cursor = particle.getparent()
            while cursor is not None and cursor is not owner:
                if etree.QName(cursor).localname in {"sequence", "choice", "all"}:
                    ancestors.append(cursor)
                cursor = cursor.getparent()
            ancestors.reverse()
            contexts[(filename, int(particle.sourceline or 0), owner_qname)] = (
                _DirectParticleContext(
                    compositor_paths=tuple(_xsd_compositor_path(item, owner) for item in ancestors),
                    compositor_kinds=tuple(etree.QName(item).localname for item in ancestors),
                    compositor_min_occurs=tuple(str(item.get("minOccurs") or "1") for item in ancestors),
                    compositor_max_occurs=tuple(str(item.get("maxOccurs") or "1") for item in ancestors),
                    branch_positions=tuple(
                        _choice_or_sequence_branch_position(item, particle)
                        for item in ancestors
                    ),
                    branch_counts=tuple(len(_particle_children(item)) for item in ancestors),
                )
            )
    return tuple(compositors), contexts


def _multiply_occurs(values: tuple[str, ...]) -> str:
    if "unbounded" in values:
        return "unbounded"
    total = 1
    for value in values:
        total *= int(value)
    return str(total)


def _effective_compositors(
    registry: BpmnNormativeXsdRegistry,
    type_classes: dict[str, CapabilityClass],
) -> tuple[CompositorCapability, ...]:
    direct, _contexts = _direct_particle_inventory()
    by_owner: dict[str, list[_DirectCompositor]] = {}
    for item in direct:
        by_owner.setdefault(item.declaring_owner_type_qname, []).append(item)
    values: list[CompositorCapability] = []
    for owner_type_qname in sorted(registry.types):
        for declaring_owner in _lineage(registry, owner_type_qname, content=True):
            for item in by_owner.get(declaring_owner, []):
                effective_path = item.compositor_path
                if declaring_owner != owner_type_qname:
                    effective_path = (f"inherited[{declaring_owner}]",) + effective_path
                identity = (owner_type_qname, declaring_owner, effective_path)
                compositor_id = _evidence_id("effective_compositor", identity)
                classification = type_classes[owner_type_qname]
                values.append(CompositorCapability(
                    compositor_id=compositor_id,
                    owner_type_qname=owner_type_qname,
                    declaring_owner_type_qname=declaring_owner,
                    kind=item.kind,
                    compositor_path=effective_path,
                    min_occurs=item.min_occurs,
                    max_occurs=item.max_occurs,
                    semantics={
                        "sequence": "ordered",
                        "choice": "exclusive",
                        "all": "unordered",
                    }[item.kind],  # type: ignore[arg-type]
                    branches=tuple(
                        CompositorBranch(
                            branch_id=f"{compositor_id}:branch:{branch.position}",
                            position=branch.position,
                            particle_kind=branch.particle_kind,
                            particle_name=branch.particle_name,
                            source_line=branch.source_line,
                        )
                        for branch in item.branches
                    ),
                    via_inheritance=declaring_owner != owner_type_qname,
                    classification=classification,
                    evidence=_evidence(
                        kind="compositor",
                        identity=identity,
                        classification=classification,
                        element_qname=_type_anchor_qname(registry, owner_type_qname),
                        requires_di=False,
                    ),
                    source_schema=item.source_schema,
                    source_line=item.source_line,
                ))
    return tuple(values)


def _particle_context_facets(
    *,
    owner_type_qname: str,
    declaring_owner_type_qname: str,
    source_schema: str,
    source_line: int,
    leaf_min_occurs: str,
    leaf_max_occurs: str,
) -> tuple[str, str, bool, tuple[str, ...], tuple[str, ...]]:
    _compositors, contexts = _direct_particle_inventory()
    context = contexts.get((source_schema, source_line, declaring_owner_type_qname))
    if context is None:
        raise AssertionError(
            "Missing checksum-bound XSD particle context for "
            f"{source_schema}:{source_line} ({declaring_owner_type_qname})"
        )
    inherited = declaring_owner_type_qname != owner_type_qname
    effective_paths = tuple(
        ((f"inherited[{declaring_owner_type_qname}]",) + path if inherited else path)
        for path in context.compositor_paths
    )
    compositor_ids = tuple(
        _evidence_id(
            "effective_compositor",
            (owner_type_qname, declaring_owner_type_qname, path),
        )
        for path in effective_paths
    )
    ordered = tuple(
        f"{compositor_id}:branch:{position}"
        for compositor_id, kind, position in zip(
            compositor_ids,
            context.compositor_kinds,
            context.branch_positions,
            strict=True,
        )
        if kind == "sequence"
    )
    exclusive = tuple(
        f"{compositor_id}:branch:{position}"
        for compositor_id, kind, position in zip(
            compositor_ids,
            context.compositor_kinds,
            context.branch_positions,
            strict=True,
        )
        if kind == "choice"
    )
    min_values = (leaf_min_occurs, *context.compositor_min_occurs)
    contextual_min = _multiply_occurs(min_values)
    # An individual branch is not globally required when another exclusive
    # branch can satisfy the containing choice, even when its own leaf min is 1.
    if any(
        kind == "choice" and branch_count > 1
        for kind, branch_count in zip(
            context.compositor_kinds,
            context.branch_counts,
            strict=True,
        )
    ):
        contextual_min = "0"
    contextual_max = _multiply_occurs((leaf_max_occurs, *context.compositor_max_occurs))
    return contextual_min, contextual_max, contextual_min != "0", ordered, exclusive


def _effective_wildcards(
    registry: BpmnNormativeXsdRegistry,
    type_classes: dict[str, CapabilityClass],
) -> tuple[WildcardCapability, ...]:
    values: list[WildcardCapability] = []
    for owner_type_qname in sorted(registry.types):
        for declaring_owner in _lineage(registry, owner_type_qname, content=True):
            for wildcard in registry.types[declaring_owner].element_wildcards:
                identity = (
                    owner_type_qname,
                    declaring_owner,
                    "element",
                    wildcard.compositor_path,
                )
                classification = type_classes[owner_type_qname]
                values.append(WildcardCapability(
                    owner_type_qname=owner_type_qname,
                    declaring_owner_type_qname=declaring_owner,
                    kind="element",
                    compositor_path=wildcard.compositor_path,
                    namespace_constraint=wildcard.namespace_constraint,
                    process_contents=wildcard.process_contents,
                    min_occurs=wildcard.min_occurs,
                    max_occurs=wildcard.max_occurs,
                    via_inheritance=declaring_owner != owner_type_qname,
                    classification=classification,
                    evidence=_evidence(
                        kind="element_wildcard", identity=identity, classification=classification,
                        element_qname=_type_anchor_qname(registry, owner_type_qname),
                        requires_di=False,
                    ),
                    source_schema=wildcard.source_schema,
                    source_line=wildcard.source_line,
                ))
        for declaring_owner in _lineage(registry, owner_type_qname, content=False):
            for wildcard in registry.types[declaring_owner].any_attributes:
                identity = (owner_type_qname, declaring_owner, "attribute")
                classification = type_classes[owner_type_qname]
                values.append(WildcardCapability(
                    owner_type_qname=owner_type_qname,
                    declaring_owner_type_qname=declaring_owner,
                    kind="attribute",
                    compositor_path=("@anyAttribute",),
                    namespace_constraint=wildcard.namespace_constraint,
                    process_contents=wildcard.process_contents,
                    min_occurs=None,
                    max_occurs=None,
                    via_inheritance=declaring_owner != owner_type_qname,
                    classification=classification,
                    evidence=_evidence(
                        kind="attribute_wildcard", identity=identity, classification=classification,
                        element_qname=_type_anchor_qname(registry, owner_type_qname),
                        requires_di=False,
                    ),
                    source_schema=wildcard.source_schema,
                    source_line=wildcard.source_line,
                ))
    return tuple(values)


@lru_cache(maxsize=1)
def capability_manifest() -> BpmnCapabilityManifest:
    registry = normative_xsd_registry()
    if registry.bundle_sha256 != EXPECTED_SCHEMA_BUNDLE_SHA256:
        raise AssertionError(
            f"Pinned BPMN schema bundle changed: {registry.bundle_sha256}; capability review required"
        )
    if registry.inventory_sha256 != EXPECTED_XSD_INVENTORY_SHA256:
        raise AssertionError(
            f"Pinned BPMN registry changed: {registry.inventory_sha256}; capability review required"
        )

    # Prove that the explicit QName catalog is neither incomplete nor stale.
    schema_element_qnames = {
        item.qname for item in registry.elements.values()
    } | {
        item.element_qname for item in registry.all_effective_element_placements()
    }
    for qname in schema_element_qnames:
        _classification_for_element_qname(qname)
    explicit_model_names = (
        NATIVE_VISUAL_MODEL_ELEMENTS
        | LOSSLESS_SEMANTIC_MODEL_ELEMENTS
        | INFRASTRUCTURE_MODEL_ELEMENTS
        | EXCLUDED_CHOREOGRAPHY_MODEL_ELEMENTS
    )
    actual_model_names = {
        split_clark(qname)[1]
        for qname in schema_element_qnames
        if split_clark(qname)[0] == BPMN_MODEL_NS
    }
    stale_model_names = sorted(explicit_model_names - actual_model_names)
    if stale_model_names:
        raise AssertionError(f"Stale explicit BPMN element classifications: {stale_model_names!r}")

    type_classes = _type_classifications(registry)
    globals_: list[GlobalElementCapability] = []
    for declaration in sorted(registry.elements.values(), key=lambda item: item.qname):
        classification = _classification_for_element_qname(declaration.qname)
        identity = (declaration.qname,)
        globals_.append(GlobalElementCapability(
            element_qname=declaration.qname,
            declared_type_qname=declaration.type_qname,
            abstract=registry.element_is_abstract(declaration.qname),
            substitution_head_qname=declaration.substitution_head_qname,
            classification=classification,
            evidence=_evidence(
                kind="global_element", identity=identity, classification=classification,
                element_qname=declaration.qname,
                requires_di=(
                    classification == "native_visual"
                    or declaration.qname == clark(BPMN_MODEL_NS, "collaboration")
                ),
            ),
            source_schema=declaration.source_schema,
            source_line=declaration.source_line,
        ))

    elements: list[ElementPlacementCapability] = []
    for placement in registry.all_effective_element_placements():
        classification = _classification_for_element_qname(placement.element_qname)
        owner_classification = type_classes[placement.owner_type_qname]
        if owner_classification in {"excluded_choreography", "excluded_execution"}:
            classification = owner_classification
        # Semantic.xsd contains one deliberate local/global QName collision:
        # tComplexBehaviorDefinition/event is a concrete tImplicitThrowEvent,
        # while the global event declaration is the abstract infrastructure
        # substitution head.  This context must follow its concrete declared
        # type rather than inherit the global head's classification.
        if (
            owner_classification not in {"excluded_choreography", "excluded_execution"}
            and
            placement.particle.declaration_kind == "name"
            and placement.element_qname == clark(BPMN_MODEL_NS, "event")
            and placement.declared_type_qname == clark(BPMN_MODEL_NS, "tImplicitThrowEvent")
        ):
            classification = "native_visual"
        identity = placement.identity
        (
            contextual_min_occurs,
            contextual_max_occurs,
            context_required,
            ordered_sequence_positions,
            exclusive_choice_branches,
        ) = _particle_context_facets(
            owner_type_qname=placement.owner_type_qname,
            declaring_owner_type_qname=placement.declaring_owner_type_qname,
            source_schema=placement.source_schema,
            source_line=placement.source_line,
            leaf_min_occurs=placement.min_occurs,
            leaf_max_occurs=placement.max_occurs,
        )
        owner_lineage = set(_lineage(
            registry,
            placement.owner_type_qname,
            content=False,
        ))
        concrete_activity_owner = (
            placement.owner_type_qname in registry.types
            and not registry.types[placement.owner_type_qname].abstract
            and clark(BPMN_MODEL_NS, "tActivity") in owner_lineage
        )
        occurrence_addressable = concrete_activity_owner and (
            placement.element_qname == clark(BPMN_MODEL_NS, "property")
            or (
                placement.element_qname == clark(BPMN_MODEL_NS, "ioSpecification")
                and clark(BPMN_MODEL_NS, "tSubProcess") not in owner_lineage
            )
        )
        elements.append(ElementPlacementCapability(
            owner_type_qname=placement.owner_type_qname,
            element_qname=placement.element_qname,
            declared_type_qname=placement.declared_type_qname,
            declaring_owner_type_qname=placement.declaring_owner_type_qname,
            particle_element_qname=placement.particle_element_qname,
            compositor_path=placement.compositor_path,
            min_occurs=placement.min_occurs,
            max_occurs=placement.max_occurs,
            contextual_min_occurs=contextual_min_occurs,
            contextual_max_occurs=contextual_max_occurs,
            context_required=context_required,
            ordered_sequence_positions=ordered_sequence_positions,
            exclusive_choice_branches=exclusive_choice_branches,
            nillable=placement.particle.nillable,
            default=placement.particle.default,
            fixed=placement.particle.fixed,
            via_inheritance=placement.via_inheritance,
            via_substitution=placement.via_substitution,
            abstract=placement.abstract,
            classification=classification,
            evidence=_evidence(
                kind="element_placement", identity=identity, classification=classification,
                element_qname=placement.element_qname,
                requires_di=(
                    classification == "native_visual"
                    or placement.element_qname == clark(BPMN_MODEL_NS, "collaboration")
                ),
                addressability_override=(
                    "normative_occurrence_key" if occurrence_addressable else None
                ),
            ),
            source_schema=placement.source_schema,
            source_line=placement.source_line,
        ))

    attributes: list[AttributePlacementCapability] = []
    for placement in registry.all_effective_attribute_placements():
        rule = placement.rule
        classification = type_classes[placement.owner_type_qname]
        point_coordinate = (
            placement.owner_type_qname == clark(OMG_DC_NS, "Point")
            and rule.local_name in {"x", "y"}
        )
        if (
            placement.owner_type_qname == clark(BPMN_MODEL_NS, "tProcess")
            and rule.local_name == "isExecutable"
        ):
            # This optional boolean is retained as declarative Process
            # metadata.  It does not enable or claim executable behavior.
            classification = "lossless_semantic_only"
        identity = placement.identity
        attributes.append(AttributePlacementCapability(
            owner_type_qname=placement.owner_type_qname,
            attribute_qname=placement.attribute_qname,
            declared_type_qname=rule.type_qname,
            declaring_owner_type_qname=placement.declaring_owner_type_qname,
            use=rule.use,
            default=rule.default,
            fixed=rule.fixed,
            enum_values=rule.enum_values,
            enum_is_exhaustive=rule.enum_is_exhaustive,
            via_inheritance=placement.via_inheritance,
            declaration_kind=rule.declaration_kind,
            classification=classification,
            evidence=_evidence(
                kind="attribute_placement", identity=identity, classification=classification,
                element_qname=_type_anchor_qname(registry, placement.owner_type_qname),
                requires_di=point_coordinate,
                addressability_override=(
                    "owner_semantic_key_and_ordinal" if point_coordinate else None
                ),
            ),
            source_schema=rule.source_schema,
            source_line=rule.source_line,
        ))

    compositors = _effective_compositors(registry, type_classes)
    wildcards = _effective_wildcards(registry, type_classes)
    payload = {
        "format_version": CAPABILITY_MANIFEST_FORMAT_VERSION,
        "schema_bundle_sha256": registry.bundle_sha256,
        "xsd_inventory_sha256": registry.inventory_sha256,
        "global_elements": [asdict(item) for item in globals_],
        "element_placements": [asdict(item) for item in elements],
        "attribute_placements": [asdict(item) for item in attributes],
        "compositors": [asdict(item) for item in compositors],
        "wildcards": [asdict(item) for item in wildcards],
    }
    fingerprint = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    if fingerprint != EXPECTED_CAPABILITY_MANIFEST_SHA256:
        raise AssertionError(
            "BPMN capability manifest changed without evidence review: "
            f"expected {EXPECTED_CAPABILITY_MANIFEST_SHA256}, got {fingerprint}"
        )
    gap_ids = tuple(sorted({
        item.evidence.evidence_id
        for item in (*globals_, *elements, *attributes, *compositors, *wildcards)
        if not item.evidence.complete
        and item.classification not in {"excluded_choreography", "excluded_execution"}
    }))
    return BpmnCapabilityManifest(
        standard="BPMN 2.0.2 Process Modeling Conformance",
        format_version=CAPABILITY_MANIFEST_FORMAT_VERSION,
        schema_bundle_sha256=registry.bundle_sha256,
        xsd_inventory_sha256=registry.inventory_sha256,
        manifest_sha256=fingerprint,
        global_elements=tuple(globals_),
        element_placements=tuple(elements),
        attribute_placements=tuple(attributes),
        compositors=compositors,
        wildcards=wildcards,
        conformance_ready=not gap_ids,
        gap_evidence_ids=gap_ids,
    )


def capability_manifest_json() -> dict[str, object]:
    manifest = capability_manifest()
    return {
        "standard": manifest.standard,
        "format_version": manifest.format_version,
        "schema_bundle_sha256": manifest.schema_bundle_sha256,
        "xsd_inventory_sha256": manifest.xsd_inventory_sha256,
        "manifest_sha256": manifest.manifest_sha256,
        "counts": manifest.counts(),
        "conformance_ready": manifest.conformance_ready,
        "gap_evidence_ids": list(manifest.gap_evidence_ids),
        "global_elements": [asdict(item) for item in manifest.global_elements],
        "element_placements": [asdict(item) for item in manifest.element_placements],
        "attribute_placements": [asdict(item) for item in manifest.attribute_placements],
        "compositors": [asdict(item) for item in manifest.compositors],
        "wildcards": [asdict(item) for item in manifest.wildcards],
    }


def process_modeling_capability_status() -> dict[str, object]:
    """Compact fail-closed adapter for public status/conformance endpoints.

    ``capability_manifest_json`` is intentionally exhaustive and large.  This
    adapter is the stable integration surface for ``conformance.py`` and admin
    status responses; it cannot report ready while any in-scope evidence row
    is incomplete.
    """

    manifest = capability_manifest()
    in_scope_rows = (
        *manifest.global_elements,
        *manifest.element_placements,
        *manifest.attribute_placements,
        *manifest.compositors,
        *manifest.wildcards,
    )
    in_scope_rows = tuple(
        item
        for item in in_scope_rows
        if item.classification not in {"excluded_choreography", "excluded_execution"}
    )
    addressability_counts: dict[str, int] = {}
    classification_counts: dict[str, int] = {}
    for item in in_scope_rows:
        addressability_counts[item.evidence.addressability] = (
            addressability_counts.get(item.evidence.addressability, 0) + 1
        )
        classification_counts[item.classification] = (
            classification_counts.get(item.classification, 0) + 1
        )
    gap_codes: list[str] = []
    if any(not item.evidence.complete for item in in_scope_rows):
        gap_codes.append("bpmn_capability_evidence_incomplete")
    if any(
        item.evidence.addressability == "generated_without_semantic_anchor"
        for item in in_scope_rows
    ):
        gap_codes.append("bpmn_generated_elements_not_addressable")
    if any(item.evidence.addressability == "schema_only" for item in in_scope_rows):
        gap_codes.append("bpmn_schema_only_contexts_not_implemented")
    return {
        "ready": manifest.conformance_ready and not gap_codes,
        "standard": manifest.standard,
        "schema_bundle_sha256": manifest.schema_bundle_sha256,
        "xsd_inventory_sha256": manifest.xsd_inventory_sha256,
        "capability_manifest_sha256": manifest.manifest_sha256,
        "counts": manifest.counts(),
        "classification_counts": dict(sorted(classification_counts.items())),
        "addressability_counts": dict(sorted(addressability_counts.items())),
        "gap_codes": gap_codes,
        "gap_evidence_count": len(manifest.gap_evidence_ids),
    }
