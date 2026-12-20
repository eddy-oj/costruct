from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from .xsd_validation import SCHEMA_DIRECTORY, verify_pinned_schema_bundle


XSD_NS = "http://www.w3.org/2001/XMLSchema"
BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
_XSD = f"{{{XSD_NS}}}"

CapabilityClass = str


@dataclass(frozen=True, slots=True)
class BpmnXsdElementCapability:
    local_name: str
    declared_type: str | None
    classification: CapabilityClass
    family: str
    attributes: tuple[str, ...]
    abstract: bool
    source_schema: str


@dataclass(frozen=True, slots=True)
class BpmnXsdAttributeCapability:
    owner_type: str
    local_name: str
    classification: CapabilityClass
    source_schema: str


@dataclass(frozen=True, slots=True)
class BpmnXsdElementContext:
    namespace: str
    owner_type: str
    local_name: str
    declaration_kind: str
    declared_type: str | None
    compositor_path: tuple[str, ...]
    min_occurs: str
    max_occurs: str
    default: str | None
    fixed: str | None
    classification: CapabilityClass
    source_schema: str
    source_line: int


@dataclass(frozen=True, slots=True)
class BpmnXsdAttributeContext:
    namespace: str
    owner_type: str
    local_name: str
    declared_type: str | None
    use: str
    default: str | None
    fixed: str | None
    classification: CapabilityClass
    source_schema: str
    source_line: int


# Every visible Process Modeling element emitted by the native canvas/XML
# codec. Local structural children are classified separately below.
NATIVE_PROCESS_MODELING_ELEMENTS = frozenset({
    "definitions", "process", "collaboration", "participant", "laneSet", "childLaneSet", "lane",
    "startEvent", "intermediateCatchEvent", "intermediateThrowEvent", "endEvent", "boundaryEvent",
    "task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask",
    "receiveTask", "subProcess", "adHocSubProcess", "transaction", "callActivity",
    "exclusiveGateway", "parallelGateway", "inclusiveGateway", "eventBasedGateway", "complexGateway",
    "sequenceFlow", "messageFlow", "association", "dataInputAssociation", "dataOutputAssociation",
    "dataObject", "dataObjectReference", "dataStore", "dataStoreReference", "dataInput", "dataOutput",
    "textAnnotation", "group", "category", "categoryValue", "resource", "performer", "humanPerformer",
    "potentialOwner", "message", "signal", "error", "escalation", "conversation", "subConversation",
    "callConversation", "conversationLink", "correlationKey", "messageEventDefinition",
    "timerEventDefinition", "signalEventDefinition", "errorEventDefinition", "escalationEventDefinition",
    "conditionalEventDefinition", "compensateEventDefinition", "terminateEventDefinition",
    "cancelEventDefinition", "linkEventDefinition", "standardLoopCharacteristics",
    "multiInstanceLoopCharacteristics", "ioSpecification", "inputSet", "outputSet",
})

CHOREOGRAPHY_ELEMENTS = frozenset({
    "choreography", "choreographyActivity", "choreographyTask", "subChoreography",
    "callChoreography", "globalChoreographyTask", "participantBand", "choreographyRef",
})

# XSD substitution heads/metamodel plumbing are not concrete authoring
# constructs. They are still explicitly classified and never silently ignored.
INFRASTRUCTURE_ELEMENTS = frozenset({
    "activity", "artifact", "baseElement", "baseElementWithMixedContent", "callableElement",
    "catchEvent", "conversationNode", "event", "eventDefinition", "expression", "flowElement",
    "flowNode", "gateway", "loopCharacteristics", "rootElement", "throwEvent",
    "extensionElements", "documentation", "incoming", "outgoing", "flowNodeRef",
    "sourceRef", "targetRef", "dataInputRefs", "dataOutputRefs", "resourceRef", "participantRef",
    "messageFlowRef", "correlationKeyRef", "eventDefinitionRef", "conditionExpression",
})


def _family(name: str) -> str:
    if "choreograph" in name.casefold() or name == "participantBand":
        return "choreography"
    if name in {"conversation", "subConversation", "callConversation", "conversationLink", "conversationAssociation"}:
        return "conversation"
    if name in {"collaboration", "participant", "participantAssociation", "participantMultiplicity", "messageFlow", "messageFlowAssociation"}:
        return "collaboration"
    if "event" in name.casefold() or name in {"signal", "error", "escalation", "timer"}:
        return "events"
    if "gateway" in name.casefold() or name in {"activationCondition", "complexBehaviorDefinition"}:
        return "gateways"
    if name.startswith("data") or name in {"property", "itemDefinition", "assignment", "inputSet", "outputSet", "ioSpecification", "ioBinding"}:
        return "data"
    if name in {"resource", "resourceRole", "resourceParameter", "resourceParameterBinding", "resourceAssignmentExpression", "rendering", "performer", "humanPerformer", "potentialOwner"}:
        return "human_interaction"
    if name in {"association", "group", "category", "categoryValue", "textAnnotation", "text"}:
        return "artifacts"
    if name in {"interface", "operation", "endPoint", "message", "correlationProperty", "correlationSubscription", "correlationPropertyBinding", "correlationPropertyRetrievalExpression"}:
        return "core_common_service"
    if name in NATIVE_PROCESS_MODELING_ELEMENTS or name.endswith("Task") or "Process" in name:
        return "process_activities"
    return "core_infrastructure"


