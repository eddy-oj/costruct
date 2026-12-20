from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from xml.etree import ElementTree

from pydantic import ValidationError

from .capabilities import BPMN_MODEL_NS as CAPABILITY_BPMN_MODEL_NS, element_capability
from .layout import BpmnLayoutResult, diagram_from_layout, layout_document
from .normative_codec import (
    normative_di_graph_sha256,
    normative_semantic_graph_sha256,
    serialize_bpmn_normative_document,
)
from .schemas import BpmnDiagramSpec, BpmnNodeSpec, BpmnProcessDocument
from .xsd_registry import normative_xsd_registry


BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMN_DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
OMG_DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
OMG_DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
COSTRUCT_NS = "https://costruct.app/schema/bpmn/1.0"
COSTRUCT_TARGET_NAMESPACE = "https://costruct.app/bpmn"

for prefix, namespace in (
    ("bpmn", BPMN_MODEL_NS),
    ("bpmndi", BPMN_DI_NS),
    ("di", OMG_DI_NS),
    ("dc", OMG_DC_NS),
    ("xsi", XSI_NS),
    ("costruct", COSTRUCT_NS),
):
    ElementTree.register_namespace(prefix, namespace)


def _tag(namespace: str, local_name: str) -> str:
    return f"{{{namespace}}}{local_name}"


def _local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1]


def _bpmn(local_name: str) -> str:
    return _tag(BPMN_MODEL_NS, local_name)


def _costruct(local_name: str) -> str:
    return _tag(COSTRUCT_NS, local_name)


def _add_typed_binding(parent: ElementTree.Element, local_name: str, value) -> None:
    if value is None:
        return
    payload = json.dumps(
        value.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    extension = parent.find(_bpmn("extensionElements"))
    if extension is None:
        extension = ElementTree.SubElement(parent, _bpmn("extensionElements"))
    element = ElementTree.SubElement(
        extension,
        _costruct(local_name),
        {
            "encoding": "canonical-json",
            "schemaVersion": str(value.schema_version),
            "sha256": hashlib.sha256(payload.encode()).hexdigest(),
        },
    )
    element.text = payload


class BpmnXmlCodecError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class BpmnCanonicalXml:
    xml: str
    semantic_sha256: str
    diagram_sha256: str
    element_ids: dict[str, str]
    semantic_document: BpmnProcessDocument
    document: BpmnProcessDocument


def _canonical_semantic_element(element):
    """Normalize unordered XML attributes without reordering XSD child content."""

    return element.model_copy(
        update={
            "attributes": sorted(
                element.attributes,
                key=lambda item: (item.namespace, item.local_name),
            ),
            # Child order is intentionally retained.  A semantic pass-through
            # tree is an XSD sequence/choice, not a keyed bag of elements.
            "children": [
                _canonical_semantic_element(child)
                for child in element.children
            ],
        },
        deep=True,
    )


def canonical_semantic_document(document: BpmnProcessDocument, *, include_authority: bool = True, copy_result: bool = True) -> BpmnProcessDocument:
    """Return the canonical, DI-free representation of typed BPMN semantics.

    The public document model uses lists for API ergonomics, while most of its
    top-level collections are identity-keyed sets.  Canonical hashes and XML
    must therefore not depend on insertion order.  Fields that explicitly
    carry ordering (for example lane/pool ``order``, node ``rank``, routes, and
    structured extension children) are retained verbatim.
    """

    lanes = [
        lane.model_copy(
            update={
                "actor_binding": (
                    lane.actor_binding.model_copy(
                        update={
                            "application_roles": sorted(
                                lane.actor_binding.application_roles,
                                key=lambda item: (
                                    item.display_order,
                                    item.application_key,
                                    item.role_key,
                                ),
                            ),
                            "secondary_responsibilities": sorted(
                                lane.actor_binding.secondary_responsibilities,
                                key=lambda item: (
                                    item.display_order,
                                    item.role_key,
                                    item.responsibility_kind,
                                ),
                            ),
                        },
                        deep=copy_result,
                    )
                    if lane.actor_binding is not None
                    else None
                ),
            },
            deep=copy_result,
        )
        for lane in document.lanes
    ]
    nodes = [
        node.model_copy(
            update={
                # Multiple Event definitions are semantically a set of event
                # triggers.  Sorting also makes their generated identities
                # independent of API insertion order.
                "event_definitions": sorted(
                    node.event_definitions,
                    key=lambda item: (
                        item.definition,
                        item.reference or "",
                        item.expression or "",
                        item.timer_expression_type,
                    ),
                ),
            },
            deep=copy_result,
        )
        for node in document.nodes
    ]
    conversations = [
        conversation.model_copy(
            update={
                "participant_keys": sorted(conversation.participant_keys),
                "message_flow_keys": sorted(conversation.message_flow_keys),
                "correlation_keys": sorted(conversation.correlation_keys),
            },
            deep=copy_result,
        )
        for conversation in document.conversations
    ]
    semantic_extensions = [
        extension.model_copy(
            update={"element": _canonical_semantic_element(extension.element)},
            deep=copy_result,
        )
        for extension in document.semantic_extensions
    ]
    native_attribute_bindings = [
        binding.model_copy(
            update={
                "attributes": sorted(
                    binding.attributes,
                    key=lambda item: (item.namespace, item.local_name),
                ),
            },
            deep=copy_result,
        )
        for binding in document.native_attribute_bindings
    ]
    lane_inference = document.lane_inference.model_copy(
        update={
            "defaults": sorted(
                document.lane_inference.defaults,
                key=lambda item: (
                    item.order,
                    item.pool_key or "",
                    item.owner_subprocess_key or "",
                    item.parent_lane_key or "",
                    item.lane_key,
                ),
            ),
        },
        deep=copy_result,
    )
    normative_diagram = None
    if document.normative_document is not None and document.diagram is not None:
        # A standard-imported document persists its selected native DI
        # projection beside the authoritative graph.  The semantic hash still
        # comes exclusively from the graph's semantic partition, so retaining
        # this deterministic projection cannot contaminate semantic identity.
        normative_diagram = document.diagram.model_copy(
            update={
                "xml_id_bindings": sorted(
                    document.diagram.xml_id_bindings,
                    key=lambda item: (item.category, item.key),
                ),
                "shapes": sorted(
                    document.diagram.shapes,
                    key=lambda item: (item.shape_kind, item.key),
                ),
                "edges": sorted(
                    document.diagram.edges,
                    key=lambda item: (item.edge_kind, item.key),
                ),
            },
            deep=copy_result,
        )
    # Native projection comparisons exclude authority. Avoid cloning its entire
    # occurrence graph only to discard it immediately after the copy.
    source = document if include_authority else document.model_copy(update={"normative_document": None})
    return source.model_copy(
        update={
            "diagram": normative_diagram,
            "pools": sorted(document.pools, key=lambda item: item.key),
            "lanes": sorted(lanes, key=lambda item: item.key),
            "nodes": sorted(nodes, key=lambda item: item.key),
            "flows": sorted(document.flows, key=lambda item: item.key),
            "messages": sorted(document.messages, key=lambda item: item.key),
            "correlations": sorted(document.correlations, key=lambda item: item.key),
            "resources": sorted(document.resources, key=lambda item: item.key),
            "performers": sorted(document.performers, key=lambda item: item.key),
            "conversations": sorted(conversations, key=lambda item: item.key),
            "conversation_links": sorted(document.conversation_links, key=lambda item: item.key),
            "semantic_extensions": sorted(semantic_extensions, key=lambda item: item.key),
            "native_attribute_bindings": sorted(native_attribute_bindings, key=lambda item: item.key),
            "xml_id_bindings": sorted(
                document.xml_id_bindings,
                key=lambda item: (item.category, item.key),
            ),
            "normative_projection_bindings": sorted(
                document.normative_projection_bindings,
                key=lambda item: (
                    item.native_kind,
                    item.native_key,
                    item.ordinal,
                ),
            ),
            "lane_inference": lane_inference,
        },
        deep=copy_result,
    )


def semantic_document_sha256(document: BpmnProcessDocument) -> str:
    """Hash the canonical native semantic document independently of XML/DI."""

    semantic_document = canonical_semantic_document(document)
    if semantic_document.normative_document is not None:
        return normative_semantic_graph_sha256(semantic_document.normative_document)
    semantic_json = json.dumps(
        semantic_document.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(semantic_json.encode()).hexdigest()


SHARED_STAGE_CATEGORY_ID = "Category_Steps"
SHARED_STAGE_CATEGORY_NAME = "Steps"
SHARED_STAGE_CATEGORY_KEY = "__shared_stage_category__"


def _unused_xml_id(ids: "_Ids", preferred: str) -> str:
    candidate, suffix = preferred, 2
    while candidate in ids.values.values():
        candidate = f"{preferred}_{suffix}"
        suffix += 1
    return candidate


class _Ids:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, category: str, key: str) -> str:
        identity = f"{category}:{key}"
        existing = self.values.get(identity)
        if existing:
            return existing
        clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", key).strip("_.-") or "element"
        if not clean[0].isalpha() and clean[0] != "_":
            clean = f"n_{clean}"
        digest = hashlib.sha256(identity.encode()).hexdigest()[:10]
        base = f"{category}_{clean[:60]}_{digest}"
        value = base
        index = 2
        while value in self.values.values():
            value = f"{base}_{index}"
            index += 1
        self.values[identity] = value
        return value

    def reserve(self, category: str, key: str, value: str | None) -> None:
        """Bind an authoritative XML ID before generated references use it."""

        if value is None:
            return
        identity = f"{category}:{key}"
        existing = self.values.get(identity)
        if existing is not None and existing != value:
            raise BpmnXmlCodecError(
                f"XML identity {identity!r} is already bound to {existing!r}"
            )
        owner = next(
            (
                candidate
                for candidate, candidate_value in self.values.items()
                if candidate_value == value
            ),
            None,
        )
        if owner is not None and owner != identity:
            raise BpmnXmlCodecError(
                f"XML id {value!r} is already reserved for {owner!r}"
            )
        self.values[identity] = value


def _set_key(element: ElementTree.Element, key: str) -> None:
    element.set(_costruct("key"), key)


def _add_named(
    parent: ElementTree.Element,
    tag_name: str,
    *,
    xml_id: str,
    key: str,
    name: str = "",
    attributes: dict[str, str] | None = None,
) -> ElementTree.Element:
    element = ElementTree.SubElement(parent, _bpmn(tag_name), {"id": xml_id})
    if name:
        element.set("name", name)
    for attribute, value in (attributes or {}).items():
        element.set(attribute, value)
    _set_key(element, key)
    return element


def _lane_participant(document: BpmnProcessDocument, lane_key: str) -> str:
    lanes = {lane.key: lane for lane in document.lanes}
    nodes = {node.key: node for node in document.nodes}
    lane = lanes[lane_key]
    seen: set[str] = set()
    while True:
        if lane.key in seen:
            return document.process.key
        seen.add(lane.key)
        if lane.pool_key is not None:
            return lane.pool_key
        if lane.owner_subprocess_key:
            owner = nodes.get(lane.owner_subprocess_key)
            if owner:
                if owner.lane_key and owner.lane_key in lanes:
                    lane = lanes[owner.lane_key]
                    continue
                return owner.pool_key or document.process.key
        if not lane.parent_lane_key or lane.parent_lane_key not in lanes:
            return document.process.key
        lane = lanes[lane.parent_lane_key]


def _participant(document: BpmnProcessDocument, node: BpmnNodeSpec) -> str:
    if node.lane_key:
        return _lane_participant(document, node.lane_key)
    return node.pool_key or document.process.key


def _lane_owner_subprocess(document: BpmnProcessDocument, lane_key: str) -> str | None:
    lanes = {lane.key: lane for lane in document.lanes}
    lane = lanes.get(lane_key)
    seen: set[str] = set()
    while lane and lane.key not in seen:
        seen.add(lane.key)
        if lane.owner_subprocess_key:
            return lane.owner_subprocess_key
        lane = lanes.get(lane.parent_lane_key or "")
    return None


def _event_tag(node: BpmnNodeSpec) -> str:
    if node.node_type == "bpmnStartEvent":
        return "startEvent"
    if node.node_type == "bpmnEndEvent":
        return "endEvent"
    if node.node_type == "bpmnBoundaryEvent":
        return "boundaryEvent"
    return "intermediateThrowEvent" if node.event_behavior == "throw" else "intermediateCatchEvent"


def _node_tag(node: BpmnNodeSpec) -> str:
    if node.node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent"}:
        return _event_tag(node)
    if node.node_type == "bpmnTask":
        return node.task_type or "task"
    if node.node_type == "bpmnSubProcess":
        return "transaction" if node.is_transaction else "adHocSubProcess" if node.is_ad_hoc else "subProcess"
    if node.node_type == "bpmnCallActivity":
        return "callActivity"
    if node.node_type == "bpmnGateway":
        return {
            "exclusive": "exclusiveGateway",
            "parallel": "parallelGateway",
            "inclusive": "inclusiveGateway",
            "event_based": "eventBasedGateway",
            "complex": "complexGateway",
        }[node.gateway_type or "exclusive"]
    return {
        "bpmnDataObject": "dataObjectReference",
        "bpmnDataStore": "dataStoreReference",
        "bpmnDataInput": "dataInput",
        "bpmnDataOutput": "dataOutput",
        "bpmnAnnotation": "textAnnotation",
        "bpmnGroup": "group",
    }[node.node_type]


def _event_definition(
    event: ElementTree.Element,
    node: BpmnNodeSpec,
    ids: _Ids,
    definition_refs: dict[tuple[str, str], str],
) -> None:
    definition = node.event_definition
    if not definition or definition == "none":
        return
    if definition in {"multiple", "parallel_multiple"}:
        if definition == "parallel_multiple":
            event.set("parallelMultiple", "true")
        for index, item in enumerate(node.event_definitions):
            _append_event_definition(
                event,
                node=node,
                definition=item.definition,
                reference=item.reference,
                expression=item.expression,
                timer_expression_type=item.timer_expression_type,
                ids=ids,
                definition_refs=definition_refs,
                identity_suffix=f"multiple:{index}:{item.definition}",
            )
        return
    _append_event_definition(
        event,
        node=node,
        definition=definition,
        reference=node.event_reference,
        expression=node.event_expression,
        timer_expression_type=node.timer_expression_type,
        ids=ids,
        definition_refs=definition_refs,
        identity_suffix=definition,
    )


def _append_event_definition(
    event: ElementTree.Element,
    *,
    node: BpmnNodeSpec,
    definition: str,
    reference: str | None,
    expression: str | None,
    timer_expression_type: str,
    ids: _Ids,
    definition_refs: dict[tuple[str, str], str],
    identity_suffix: str,
) -> None:
    tag_by_definition = {
        "message": "messageEventDefinition",
        "timer": "timerEventDefinition",
        "signal": "signalEventDefinition",
        "error": "errorEventDefinition",
        "conditional": "conditionalEventDefinition",
        "escalation": "escalationEventDefinition",
        "compensation": "compensateEventDefinition",
        "terminate": "terminateEventDefinition",
        "cancel": "cancelEventDefinition",
        "link": "linkEventDefinition",
    }
    child = ElementTree.SubElement(
        event,
        _bpmn(tag_by_definition[definition]),
        {"id": ids.get("eventDefinition", f"{node.key}:{identity_suffix}")},
    )
    _set_key(child, f"{node.key}:{identity_suffix}")
    if definition in {"message", "signal", "error", "escalation"} and reference:
        attribute = f"{definition}Ref"
        child.set(attribute, definition_refs[(definition, reference)])
    elif definition == "compensation" and reference:
        child.set("activityRef", ids.get("node", reference))
    elif definition == "link":
        child.set("name", reference or node.name)
    if definition == "conditional" and expression:
        condition = ElementTree.SubElement(child, _bpmn("condition"))
        condition.text = expression
    if definition == "timer" and expression:
        timer = ElementTree.SubElement(child, _bpmn(timer_expression_type))
        timer.text = expression


def _activity_markers(activity: ElementTree.Element, node: BpmnNodeSpec, ids: _Ids) -> None:
    if node.loop_characteristic == "standard":
        marker = ElementTree.SubElement(activity, _bpmn("standardLoopCharacteristics"), {"id": ids.get("loop", node.key)})
        _set_key(marker, f"{node.key}:standard-loop")
    elif node.loop_characteristic in {"multi_instance_parallel", "multi_instance_sequential"}:
        marker = ElementTree.SubElement(activity, _bpmn("multiInstanceLoopCharacteristics"), {
            "id": ids.get("loop", node.key),
            "isSequential": "true" if node.loop_characteristic == "multi_instance_sequential" else "false",
        })
        _set_key(marker, f"{node.key}:multi-instance")


def serialize_bpmn_document(
    document: BpmnProcessDocument,
    layout: BpmnLayoutResult,
    *,
    _per_group_categories: bool = False,
) -> BpmnCanonicalXml:
    """Serialize a validated native document into deterministic BPMN model + DI XML.

    Standard BPMN elements remain the interoperable surface.  A canonical JSON
    extension is included so Costruct-specific role, rank, marker, and layout
    policy fields round-trip without lossy inference.

    Groups share one ``Category_Steps`` category with one value per group.
    ``_per_group_categories`` reproduces the earlier one-category-per-group
    layout, only so previously stored native XML still verifies.
    """

    source_diagram = document.diagram
    semantic_document = canonical_semantic_document(document)
    if semantic_document.normative_document is not None:
        normative = semantic_document.normative_document
        xml = serialize_bpmn_normative_document(normative)
        semantic_hash = normative_semantic_graph_sha256(normative)
        diagram_hash = normative_di_graph_sha256(normative)
        return BpmnCanonicalXml(
            xml=xml,
            semantic_sha256=semantic_hash,
            diagram_sha256=diagram_hash,
            element_ids={
                item.key: item.xml_id
                for item in normative.occurrences
                if item.xml_id is not None
            },
            semantic_document=semantic_document,
            document=document,
        )
    diagram = diagram_from_layout(semantic_document, layout)
    if source_diagram is not None:
        diagram = diagram.model_copy(
            update={
                "diagram_element_id": source_diagram.diagram_element_id,
                "plane_element_id": source_diagram.plane_element_id,
                "xml_id_bindings": sorted(
                    source_diagram.xml_id_bindings,
                    key=lambda item: (item.category, item.key),
                ),
            },
            deep=True,
        )
    document = semantic_document.model_copy(
        update={"diagram": diagram},
        deep=True,
    )
    ids = _Ids()
    for binding in document.xml_id_bindings:
        ids.reserve(binding.category, binding.key, binding.xml_id)
    for binding in diagram.xml_id_bindings:
        ids.reserve(binding.category, binding.key, binding.xml_id)
    ids.reserve("definitions", document.process.key, document.definitions_id)
    ids.reserve("process", document.process.key, document.process.process_element_id)
    ids.reserve("participant", document.process.key, document.process.primary_participant_id)
    ids.reserve("collaboration", document.process.key, document.collaboration_element_id)
    if document.diagram is not None:
        ids.reserve("diagram", document.process.key, document.diagram.diagram_element_id)
        ids.reserve("plane", document.process.key, document.diagram.plane_element_id)
    semantic_json = json.dumps(semantic_document.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    semantic_hash = semantic_document_sha256(semantic_document)
    diagram_json = json.dumps(diagram.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    diagram_hash = hashlib.sha256(diagram_json.encode()).hexdigest()
    definitions_attributes = {
        "targetNamespace": document.definitions_target_namespace,
        "exporter": "Costruct",
        "exporterVersion": "bpmn-domain-v2",
    }
    # tDefinitions inherits the optional tBaseElement id.  ``None`` is an
    # authoritative omission for extension-free imports, not a request to
    # invent an identity.  No canonical reference depends on Definitions.id.
    if document.definitions_id is not None:
        definitions_attributes["id"] = ids.get("definitions", document.process.key)
    definitions = ElementTree.Element(_bpmn("definitions"), definitions_attributes)
    definition_refs: dict[tuple[str, str], str] = {}
    for message in sorted(document.messages, key=lambda item: item.key):
        xml_id = ids.get("message", message.key)
        definition_refs[("message", message.key)] = xml_id
        _add_named(definitions, "message", xml_id=xml_id, key=message.key, name=message.name)
    event_reference_kinds = {"signal", "error", "escalation"}
    for node in sorted(document.nodes, key=lambda item: item.key):
        references = (
            [(item.definition, item.reference) for item in node.event_definitions]
            if node.event_definition in {"multiple", "parallel_multiple"}
            else [(node.event_definition, node.event_reference)]
        )
        for definition, reference in references:
            if definition not in event_reference_kinds or not reference:
                continue
            identity = (definition, reference)
            if identity in definition_refs:
                continue
            xml_id = ids.get(definition, reference)
            definition_refs[identity] = xml_id
            _add_named(definitions, definition, xml_id=xml_id, key=reference, name=reference)
    for resource in sorted(document.resources, key=lambda item: item.key):
        _add_named(definitions, "resource", xml_id=ids.get("resource", resource.key), key=resource.key, name=resource.name)

    data_store_nodes = [node for node in document.nodes if node.node_type == "bpmnDataStore"]
    for node in sorted(data_store_nodes, key=lambda item: item.key):
        attributes = (
            {"capacity": str(node.capacity), "isUnlimited": "false"}
            if node.capacity is not None
            else {}
        )
        _add_named(definitions, "dataStore", xml_id=ids.get("dataStore", node.key), key=node.key, name=node.name, attributes=attributes)

    group_nodes = [node for node in document.nodes if node.node_type == "bpmnGroup"]
    # A group whose category identity was imported keeps that category; all
    # other groups share one stage category, created once when first needed.
    bound_categories = {
        binding.key for binding in document.xml_id_bindings if binding.category == "category"
    }
    shared_category: ElementTree.Element | None = None
    for node in sorted(group_nodes, key=lambda item: item.key):
        if _per_group_categories or node.key in bound_categories:
            category = _add_named(definitions, "category", xml_id=ids.get("category", node.key), key=node.key, name=node.category_value or node.name)
        else:
            if shared_category is None:
                ids.reserve("category", SHARED_STAGE_CATEGORY_KEY, _unused_xml_id(ids, SHARED_STAGE_CATEGORY_ID))
                shared_category = _add_named(
                    definitions,
                    "category",
                    xml_id=ids.get("category", SHARED_STAGE_CATEGORY_KEY),
                    key=SHARED_STAGE_CATEGORY_KEY,
                    name=SHARED_STAGE_CATEGORY_NAME,
                )
            category = shared_category
        category_value = ElementTree.SubElement(category, _bpmn("categoryValue"), {
            "id": ids.get("categoryValue", node.key),
            "value": node.category_value or node.name,
        })
        _set_key(category_value, node.key)

    participant_keys = [document.process.key, *[pool.key for pool in sorted(document.pools, key=lambda item: (item.order, item.key))]]
    needs_collaboration = bool(
        document.process.primary_participant_id
        or document.process.primary_participant_name
        or document.pools
        or any(flow.flow_kind == "message" for flow in document.flows)
        or document.conversations
    )
    collaboration: ElementTree.Element | None = None
    participant_ids: dict[str, str] = {}
    if needs_collaboration:
        collaboration = _add_named(
            definitions,
            "collaboration",
            xml_id=ids.get("collaboration", document.process.key),
            key=f"{document.process.key}:collaboration",
            name=document.collaboration_element_name or "",
        )
        for participant_key in participant_keys:
            pool = next((item for item in document.pools if item.key == participant_key), None)
            participant_id = ids.get("participant", participant_key)
            participant_ids[participant_key] = participant_id
            attributes: dict[str, str] = {}
            if pool is None or not pool.black_box:
                attributes["processRef"] = ids.get("process", participant_key)
            participant = _add_named(
                collaboration,
                "participant",
                xml_id=participant_id,
                key=participant_key,
                name=(
                    pool.name
                    if pool
                    else document.process.primary_participant_name or ""
                ),
                attributes=attributes,
            )
            _add_typed_binding(
                participant,
                "participantBinding",
                pool.participant_binding if pool else document.process.participant_binding,
            )

    process_elements: dict[str, ElementTree.Element] = {}
    node_elements: dict[str, ElementTree.Element] = {}
    nodes_by_key = {node.key: node for node in document.nodes}

    def node_xml_id(key: str) -> str:
        node = nodes_by_key.get(key)
        return ids.get(
            "activityIo" if node is not None and node.io_owner_key else "node",
            key,
        )

    def add_lane_set(
        parent: ElementTree.Element,
        *,
        participant_key: str,
        owner_subprocess_key: str | None,
    ) -> None:
        lanes = {
            lane.key: lane
            for lane in document.lanes
            if _lane_participant(document, lane.key) == participant_key
            and _lane_owner_subprocess(document, lane.key) == owner_subprocess_key
        }
        top_lanes = sorted(
            (lane for lane in lanes.values() if lane.parent_lane_key is None),
            key=lambda item: (item.order, item.key),
        )
        if not top_lanes:
            return
        owner_identity = owner_subprocess_key or f"{participant_key}:process"
        lane_set = _add_named(
            parent,
            "laneSet",
            xml_id=ids.get("laneSet", owner_identity),
            key=f"{owner_identity}:lanes",
        )

        def add_lane(parent_lane_set: ElementTree.Element, lane) -> None:
            lane_element = _add_named(
                parent_lane_set,
                "lane",
                xml_id=ids.get("lane", lane.key),
                key=lane.key,
                name=lane.name,
            )
            if lane.actor_binding is not None:
                actor_payload = json.dumps(
                    lane.actor_binding.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                actor_digest = hashlib.sha256(actor_payload.encode()).hexdigest()
                documentation = ElementTree.SubElement(
                    lane_element,
                    _bpmn("documentation"),
                    {"id": f"{lane_element.attrib['id']}_actor_binding_documentation"},
                )
                if lane.actor_binding.actor_kind in {"human", "agent"}:
                    primary = lane.actor_binding.primary_business_role
                    assert primary is not None
                    count = len(lane.actor_binding.application_roles)
                    prefix = (
                        "AI business role"
                        if lane.actor_binding.actor_kind == "agent"
                        else "Business role"
                    )
                    documentation.text = (
                        f"{prefix}: {primary.name}. "
                        f"Application roles: {count}."
                    )
                else:
                    actor = lane.actor_binding.non_human_actor
                    assert actor is not None
                    documentation.text = (
                        f"{lane.actor_binding.actor_kind.title()} actor: {actor.name}."
                    )
                actor_extensions = ElementTree.SubElement(
                    lane_element,
                    _bpmn("extensionElements"),
                )
                actor_element = ElementTree.SubElement(
                    actor_extensions,
                    _costruct("laneActorBinding"),
                    {
                        "encoding": "canonical-json",
                        "schemaVersion": "1",
                        "sha256": actor_digest,
                    },
                )
                actor_element.text = actor_payload
            for node in sorted(
                (
                    node for node in document.nodes
                    if node.lane_key == lane.key
                    and (
                        (
                            next(
                                (item.parent_subprocess_key for item in document.nodes if item.key == node.attached_to_key),
                                None,
                            )
                            if node.node_type == "bpmnBoundaryEvent"
                            else node.parent_subprocess_key
                        ) == owner_subprocess_key
                    )
                    and node.node_type not in {
                        "bpmnDataObject", "bpmnDataStore", "bpmnDataInput", "bpmnDataOutput",
                        "bpmnAnnotation", "bpmnGroup",
                    }
                ),
                key=lambda item: item.key,
            ):
                reference = ElementTree.SubElement(lane_element, _bpmn("flowNodeRef"))
                reference.text = ids.get("node", node.key)
            children = sorted(
                (item for item in lanes.values() if item.parent_lane_key == lane.key),
                key=lambda item: (item.order, item.key),
            )
            if children:
                child_lane_set = _add_named(
                    lane_element,
                    "childLaneSet",
                    xml_id=ids.get("laneSet", lane.key),
                    key=f"{lane.key}:children",
                )
                for child in children:
                    add_lane(child_lane_set, child)

        for lane in top_lanes:
            add_lane(lane_set, lane)

    for participant_key in participant_keys:
        pool = next((item for item in document.pools if item.key == participant_key), None)
        if pool and pool.black_box:
            continue
        process_attributes: dict[str, str] = {}
        if (
            participant_key == document.process.key
            and document.process.is_executable is not None
        ):
            process_attributes["isExecutable"] = (
                "true" if document.process.is_executable else "false"
            )
        elif participant_key != document.process.key:
            # Additional white-box pools are generated by the native model and
            # do not currently expose independent Process metadata.
            process_attributes["isExecutable"] = "false"
        process = _add_named(
            definitions,
            "process",
            xml_id=ids.get("process", participant_key),
            key=participant_key,
            name=(
                pool.name
                if pool
                else document.process.process_element_name or document.process.name
            ),
            attributes=process_attributes,
        )
        process_elements[participant_key] = process
        if participant_key == document.process.key:
            extension = ElementTree.SubElement(process, _bpmn("extensionElements"))
            _add_typed_binding(process, "processViewBinding", document.process.view_binding)
            _add_typed_binding(process, "processCatalogueBinding", document.process.catalogue_binding)
            canonical = ElementTree.SubElement(extension, _costruct("semanticDocument"), {
                "encoding": "canonical-json",
                "sha256": semantic_hash,
                "standardVersion": "2.0.2",
            })
            canonical.text = semantic_json
            canonical_di = ElementTree.SubElement(extension, _costruct("diagramDocument"), {
                "encoding": "canonical-json",
                "sha256": diagram_hash,
                "standardVersion": "2.0.2",
            })
            canonical_di.text = diagram_json
        add_lane_set(process, participant_key=participant_key, owner_subprocess_key=None)

    def add_node(node: BpmnNodeSpec, parent: ElementTree.Element) -> ElementTree.Element:
        attributes: dict[str, str] = {}
        if node.node_type == "bpmnBoundaryEvent":
            attributes["attachedToRef"] = ids.get("node", node.attached_to_key or "missing")
            attributes["cancelActivity"] = "true" if node.cancel_activity else "false"
        if node.node_type == "bpmnCallActivity" and node.called_element:
            # A typed semantic key names an in-document callable Process.  A
            # qualified QName (or another external value) is retained for an
            # explicitly imported callable element.
            attributes["calledElement"] = (
                ids.get("process", node.called_element)
                if node.called_element in participant_keys
                else node.called_element
            )
        if node.node_type in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"} and node.is_for_compensation:
            attributes["isForCompensation"] = "true"
        if node.node_type == "bpmnSubProcess" and node.triggered_by_event is not None:
            attributes["triggeredByEvent"] = "true" if node.triggered_by_event else "false"
        if node.node_type == "bpmnDataObject":
            backing_id = ids.get("dataObject", node.key)
            _add_named(parent, "dataObject", xml_id=backing_id, key=f"{node.key}:definition", name=node.name, attributes={"isCollection": "true" if node.collection else "false"})
            attributes["dataObjectRef"] = backing_id
        if node.node_type == "bpmnDataStore":
            attributes["dataStoreRef"] = ids.get("dataStore", node.key)
        if node.node_type in {"bpmnDataInput", "bpmnDataOutput"}:
            attributes["isCollection"] = "true" if node.collection else "false"
        if node.node_type == "bpmnGroup":
            attributes["categoryValueRef"] = ids.get("categoryValue", node.key)
        element = _add_named(
            parent,
            _node_tag(node),
            xml_id=node_xml_id(node.key),
            key=node.key,
            name="" if node.node_type in {"bpmnAnnotation", "bpmnGroup"} else node.name,
            attributes=attributes,
        )
        _add_typed_binding(element, "activityExecutionBinding", node.execution_binding)
        agent_binding = node.agent_binding
        if agent_binding is not None and agent_binding.schema_version in {1, 2}:
            agent_binding = agent_binding.model_copy(update={
                "human_review_activity_id": node_xml_id(
                    agent_binding.human_review_activity_id
                ),
                "manual_takeover_activity_id": node_xml_id(
                    agent_binding.manual_takeover_activity_id
                ),
                "failure_boundary_event_id": node_xml_id(
                    agent_binding.failure_boundary_event_id
                ),
            })
        _add_typed_binding(element, "agentActivityBinding", agent_binding)
        if node.node_type == "bpmnAnnotation":
            text = ElementTree.SubElement(element, _bpmn("text"))
            text.text = node.name
        if node.data_state:
            ElementTree.SubElement(element, _bpmn("dataState"), {"name": node.data_state})
        if node.node_type in {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent"}:
            _event_definition(element, node, ids, definition_refs)
        node_elements[node.key] = element
        return element

    def activity_items(owner_key: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        inputs: dict[str, str] = {}
        outputs: dict[str, str] = {}
        for flow in sorted(document.flows, key=lambda item: item.key):
            if not flow.activity_item_key:
                continue
            visible_item = nodes_by_key.get(flow.activity_item_key)
            if visible_item is not None and visible_item.io_owner_key == owner_key:
                continue
            if flow.flow_kind == "data_input" and flow.target_key == owner_key:
                inputs.setdefault(flow.activity_item_key, flow.name or flow.activity_item_key)
            elif flow.flow_kind == "data_output" and flow.source_key == owner_key:
                outputs.setdefault(flow.activity_item_key, flow.name or flow.activity_item_key)
        return sorted(inputs.items()), sorted(outputs.items())

    def add_io_specification(
        parent: ElementTree.Element,
        *,
        owner_key: str,
        io_nodes: list[BpmnNodeSpec],
    ) -> None:
        """Emit data inputs/outputs in their normative activity/callable container.

        ``dataInput`` and ``dataOutput`` are not flow elements.  Both a Process
        (through tCallableElement) and every Activity, including recursively
        nested sub-processes, own them through one ``ioSpecification``.
        """

        generated_inputs, generated_outputs = activity_items(owner_key)
        if not io_nodes and not generated_inputs and not generated_outputs:
            return
        io = _add_named(
            parent,
            "ioSpecification",
            xml_id=ids.get("ioSpecification", owner_key),
            key=f"{owner_key}:io",
        )
        for io_node in sorted(io_nodes, key=lambda item: item.key):
            add_node(io_node, io)
        for item_key, name in generated_inputs:
            _add_named(
                io,
                "dataInput",
                xml_id=ids.get("activityIo", item_key),
                key=item_key,
                name=name,
                attributes={"isCollection": "false", _costruct("visual"): "false"},
            )
        for item_key, name in generated_outputs:
            _add_named(
                io,
                "dataOutput",
                xml_id=ids.get("activityIo", item_key),
                key=item_key,
                name=name,
                attributes={"isCollection": "false", _costruct("visual"): "false"},
            )
        input_set = _add_named(
            io,
            "inputSet",
            xml_id=ids.get("inputSet", owner_key),
            key=f"{owner_key}:input-set",
        )
        for io_node in sorted(
            (item for item in io_nodes if item.node_type == "bpmnDataInput"),
            key=lambda item: item.key,
        ):
            reference = ElementTree.SubElement(input_set, _bpmn("dataInputRefs"))
            reference.text = node_xml_id(io_node.key)
        for item_key, _name in generated_inputs:
            reference = ElementTree.SubElement(input_set, _bpmn("dataInputRefs"))
            reference.text = ids.get("activityIo", item_key)
        output_set = _add_named(
            io,
            "outputSet",
            xml_id=ids.get("outputSet", owner_key),
            key=f"{owner_key}:output-set",
        )
        for io_node in sorted(
            (item for item in io_nodes if item.node_type == "bpmnDataOutput"),
            key=lambda item: item.key,
        ):
            reference = ElementTree.SubElement(output_set, _bpmn("dataOutputRefs"))
            reference.text = node_xml_id(io_node.key)
        for item_key, _name in generated_outputs:
            reference = ElementTree.SubElement(output_set, _bpmn("dataOutputRefs"))
            reference.text = ids.get("activityIo", item_key)

    def add_activity_contents(node: BpmnNodeSpec, element: ElementTree.Element) -> None:
        add_io_specification(
            element,
            owner_key=node.key,
            io_nodes=[
                item for item in document.nodes
                if item.io_owner_key == node.key
            ],
        )
        for performer in sorted(
            (item for item in document.performers if item.activity_key == node.key),
            key=lambda item: item.key,
        ):
            performer_element = _add_named(
                element,
                performer.performer_type,
                xml_id=ids.get("performer", performer.key),
                key=performer.key,
                name=performer.name,
            )
            if performer.resource_key:
                ref = ElementTree.SubElement(performer_element, _bpmn("resourceRef"))
                ref.text = ids.get("resource", performer.resource_key)
        _activity_markers(element, node, ids)

    for participant_key, process in process_elements.items():
        top_level = [
            node for node in document.nodes
            if _participant(document, node) == participant_key
            and node.parent_subprocess_key is None
            and node.io_owner_key is None
        ]
        # Data input/output belong to ioSpecification in normative BPMN.
        io_nodes = [node for node in top_level if node.node_type in {"bpmnDataInput", "bpmnDataOutput"}]
        add_io_specification(process, owner_key=participant_key, io_nodes=io_nodes)

        def add_node_tree(node: BpmnNodeSpec, parent: ElementTree.Element) -> None:
            element = add_node(node, parent)
            if node.node_type in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}:
                add_activity_contents(node, element)
            if node.node_type != "bpmnSubProcess":
                return
            add_lane_set(
                element,
                participant_key=_participant(document, node),
                owner_subprocess_key=node.key,
            )
            children = [
                item for item in document.nodes
                if item.parent_subprocess_key == node.key
                and item.io_owner_key is None
            ]
            nested_io = [
                item for item in children
                if item.node_type in {"bpmnDataInput", "bpmnDataOutput"}
            ]
            if nested_io:
                # Merge callable/subprocess IO nodes with any activity-owned
                # ItemAware endpoints into the one normative ioSpecification.
                existing_io = next((child for child in element if child.tag == _bpmn("ioSpecification")), None)
                if existing_io is not None:
                    element.remove(existing_io)
                add_io_specification(element, owner_key=node.key, io_nodes=nested_io)
            for child in sorted(
                (item for item in children if item not in nested_io), key=lambda item: item.key,
            ):
                add_node_tree(child, element)

        for node in sorted((item for item in top_level if item not in io_nodes), key=lambda item: item.key):
            add_node_tree(node, process)

    for flow in sorted(document.flows, key=lambda item: item.key):
        source = next((node for node in document.nodes if node.key == flow.source_key), None)
        target = next((node for node in document.nodes if node.key == flow.target_key), None)
        source_participant_id = participant_ids.get(flow.source_key)
        target_participant_id = participant_ids.get(flow.target_key)
        if (not source and not source_participant_id) or (not target and not target_participant_id):
            continue
        flow_id = ids.get("flow", flow.key)
        attributes = {
            "sourceRef": source_participant_id or node_xml_id(flow.source_key),
            "targetRef": target_participant_id or node_xml_id(flow.target_key),
        }
        if flow.flow_kind == "message":
            if collaboration is None:
                raise BpmnXmlCodecError("Message flow requires a collaboration")
            flow_element = _add_named(collaboration, "messageFlow", xml_id=flow_id, key=flow.key, name=flow.name, attributes=attributes)
        elif flow.flow_kind == "association":
            if source is None:
                raise BpmnXmlCodecError("Association source must be a typed process element")
            attributes["associationDirection"] = {"none": "None", "one": "One", "both": "Both"}[flow.association_direction]
            parent = process_elements[_participant(document, source)]
            flow_element = _add_named(parent, "association", xml_id=flow_id, key=flow.key, attributes=attributes)
        elif flow.flow_kind in {"data_input", "data_output"}:
            if source is None or target is None:
                raise BpmnXmlCodecError("Data association endpoints must be typed data/activity elements")
            activity_item = nodes_by_key.get(flow.activity_item_key or "")
            if activity_item is not None and activity_item.io_owner_key:
                activity = nodes_by_key.get(activity_item.io_owner_key)
                if activity is None:
                    raise BpmnXmlCodecError(
                        "A visible Activity IO item references a missing Activity owner"
                    )
            else:
                activity = target if flow.flow_kind == "data_input" else source
            parent = node_elements[activity.key]
            tag_name = "dataInputAssociation" if flow.flow_kind == "data_input" else "dataOutputAssociation"
            # tDataAssociation has no ``name`` attribute.  The display label is
            # retained in the canonical semantic sidecar and canvas edge only.
            flow_element = _add_named(parent, tag_name, xml_id=flow_id, key=flow.key)
            source_ref = ElementTree.SubElement(flow_element, _bpmn("sourceRef"))
            target_ref = ElementTree.SubElement(flow_element, _bpmn("targetRef"))
            if activity_item is not None:
                source_ref.text = node_xml_id(flow.source_key)
                target_ref.text = node_xml_id(flow.target_key)
            elif flow.flow_kind == "data_input":
                source_ref.text = ids.get("node", flow.source_key)
                target_ref.text = ids.get(
                    "activityIo", flow.activity_item_key or "missing",
                )
            else:
                source_ref.text = ids.get(
                    "activityIo", flow.activity_item_key or "missing",
                )
                target_ref.text = ids.get("node", flow.target_key)
            parent.remove(flow_element)
            later_tags = {
                _bpmn("resourceRole"), _bpmn("performer"), _bpmn("humanPerformer"), _bpmn("potentialOwner"),
                _bpmn("loopCharacteristics"), _bpmn("standardLoopCharacteristics"),
                _bpmn("multiInstanceLoopCharacteristics"),
            }
            if flow.flow_kind == "data_input":
                later_tags.add(_bpmn("dataOutputAssociation"))
            insert_at = next((index for index, child in enumerate(parent) if child.tag in later_tags), len(parent))
            parent.insert(insert_at, flow_element)
        else:
            if source is None:
                raise BpmnXmlCodecError("Sequence flow source must be a typed flow node")
            container = source.parent_subprocess_key
            parent = node_elements[container] if container else process_elements[_participant(document, source)]
            flow_element = _add_named(parent, "sequenceFlow", xml_id=flow_id, key=flow.key, name=flow.name, attributes=attributes)
            if flow.condition:
                expression_attributes = {_tag(XSI_NS, "type"): "bpmn:tFormalExpression"}
                if flow.condition_language:
                    expression_attributes["language"] = flow.condition_language
                expression = ElementTree.SubElement(
                    flow_element,
                    _bpmn("conditionExpression"),
                    expression_attributes,
                )
                expression.text = flow.condition
            if flow.is_default:
                node_elements[source.key].set("default", flow_id)

    if collaboration is not None:
        correlations_by_key = {item.key: item for item in document.correlations}
        assigned_correlations: set[str] = set()
        conversation_elements: dict[str, ElementTree.Element] = {}
        pending_conversations = {
            item.key: item for item in document.conversations
        }
        while pending_conversations:
            ready = sorted(
                (
                    item for item in pending_conversations.values()
                    if item.parent_subconversation_key is None
                    or item.parent_subconversation_key in conversation_elements
                ),
                key=lambda item: item.key,
            )
            if not ready:
                raise ValueError("Conversation containment has a missing parent or cycle")
            conversation = ready[0]
            attributes = {"calledCollaborationRef": conversation.called_collaboration_ref} if conversation.called_collaboration_ref else {}
            conversation_element = _add_named(
                (
                    conversation_elements[conversation.parent_subconversation_key]
                    if conversation.parent_subconversation_key else collaboration
                ),
                conversation.conversation_type,
                xml_id=ids.get("conversation", conversation.key),
                key=conversation.key,
                name=conversation.name,
                attributes=attributes,
            )
            for participant_key in conversation.participant_keys:
                ref = ElementTree.SubElement(conversation_element, _bpmn("participantRef"))
                ref.text = participant_ids[participant_key]
            for flow_key in conversation.message_flow_keys:
                ref = ElementTree.SubElement(conversation_element, _bpmn("messageFlowRef"))
                ref.text = ids.get("flow", flow_key)
            for correlation_key in conversation.correlation_keys:
                correlation = correlations_by_key[correlation_key]
                _add_named(
                    conversation_element,
                    "correlationKey",
                    xml_id=ids.get("conversationCorrelation", f"{conversation.key}:{correlation.key}"),
                    key=correlation.key,
                    name=correlation.name,
                )
                assigned_correlations.add(correlation_key)
            conversation_elements[conversation.key] = conversation_element
            pending_conversations.pop(conversation.key)
        for correlation in sorted(
            (item for item in document.correlations if item.key not in assigned_correlations),
            key=lambda item: item.key,
        ):
            _add_named(collaboration, "correlationKey", xml_id=ids.get("correlation", correlation.key), key=correlation.key, name=correlation.name)
        for link in sorted(document.conversation_links, key=lambda item: item.key):
            _add_named(
                collaboration,
                "conversationLink",
                xml_id=ids.get("conversationLink", link.key),
                key=link.key,
                attributes={
                    "sourceRef": participant_ids[link.participant_key],
                    "targetRef": ids.get("conversation", link.conversation_key),
                },
            )

    elements_by_key: dict[str, list[ElementTree.Element]] = {}
    for element in definitions.iter():
        key = element.attrib.get(_costruct("key"))
        if key:
            elements_by_key.setdefault(key, []).append(element)

    expected_native_tag: dict[str, str] = {
        document.process.key: "process",
        **{pool.key: "participant" for pool in document.pools},
        **{lane.key: "lane" for lane in document.lanes},
        **{node.key: _node_tag(node) for node in document.nodes},
        **{
            flow.key: (
                "messageFlow" if flow.flow_kind == "message" else
                "association" if flow.flow_kind == "association" else
                "dataInputAssociation" if flow.flow_kind == "data_input" else
                "dataOutputAssociation" if flow.flow_kind == "data_output" else
                "sequenceFlow"
            )
            for flow in document.flows
        },
        **{message.key: "message" for message in document.messages},
        **{resource.key: "resource" for resource in document.resources},
        **{performer.key: performer.performer_type for performer in document.performers},
        **{conversation.key: conversation.conversation_type for conversation in document.conversations},
        **{link.key: "conversationLink" for link in document.conversation_links},
        **{
            flow.activity_item_key: (
                "dataInput" if flow.flow_kind == "data_input" else "dataOutput"
            )
            for flow in document.flows
            if flow.activity_item_key is not None
        },
    }

    def native_anchor(key: str) -> ElementTree.Element | None:
        expected = expected_native_tag.get(key)
        candidates = elements_by_key.get(key, [])
        if expected:
            return next((item for item in candidates if item.tag == _bpmn(expected)), None)
        return candidates[0] if candidates else None

    xsd_registry = normative_xsd_registry()
    from .validator import _server_owned_native_attributes

    bound_attributes: set[tuple[str, str, str]] = set()
    for binding in document.native_attribute_bindings:
        target = native_anchor(binding.target_key)
        if target is None:
            raise BpmnXmlCodecError(f"Native attribute binding target {binding.target_key!r} was not emitted")
        owned_attributes = _server_owned_native_attributes(document, binding.target_key)
        for attribute in binding.attributes:
            identity = (binding.target_key, attribute.namespace, attribute.local_name)
            if identity in bound_attributes:
                raise BpmnXmlCodecError(
                    f"Native attribute {attribute.local_name!r} on {binding.target_key!r} is assigned more than once"
                )
            bound_attributes.add(identity)
            if attribute.namespace:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} must be unqualified for {_local_name(target.tag)!r}"
                )
            if attribute.local_name in owned_attributes:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} is owned by the typed BPMN model"
                )
            rule = xsd_registry.attribute_rule(
                element_qname=target.tag,
                namespace=attribute.namespace,
                local_name=attribute.local_name,
            )
            if rule is None:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} is not declared for {_local_name(target.tag)!r} by the pinned XSD registry"
                )
            value_error = xsd_registry.attribute_value_error(rule, attribute.value)
            if value_error:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} on {_local_name(target.tag)!r} {value_error}"
                )
            target.set(attribute.local_name, attribute.value)

    def append_semantic_element(
        parent: ElementTree.Element,
        spec,
        *,
        parent_type_qname: str | None = None,
    ) -> None:
        if spec.namespace != CAPABILITY_BPMN_MODEL_NS:
            raise BpmnXmlCodecError("Semantic pass-through elements must use the BPMN 2.0 model namespace")
        capability = element_capability(spec.local_name)
        if capability is None or capability.classification in {"excluded_choreography", "native"}:
            raise BpmnXmlCodecError(f"BPMN pass-through element {spec.local_name!r} is not allowed")
        child_qname = _tag(spec.namespace, spec.local_name)
        resolved = xsd_registry.resolve_child(
            parent_element_qname=parent.tag,
            parent_type_qname=parent_type_qname,
            child_element_qname=child_qname,
        )
        if resolved is None:
            raise BpmnXmlCodecError(
                f"BPMN element {spec.local_name!r} is not permitted below {_local_name(parent.tag)!r} by the pinned XSD grammar"
            )
        if resolved.abstract:
            raise BpmnXmlCodecError(
                f"BPMN element {spec.local_name!r} resolves to an abstract XSD declaration/type"
            )
        attributes: dict[str, str] = {}
        for attribute in spec.attributes:
            if attribute.namespace:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} must be unqualified for BPMN element {spec.local_name!r}"
                )
            rule = xsd_registry.attribute_rule(
                type_qname=resolved.type_qname,
                namespace=attribute.namespace,
                local_name=attribute.local_name,
            )
            if rule is None:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} is not declared for BPMN element {spec.local_name!r} in this XSD context"
                )
            value_error = xsd_registry.attribute_value_error(rule, attribute.value)
            if value_error:
                raise BpmnXmlCodecError(
                    f"Attribute {attribute.local_name!r} on {spec.local_name!r} {value_error}"
                )
            attributes[attribute.local_name] = attribute.value
        element = ElementTree.SubElement(parent, child_qname, attributes)
        element.text = spec.text
        for child in spec.children:
            append_semantic_element(element, child, parent_type_qname=resolved.type_qname)

    for extension in document.semantic_extensions:
        if extension.anchor_key == "definitions":
            anchor = definitions
        elif extension.anchor_key == "collaboration":
            anchor = collaboration
        else:
            anchor = native_anchor(extension.anchor_key)
        if anchor is None:
            raise BpmnXmlCodecError(f"Semantic extension anchor {extension.anchor_key!r} was not emitted")
        append_semantic_element(anchor, extension.element)

    flow_element_tags = {
        _bpmn(name) for name in (
            "startEvent", "endEvent", "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent",
            "task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask",
            "receiveTask", "subProcess", "adHocSubProcess", "transaction", "callActivity", "exclusiveGateway",
            "parallelGateway", "inclusiveGateway", "eventBasedGateway", "complexGateway", "dataObject",
            "dataObjectReference", "dataStoreReference", "sequenceFlow",
        )
    }
    artifact_tags = {_bpmn("textAnnotation"), _bpmn("group"), _bpmn("association")}

    def reorder_flow_container(container: ElementTree.Element, *, subprocess: bool) -> None:
        original = list(container)
        prefix_tags = {
            _bpmn("extensionElements"): 0,
            _bpmn("ioSpecification"): 1,
            _bpmn("ioBinding"): 2,
            _bpmn("auditing"): 3,
            _bpmn("monitoring"): 4,
            _bpmn("property"): 5,
        }
        activity_base_tags = {
            _bpmn("dataInputAssociation"): 6,
            _bpmn("dataOutputAssociation"): 7,
            _bpmn("resourceRole"): 8,
            _bpmn("performer"): 8,
            _bpmn("humanPerformer"): 8,
            _bpmn("potentialOwner"): 8,
            _bpmn("loopCharacteristics"): 9,
            _bpmn("standardLoopCharacteristics"): 9,
            _bpmn("multiInstanceLoopCharacteristics"): 9,
        }

        def priority(child: ElementTree.Element) -> int:
            if child.tag in prefix_tags:
                return prefix_tags[child.tag]
            if subprocess and child.tag in activity_base_tags:
                return activity_base_tags[child.tag]
            if child.tag == _bpmn("laneSet"):
                return 10
            if child.tag in flow_element_tags:
                return 11
            if child.tag in artifact_tags:
                return 12
            if child.tag in {_bpmn("resourceRole"), _bpmn("performer"), _bpmn("humanPerformer"), _bpmn("potentialOwner")}:
                return 13
            if child.tag == _bpmn("correlationSubscription"):
                return 14
            if child.tag == _bpmn("supports"):
                return 15
            return 16

        for child in original:
            container.remove(child)
        for _index, child in sorted(enumerate(original), key=lambda pair: (priority(pair[1]), pair[0])):
            container.append(child)

    for process in process_elements.values():
        reorder_flow_container(process, subprocess=False)
    subprocesses = {node.key: node for node in document.nodes if node.node_type == "bpmnSubProcess"}
    subprocess_depth: dict[str, int] = {}
    for key, node in subprocesses.items():
        depth = 0
        cursor = node
        seen: set[str] = set()
        while cursor.parent_subprocess_key and cursor.parent_subprocess_key in subprocesses and cursor.key not in seen:
            seen.add(cursor.key)
            depth += 1
            cursor = subprocesses[cursor.parent_subprocess_key]
        subprocess_depth[key] = depth
    for key in sorted(subprocesses, key=lambda item: (-subprocess_depth[item], item)):
        if key in node_elements:
            reorder_flow_container(node_elements[key], subprocess=True)

    if collaboration is not None:
        collaboration_order = {
            "extensionElements": 0,
            "participant": 1,
            "messageFlow": 2,
            "association": 3,
            "group": 3,
            "textAnnotation": 3,
            "conversation": 4,
            "subConversation": 4,
            "callConversation": 4,
            "conversationAssociation": 5,
            "participantAssociation": 6,
            "messageFlowAssociation": 7,
            "correlationKey": 8,
            "choreographyRef": 9,
            "conversationLink": 10,
        }
        original = list(collaboration)
        for child in original:
            collaboration.remove(child)
        for _index, child in sorted(
            enumerate(original), key=lambda pair: (collaboration_order.get(_local_name(pair[1].tag), 99), pair[0]),
        ):
            collaboration.append(child)

    diagram = ElementTree.SubElement(definitions, _tag(BPMN_DI_NS, "BPMNDiagram"), {"id": ids.get("diagram", document.process.key)})
    plane_ref = ids.get("collaboration", document.process.key) if collaboration is not None else ids.get("process", document.process.key)
    plane = ElementTree.SubElement(diagram, _tag(BPMN_DI_NS, "BPMNPlane"), {
        "id": ids.get("plane", document.process.key),
        "bpmnElement": plane_ref,
    })

    def add_shape(
        key: str,
        bpmn_element_id: str,
        *,
        horizontal: bool = False,
        expanded: bool = False,
    ) -> None:
        geometry = layout.participants.get(key) if horizontal else None
        geometry = geometry or layout.nodes.get(key)
        if not geometry:
            return
        attributes = {"id": ids.get("shape", key), "bpmnElement": bpmn_element_id}
        if horizontal:
            attributes["isHorizontal"] = "true"
        if expanded:
            attributes["isExpanded"] = "true"
        shape = ElementTree.SubElement(plane, _tag(BPMN_DI_NS, "BPMNShape"), attributes)
        ElementTree.SubElement(shape, _tag(OMG_DC_NS, "Bounds"), {
            "x": _number(geometry.x), "y": _number(geometry.y),
            "width": _number(geometry.width), "height": _number(geometry.height),
        })

    if collaboration is not None:
        add_shape(document.process.key, participant_ids[document.process.key], horizontal=True)
        for pool in document.pools:
            add_shape(pool.key, participant_ids[pool.key], horizontal=True)
    for lane in document.lanes:
        add_shape(lane.key, ids.get("lane", lane.key), horizontal=True)
    for node in document.nodes:
        add_shape(
            node.key,
            node_xml_id(node.key),
            expanded=node.node_type == "bpmnSubProcess",
        )
    for conversation in document.conversations:
        add_shape(conversation.key, ids.get("conversation", conversation.key))

    def add_edge(key: str, bpmn_element_id: str, source_key: str, target_key: str, route) -> None:
        edge = ElementTree.SubElement(plane, _tag(BPMN_DI_NS, "BPMNEdge"), {
            "id": ids.get("edge", key), "bpmnElement": bpmn_element_id,
        })
        source = layout.participants.get(source_key) or layout.nodes[source_key]
        target = layout.participants.get(target_key) or layout.nodes[target_key]
        points = [
            (
                (route.source_point.x, route.source_point.y)
                if route.source_point is not None
                else _geometry_port_point(source, route.source_port, route.source_offset)
            ),
            *[(point.x, point.y) for point in route.waypoints],
            (
                (route.target_point.x, route.target_point.y)
                if route.target_point is not None
                else _geometry_port_point(target, route.target_port, route.target_offset)
            ),
        ]
        for x, y in points:
            ElementTree.SubElement(edge, _tag(OMG_DI_NS, "waypoint"), {"x": _number(x), "y": _number(y)})

    for flow in document.flows:
        route = layout.flows.get(flow.key)
        if route:
            add_edge(flow.key, ids.get("flow", flow.key), flow.source_key, flow.target_key, route)
    for link in document.conversation_links:
        route = layout.conversation_links.get(link.key)
        if route:
            add_edge(link.key, ids.get("conversationLink", link.key), link.participant_key, link.conversation_key, route)

    ElementTree.indent(definitions, space="  ")
    xml = ElementTree.tostring(definitions, encoding="unicode", xml_declaration=True, short_empty_elements=True)
    return BpmnCanonicalXml(
        xml=xml,
        semantic_sha256=semantic_hash,
        diagram_sha256=diagram_hash,
        element_ids=dict(sorted(ids.values.items())),
        semantic_document=semantic_document,
        document=document,
    )