def _classification(name: str, *, namespace: str, abstract: bool = False) -> str:
    if namespace != BPMN_MODEL_NS:
        return "native_di"
    if name in CHOREOGRAPHY_ELEMENTS:
        return "excluded_choreography"
    if name in NATIVE_PROCESS_MODELING_ELEMENTS:
        return "native"
    if name in INFRASTRUCTURE_ELEMENTS or abstract:
        return "infrastructure"
    return "semantic_passthrough"


def _strip_prefix(value: str | None) -> str | None:
    return value.rsplit(":", 1)[-1] if value else None


@lru_cache(maxsize=1)
def _xsd_inventory() -> tuple[tuple[BpmnXsdElementCapability, ...], tuple[BpmnXsdAttributeCapability, ...], str]:
    fingerprint = verify_pinned_schema_bundle()
    schema_paths = (SCHEMA_DIRECTORY / "BPMN20.xsd", SCHEMA_DIRECTORY / "Semantic.xsd")
    complex_types: dict[str, tuple[ElementTree.Element, str]] = {}
    global_elements: list[tuple[ElementTree.Element, str]] = []
    local_element_types: dict[str, set[str | None]] = {}
    for path in schema_paths:
        root = ElementTree.parse(path).getroot()
        for complex_type in root.findall(f"./{_XSD}complexType"):
            name = complex_type.get("name")
            if name:
                complex_types[name] = (complex_type, path.name)
        for element in root.findall(f"./{_XSD}element"):
            if element.get("name"):
                global_elements.append((element, path.name))
        for element in root.findall(f".//{_XSD}element"):
            name = element.get("name")
            if name:
                local_element_types.setdefault(name, set()).add(_strip_prefix(element.get("type")))

    @lru_cache(maxsize=None)
    def type_attributes(type_name: str | None) -> frozenset[str]:
        if not type_name or type_name not in complex_types:
            return frozenset()
        element, _source = complex_types[type_name]
        values = {
            attribute.get("name")
            for attribute in element.findall(f".//{_XSD}attribute")
            if attribute.get("name")
        }
        extension = element.find(f".//{_XSD}extension")
        base = _strip_prefix(extension.get("base")) if extension is not None else None
        return frozenset(values) | type_attributes(base)

    global_by_name: dict[str, tuple[str | None, bool, str]] = {}
    for element, source in global_elements:
        name = str(element.get("name"))
        global_by_name[name] = (
            _strip_prefix(element.get("type")),
            element.get("abstract") == "true",
            source,
        )
    names = set(global_by_name) | set(local_element_types) | NATIVE_PROCESS_MODELING_ELEMENTS | INFRASTRUCTURE_ELEMENTS
    rows: list[BpmnXsdElementCapability] = []
    for name in sorted(names):
        declared_type, abstract, source = global_by_name.get(name, (None, False, "Semantic.xsd"))
        classification = _classification(name, namespace=BPMN_MODEL_NS, abstract=abstract)
        candidate_types = {declared_type, *local_element_types.get(name, set())}
        attributes = sorted({attribute for item in candidate_types for attribute in type_attributes(item)})
        rows.append(BpmnXsdElementCapability(
            local_name=name,
            declared_type=declared_type,
            classification=classification,
            family=_family(name),
            attributes=tuple(attributes),
            abstract=abstract,
            source_schema=source,
        ))

    attribute_rows: list[BpmnXsdAttributeCapability] = []
    for type_name, (element, source) in sorted(complex_types.items()):
        for attribute in element.findall(f".//{_XSD}attribute"):
            name = attribute.get("name")
            if name:
                attribute_rows.append(BpmnXsdAttributeCapability(
                    owner_type=type_name,
                    local_name=name,
                    classification="xsd_declared",
                    source_schema=source,
                ))
    return tuple(rows), tuple(attribute_rows), fingerprint


@lru_cache(maxsize=1)
def _context_inventory() -> tuple[
    tuple[BpmnXsdElementContext, ...],
    tuple[BpmnXsdAttributeContext, ...],
    tuple[dict[str, object], ...],
]:
    try:
        from lxml import etree
    except ImportError as error:  # pragma: no cover - deployment dependency guard
        raise RuntimeError("lxml is required for the source-bound BPMN capability registry") from error

    element_rows: list[BpmnXsdElementContext] = []
    attribute_rows: list[BpmnXsdAttributeContext] = []
    wildcard_rows: list[dict[str, object]] = []
    for name in ("BPMN20.xsd", "Semantic.xsd", "BPMNDI.xsd", "DC.xsd", "DI.xsd"):
        path = SCHEMA_DIRECTORY / name
        root = etree.parse(str(path)).getroot()
        target_namespace = str(root.get("targetNamespace") or "")
        complex_abstract = {
            str(item.get("name")): item.get("abstract") == "true"
            for item in root.xpath("./xsd:complexType[@name]", namespaces={"xsd": XSD_NS})
        }

        def owner_type(element) -> str:
            cursor = element.getparent()
            while cursor is not None:
                if cursor.tag == f"{{{XSD_NS}}}complexType":
                    return str(cursor.get("name") or "<anonymous>")
                cursor = cursor.getparent()
            return "<schema>"

        def compositor_path(element) -> tuple[str, ...]:
            values: list[str] = []
            cursor = element.getparent()
            while cursor is not None and cursor.tag != f"{{{XSD_NS}}}complexType":
                local = etree.QName(cursor).localname
                if local in {"sequence", "choice", "all"}:
                    values.append(local)
                cursor = cursor.getparent()
            return tuple(reversed(values))

        for element in root.xpath(".//xsd:element[@name or @ref]", namespaces={"xsd": XSD_NS}):
            raw_name = str(element.get("name") or element.get("ref") or "")
            local_name = raw_name.rsplit(":", 1)[-1]
            owner = owner_type(element)
            abstract = element.get("abstract") == "true" or complex_abstract.get(
                str(element.get("type") or "").rsplit(":", 1)[-1], False,
            )
            element_rows.append(BpmnXsdElementContext(
                namespace=target_namespace,
                owner_type=owner,
                local_name=local_name,
                declaration_kind="ref" if element.get("ref") else "name",
                declared_type=_strip_prefix(element.get("type")),
                compositor_path=compositor_path(element),
                min_occurs=str(element.get("minOccurs") or "1"),
                max_occurs=str(element.get("maxOccurs") or "1"),
                default=element.get("default"),
                fixed=element.get("fixed"),
                classification=_classification(local_name, namespace=target_namespace, abstract=abstract),
                source_schema=name,
                source_line=int(element.sourceline or 0),
            ))
        for attribute in root.xpath(".//xsd:attribute[@name or @ref]", namespaces={"xsd": XSD_NS}):
            raw_name = str(attribute.get("name") or attribute.get("ref") or "")
            local_name = raw_name.rsplit(":", 1)[-1]
            owner = owner_type(attribute)
            attribute_rows.append(BpmnXsdAttributeContext(
                namespace=target_namespace,
                owner_type=owner,
                local_name=local_name,
                declared_type=_strip_prefix(attribute.get("type")),
                use=str(attribute.get("use") or "optional"),
                default=attribute.get("default"),
                fixed=attribute.get("fixed"),
                classification=(
                    "native_di_attribute" if target_namespace != BPMN_MODEL_NS
                    else "xsd_declared_attribute"
                ),
                source_schema=name,
                source_line=int(attribute.sourceline or 0),
            ))
        for wildcard in root.xpath(".//xsd:anyAttribute", namespaces={"xsd": XSD_NS}):
            wildcard_rows.append({
                "namespace": target_namespace,
                "owner_type": owner_type(wildcard),
                "allowed_namespace": wildcard.get("namespace") or "##any",
                "process_contents": wildcard.get("processContents") or "strict",
                "classification": "xsd_declared_wildcard",
                "source_schema": name,
                "source_line": int(wildcard.sourceline or 0),
            })
    return tuple(element_rows), tuple(attribute_rows), tuple(wildcard_rows)


def process_modeling_element_capabilities() -> tuple[BpmnXsdElementCapability, ...]:
    return _xsd_inventory()[0]


def process_modeling_attribute_capabilities() -> tuple[BpmnXsdAttributeCapability, ...]:
    return _xsd_inventory()[1]


def process_modeling_capability_manifest() -> dict[str, object]:
    # Compatibility entrypoint now delegates to the checksum-bound exhaustive
    # evidence manifest.  The legacy name-only/default-classification report is
    # intentionally no longer a public readiness surface.
    from .capability_manifest import capability_manifest_json

    return capability_manifest_json()


def process_modeling_supported_xml_names() -> frozenset[str]:
    return frozenset(
        item.local_name
        for item in process_modeling_element_capabilities()
        if item.classification != "excluded_choreography"
    )


def element_capability(local_name: str) -> BpmnXsdElementCapability | None:
    return next((item for item in process_modeling_element_capabilities() if item.local_name == local_name), None)