def parse_bpmn_document(xml: str | bytes) -> BpmnProcessDocument:
    """Losslessly parse XML emitted by :func:`serialize_bpmn_document`.

    Third-party BPMN import is intentionally a separate adapter because it must
    reconcile arbitrary diagrams and unsupported extensions.  Native canonical
    XML is fail-closed: the sidecar is only a corroborating index.  The standard
    BPMN model and DI body must be exactly what that semantic document emits.
    """

    raw = xml.encode() if isinstance(xml, str) else xml
    if b"<!DOCTYPE" in raw[:10_000].upper() or b"<!ENTITY" in raw[:10_000].upper():
        raise BpmnXmlCodecError("DOCTYPE and entity declarations are not accepted")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise BpmnXmlCodecError(f"BPMN XML is not well formed: {error}") from error
    canonical = root.find(f".//{_bpmn('process')}/{_bpmn('extensionElements')}/{_costruct('semanticDocument')}")
    if canonical is None or canonical.text is None:
        raise BpmnXmlCodecError("Costruct canonical semanticDocument extension is missing")
    semantic_json = canonical.text
    expected_hash = canonical.attrib.get("sha256", "")
    actual_hash = hashlib.sha256(semantic_json.encode()).hexdigest()
    if expected_hash != actual_hash:
        raise BpmnXmlCodecError("Canonical semanticDocument digest does not match")
    try:
        payload = json.loads(semantic_json)
        semantic_document = BpmnProcessDocument.model_validate(payload).model_copy(update={"diagram": None})
    except (json.JSONDecodeError, ValidationError) as error:
        raise BpmnXmlCodecError(f"Canonical semanticDocument is invalid: {error}") from error
    canonical_di = root.find(f".//{_bpmn('process')}/{_bpmn('extensionElements')}/{_costruct('diagramDocument')}")
    if canonical_di is None or canonical_di.text is None:
        raise BpmnXmlCodecError("Costruct canonical diagramDocument extension is missing")
    diagram_json = canonical_di.text
    if canonical_di.attrib.get("sha256", "") != hashlib.sha256(diagram_json.encode()).hexdigest():
        raise BpmnXmlCodecError("Canonical diagramDocument digest does not match")
    try:
        diagram = BpmnDiagramSpec.model_validate(json.loads(diagram_json))
    except (json.JSONDecodeError, ValidationError) as error:
        raise BpmnXmlCodecError(f"Canonical diagramDocument is invalid: {error}") from error
    document = semantic_document.model_copy(update={"diagram": diagram}, deep=True)
    layout = layout_document(document)
    expected_root = ElementTree.fromstring(serialize_bpmn_document(document, layout).xml.encode())
    if _xml_structure(root) != _xml_structure(expected_root) and not (
        any(node.node_type == "bpmnGroup" for node in document.nodes)
        and _xml_structure(root) == _xml_structure(ElementTree.fromstring(
            serialize_bpmn_document(document, layout, _per_group_categories=True).xml.encode()
        ))
    ):
        raise BpmnXmlCodecError(
            "Canonical BPMN model/DI body does not match the corroborating semanticDocument"
        )
    return document


def _xml_structure(element: ElementTree.Element) -> tuple:
    """Canonical structural fingerprint independent of formatting/prefix choice."""

    text = element.text or ""
    if not text.strip():
        text = ""
    tail = element.tail or ""
    if not tail.strip():
        tail = ""
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        text,
        tail,
        tuple(_xml_structure(child) for child in element),
    )


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return format(value, ".6f").rstrip("0").rstrip(".")


def _geometry_port_point(
    geometry,
    port: str,
    offset: float = 0.5,
) -> tuple[float, float]:
    if port == "left":
        return geometry.x, geometry.y + geometry.height * offset
    if port == "right":
        return geometry.x + geometry.width, geometry.y + geometry.height * offset
    if port == "top":
        return geometry.x + geometry.width * offset, geometry.y
    return geometry.x + geometry.width * offset, geometry.y + geometry.height
