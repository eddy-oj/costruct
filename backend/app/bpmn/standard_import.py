"""Fail-closed adapter from standard BPMN XML/DI to the native BPMN domain.

This is deliberately an operational import adapter, not a claim that every
Process Modeling XSD particle has a typed canvas representation.  It accepts
the native visual families below, preserves supplied DI coordinates/routes,
and rejects any semantic construct it would otherwise drop.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from xml.etree import ElementTree

from lxml import etree
from pydantic import TypeAdapter, ValidationError

from .schemas import (
    BpmnConversationLinkSpec,
    BpmnConversationSpec,
    BpmnDiagramEdgeSpec,
    BpmnDiagramShapeSpec,
    BpmnDiagramSpec,
    BpmnDiagramXmlIdBinding,
    BpmnEventDefinitionSpec,
    BpmnFlowSpec,
    BpmnLaneInference,
    BpmnLaneActorBindingV1,
    BpmnLaneActorSourceReference,
    BpmnParticipantBindingV1,
    BpmnActivityExecutionBindingV1,
    BpmnAgentActivityBinding,
    BpmnProcessViewBindingV1,
    BpmnLaneSpec,
    BpmnMessageSpec,
    BpmnNativeAttributeBinding,
    BpmnNodeSpec,
    BpmnNormativeProjectionBinding,
    BpmnNormativeProjectionSelection,
    BpmnPoint,
    BpmnPoolSpec,
    BpmnProcessDocument,
    BpmnProcessSpec,
    BpmnXmlAttributeSpec,
    BpmnXmlIdBinding,
)
from .reference_integrity import reference_site_manifest
from .semantic_rules import (
    embedded_subprocess_direct_io_rule,
    semantic_rule_applies_to_native_child,
)
from .normative_codec import (
    normative_graph_sha256,
    parse_bpmn_normative_document,
    safe_bpmn_xml_root,
    serialize_bpmn_normative_document,
)
from .normative_document import BpmnNormativeDocumentV1
from .layout import layout_document
from .validator import _server_owned_native_attributes
from .xml_codec import (
    BpmnXmlCodecError,
    canonical_semantic_document,
    parse_bpmn_document,
    serialize_bpmn_document,
)
from .xsd_registry import normative_xsd_registry, split_clark


MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
COSTRUCT_NS = "https://costruct.app/schema/bpmn/1.0"
LANE_ACTOR_BINDING_NAMESPACES = {COSTRUCT_NS}
MAX_NORMATIVE_PROJECTION_VIEWS = 64
MAX_IMPLICIT_PROJECTION_ATTEMPTS = 8


def _tag(namespace: str, local_name: str) -> str:
    return f"{{{namespace}}}{local_name}"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _typed_binding(element: ElementTree.Element, local_name: str, model):
    extension = element.find(_tag(MODEL_NS, "extensionElements"))
    elements = [] if extension is None else [
        item for item in extension
        if _local_name(item.tag) == local_name
        and item.tag.removeprefix("{").split("}", 1)[0] in LANE_ACTOR_BINDING_NAMESPACES
    ]
    if not elements:
        return None
    if len(elements) != 1:
        raise BpmnXmlCodecError(f"A BPMN element may contain only one typed {local_name}")
    binding_element = elements[0]
    unexpected = set(binding_element.attrib) - {"encoding", "schemaVersion", "sha256"}
    if unexpected:
        raise BpmnXmlCodecError(
            "The lane actor binding contains unsupported attributes: "
            + ", ".join(sorted(unexpected))
        )
    if binding_element.attrib.get("encoding") != "canonical-json":
        raise BpmnXmlCodecError(f"The {local_name} must use canonical-json encoding")
    payload = binding_element.text or ""
    expected_digest = binding_element.attrib.get("sha256", "")
    actual_digest = hashlib.sha256(payload.encode()).hexdigest()
    if expected_digest != actual_digest:
        raise BpmnXmlCodecError(f"The {local_name} digest does not match its content")
    try:
        decoded = json.loads(payload)
        declared_version = binding_element.attrib.get("schemaVersion")
        if str(decoded.get("schema_version")) != declared_version:
            raise BpmnXmlCodecError(
                f"The {local_name} schema version does not match its content"
            )
        validated_payload = decoded
        legacy_implementation_state = None
        if (
            local_name == "agentActivityBinding"
            and decoded.get("schema_version") == 3
            and "implementation_state" in decoded
        ):
            legacy_implementation_state = decoded["implementation_state"]
            if legacy_implementation_state not in {
                "design-only",
                "binding-incomplete",
                "executable",
            }:
                raise BpmnXmlCodecError(
                    "The agentActivityBinding contains an unsupported legacy implementation state"
                )
            validated_payload = {
                key: value
                for key, value in decoded.items()
                if key != "implementation_state"
            }
        binding = (
            model.model_validate(validated_payload)
            if hasattr(model, "model_validate")
            else TypeAdapter(model).validate_python(validated_payload)
        )
    except (json.JSONDecodeError, ValidationError) as error:
        raise BpmnXmlCodecError(f"The {local_name} is invalid: {error}") from error
    canonical_binding = binding.model_dump(mode="json")
    if local_name == "laneActorBinding":
        # Role kind and accountable-role linkage were added for explicit AI
        # business roles. Preserve canonical reads of earlier human and system
        # lane bindings while requiring the fields on every new agent binding.
        if "supported_business_role_key" not in decoded:
            canonical_binding.pop("supported_business_role_key", None)
        decoded_role = decoded.get("primary_business_role")
        canonical_role = canonical_binding.get("primary_business_role")
        if isinstance(decoded_role, dict) and isinstance(canonical_role, dict) and "kind" not in decoded_role:
            canonical_role.pop("kind", None)
        decoded_application_roles = decoded.get("application_roles") or []
        canonical_application_roles = canonical_binding.get("application_roles") or []
        for decoded_application_role, canonical_application_role in zip(
            decoded_application_roles,
            canonical_application_roles,
            strict=True,
        ):
            if "source_reference" not in decoded_application_role:
                canonical_application_role.pop("source_reference", None)
    if local_name == "agentActivityBinding" and decoded.get("schema_version") == 2:
        # Version 2 gained exact release contracts after its initial publication.
        # Preserve canonical reads of earlier version-2 documents while validating
        # every successor field whenever it is present.
        for optional_key in (
            "input_definition_releases",
            "output_contract",
            "evaluation_release",
            "tool_policy",
            "takeover_procedure",
        ):
            if optional_key not in decoded:
                canonical_binding.pop(optional_key, None)
    if legacy_implementation_state is not None:
        # Accept previously saved v3 XML, but discard the task-level state from
        # the parsed model so the next save emits classification metadata only.
        canonical_binding["implementation_state"] = legacy_implementation_state
    canonical_payload = json.dumps(
        canonical_binding,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    if payload != canonical_payload:
        raise BpmnXmlCodecError(f"The {local_name} JSON is not canonical")
    return binding


def _lane_actor_binding(lane: ElementTree.Element) -> BpmnLaneActorBindingV1 | None:
    return _typed_binding(lane, "laneActorBinding", BpmnLaneActorBindingV1)


def _participant_binding(element: ElementTree.Element) -> BpmnParticipantBindingV1 | None:
    return _typed_binding(element, "participantBinding", BpmnParticipantBindingV1)


def _activity_execution_binding(element: ElementTree.Element) -> BpmnActivityExecutionBindingV1 | None:
    return _typed_binding(element, "activityExecutionBinding", BpmnActivityExecutionBindingV1)


def _agent_activity_binding(element: ElementTree.Element) -> BpmnAgentActivityBinding | None:
    return _typed_binding(element, "agentActivityBinding", BpmnAgentActivityBinding)


def _process_view_binding(element: ElementTree.Element) -> BpmnProcessViewBindingV1 | None:
    return _typed_binding(element, "processViewBinding", BpmnProcessViewBindingV1)


def _process_catalogue_binding(element: ElementTree.Element):
    from .schemas import BpmnProcessCatalogueBindingV1
    return _typed_binding(element, "processCatalogueBinding", BpmnProcessCatalogueBindingV1)


def _local_ref(value: str | None) -> str | None:
    if not value:
        return None
    return value.rsplit(":", 1)[-1]


def _optional_xsd_boolean_attribute(
    element: ElementTree.Element,
    local_name: str,
) -> bool | None:
    """Parse an optional xsd:boolean without conflating omission and false."""

    raw = element.attrib.get(local_name)
    if raw is None:
        return None
    value = raw.strip()
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    raise BpmnXmlCodecError(
        f"{_local_name(element.tag)} attribute {local_name!r} is not a valid xsd:boolean"
    )


class _Keys:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.used: set[str] = set()

    def get(self, xml_id: str) -> str:
        if xml_id in self.values:
            return self.values[xml_id]
        candidate = re.sub(r"[^A-Za-z0-9_.:-]+", "_", xml_id).strip("_.:-")
        if not candidate or not candidate[0].isalnum():
            candidate = f"id_{candidate or 'element'}"
        candidate = candidate[:100]
        base = candidate
        if candidate in self.used:
            suffix = hashlib.sha256(xml_id.encode()).hexdigest()[:8]
            candidate = f"{base[:91]}_{suffix}"
        index = 2
        while candidate in self.used:
            suffix = f"_{index}"
            candidate = f"{base[:100 - len(suffix)]}{suffix}"
            index += 1
        self.used.add(candidate)
        self.values[xml_id] = candidate
        return candidate


@dataclass(frozen=True, slots=True)
class _Bounds:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class _ActivityIoProjection:
    key: str
    owner_key: str
    direction: str
    element: ElementTree.Element
    visible: bool


@dataclass(frozen=True, slots=True)
class BpmnNormativeProjectionResult:
    """Deterministic native/canvas projection of one normative graph."""

    document: BpmnProcessDocument
    selection: BpmnNormativeProjectionSelection
    occurrence_bindings: tuple[BpmnNormativeProjectionBinding, ...]


@dataclass(frozen=True, slots=True)
class BpmnNormativeProjectionView:
    """One selectable BPMNDiagram projection backed by graph occurrences."""

    process_occurrence_key: str
    process_xml_id: str
    diagram_occurrence_key: str
    diagram_xml_id: str | None
    plane_occurrence_key: str
    plane_xml_id: str | None
    collaboration_occurrence_key: str | None = None
    collaboration_xml_id: str | None = None
    primary_participant_occurrence_key: str | None = None
    primary_participant_xml_id: str | None = None
    process_name: str | None = None
    diagram_name: str | None = None
    collaboration_name: str | None = None
    primary_participant_name: str | None = None
    projection_scope: str = "process"
    participating_process_xml_ids: tuple[str, ...] = ()
    participant_xml_ids: tuple[str, ...] = ()
    fidelity: str = "exact"
    view_token: str = ""


class BpmnProjectionViewBudgetError(BpmnXmlCodecError):
    """The bounded native adapter cannot safely enumerate/project more views."""

    code = "bpmn_projection_view_budget_exceeded"

    def __init__(
        self,
        message: str,
        *,
        available_views: Sequence[BpmnNormativeProjectionView] = (),
    ) -> None:
        super().__init__(message)
        self.available_views = tuple(available_views)


def normative_projection_views(
    document: BpmnNormativeDocumentV1,
) -> tuple[BpmnNormativeProjectionView, ...]:
    """Enumerate selectable process or collaboration views in graph order."""

    by_key = {item.key: item for item in document.occurrences}
    authority_sha256 = normative_graph_sha256(document)

    def view_token(
        process_key: str,
        diagram_key: str,
        plane_key: str,
        collaboration_key: str | None = None,
        participant_key: str | None = None,
    ) -> str:
        payload = "\0".join((
            "bpmn-normative-view-v1",
            authority_sha256,
            process_key,
            diagram_key,
            plane_key,
            collaboration_key or "",
            participant_key or "",
        ))
        return "bpmn-view-v1:" + hashlib.sha256(payload.encode()).hexdigest()

    def target_key(occurrence, local_name: str) -> str | None:
        values = [
            attribute.value
            for attribute in occurrence.attributes
            if attribute.name.namespace == ""
            and attribute.name.local_name == local_name
        ]
        if len(values) != 1 or len(values[0].resolved_occurrence_keys) != 1:
            return None
        return values[0].resolved_occurrence_keys[0]

    processes = [
        item for item in document.occurrences
        if item.parent_key == document.definitions_key
        and item.name.clark_name == _tag(MODEL_NS, "process")
        and item.xml_id is not None
    ]
    process_keys = {item.key for item in processes}

    def owning_process_key(occurrence_key: str) -> str | None:
        """Return the direct Definitions-owned Process for one occurrence."""

        cursor = by_key.get(occurrence_key)
        while cursor is not None and cursor.parent_key is not None:
            if cursor.key in process_keys:
                return cursor.key
            cursor = by_key.get(cursor.parent_key)
        return cursor.key if cursor is not None and cursor.key in process_keys else None
    collaborations = {
        item.key: item for item in document.occurrences
        if item.parent_key == document.definitions_key
        and item.name.clark_name == _tag(MODEL_NS, "collaboration")
    }
    process_participants: dict[
        str,
        list[tuple[str, str, str | None]],
    ] = defaultdict(list)
    for collaboration_key, collaboration in collaborations.items():
        for child_key in collaboration.child_keys:
            participant = by_key[child_key]
            if participant.name.clark_name != _tag(MODEL_NS, "participant"):
                continue
            process_key = target_key(participant, "processRef")
            if process_key in process_keys:
                process_participants[collaboration_key].append(
                    (process_key, participant.key, participant.xml_id)
                )

    result: list[BpmnNormativeProjectionView] = []

    def append_view(view: BpmnNormativeProjectionView) -> None:
        if len(result) >= MAX_NORMATIVE_PROJECTION_VIEWS:
            raise BpmnProjectionViewBudgetError(
                "The BPMN document exceeds the bounded native projection-view "
                f"profile of {MAX_NORMATIVE_PROJECTION_VIEWS} views.",
                available_views=result,
            )
        result.append(view)

    for diagram_key in document.di_root_keys:
        diagram = by_key[diagram_key]
        if diagram.name.clark_name != _tag(BPMNDI_NS, "BPMNDiagram"):
            continue
        planes = [
            by_key[key] for key in diagram.child_keys
            if by_key[key].name.clark_name == _tag(BPMNDI_NS, "BPMNPlane")
        ]
        if len(planes) != 1:
            continue
        plane = planes[0]
        target = target_key(plane, "bpmnElement")
        if target in process_keys:
            process = by_key[target]
            append_view(BpmnNormativeProjectionView(
                process_occurrence_key=process.key,
                process_xml_id=process.xml_id or "",
                diagram_occurrence_key=diagram.key,
                diagram_xml_id=diagram.xml_id,
                plane_occurrence_key=plane.key,
                plane_xml_id=plane.xml_id,
                process_name=next((
                    attribute.value.lexical
                    for attribute in process.attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None),
                diagram_name=next((
                    attribute.value.lexical
                    for attribute in diagram.attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None),
                projection_scope="process",
                participating_process_xml_ids=(process.xml_id or "",),
                view_token=view_token(process.key, diagram.key, plane.key),
            ))
            continue
        collaboration = collaborations.get(target or "")
        if collaboration is None:
            continue
        depicted_process_keys = {
            owner
            for child_key in plane.child_keys
            for child in (by_key[child_key],)
            if child.name.clark_name in {
                _tag(BPMNDI_NS, "BPMNShape"),
                _tag(BPMNDI_NS, "BPMNEdge"),
            }
            for target_occurrence_key in (target_key(child, "bpmnElement"),)
            if target_occurrence_key is not None
            for owner in (owning_process_key(target_occurrence_key),)
            if owner is not None
        }
        # An explicitly depicted empty white-box participant remains part of
        # the collaboration after its last lane has moved to another pool.
        depicted_participant_keys = {
            target_key(by_key[key], "bpmnElement")
            for key in plane.child_keys
            if by_key[key].name.local_name == "BPMNShape"
        }
        for process_key, participant_key, _ in process_participants.get(collaboration.key, ()):
            process_children = [by_key[key] for key in by_key[process_key].child_keys]
            if participant_key in depicted_participant_keys and not any(
                child.name.namespace == MODEL_NS and child.name.local_name not in {"documentation", "extensionElements"}
                for child in process_children
            ):
                depicted_process_keys.add(process_key)
        collaboration_processes = process_participants.get(collaboration.key, ())
        depicted_participants = [
            item for item in collaboration_processes
            if not depicted_process_keys or item[0] in depicted_process_keys
        ]
        for process_key, participant_key, participant_xml_id in depicted_participants:
            # A Collaboration Plane may depict one white-box Process while
            # retaining other Participants as black boxes.  Pair it only with
            # the Process whose owned nodes/flows are actually present.  This
            # keeps default selection invariant to Participant order and
            # prevents flattening two depicted Process bodies into one view.
            if depicted_process_keys and process_key not in depicted_process_keys:
                continue
            # A Collaboration Plane is one diagram view even when it depicts
            # several white-box Processes.  Use the first depicted
            # Participant as the stable primary identity; the projector below
            # materialises every depicted Process into the same canvas root.
            if len(depicted_process_keys) > 1 and (
                not depicted_participants
                or participant_key != depicted_participants[0][1]
            ):
                continue
            process = by_key[process_key]
            append_view(BpmnNormativeProjectionView(
                process_occurrence_key=process.key,
                process_xml_id=process.xml_id or "",
                diagram_occurrence_key=diagram.key,
                diagram_xml_id=diagram.xml_id,
                plane_occurrence_key=plane.key,
                plane_xml_id=plane.xml_id,
                collaboration_occurrence_key=collaboration.key,
                collaboration_xml_id=collaboration.xml_id,
                primary_participant_occurrence_key=participant_key,
                primary_participant_xml_id=participant_xml_id,
                process_name=next((
                    attribute.value.lexical
                    for attribute in process.attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None),
                diagram_name=next((
                    attribute.value.lexical
                    for attribute in diagram.attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None),
                collaboration_name=next((
                    attribute.value.lexical
                    for attribute in collaboration.attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None),
                primary_participant_name=next((
                    attribute.value.lexical
                    for attribute in by_key[participant_key].attributes
                    if attribute.name.namespace == ""
                    and attribute.name.local_name == "name"
                ), None) if participant_key is not None else None,
                projection_scope="collaboration",
                participating_process_xml_ids=tuple(
                    by_key[item[0]].xml_id or ""
                    for item in depicted_participants
                ),
                participant_xml_ids=tuple(
                    item[2] for item in collaboration_processes if item[2] is not None
                ),
                view_token=view_token(
                    process.key,
                    diagram.key,
                    plane.key,
                    collaboration.key,
                    participant_key,
                ),
            ))
    return tuple(result)


class _ImportTokenLedger:
    """Occurrence ledger for the extension-free source document.

    Every element occurrence is a token, as are every supplied attribute and
    every non-formatting text/tail occurrence.  Parser branches consume those
    tokens only after assigning them to a typed field, an authoritative XML-ID
    binding, a native pass-through attribute, or typed DI.  Anything left at
    the end is therefore a concrete loss rather than an allow-list guess.
    """

    def __init__(self, root: ElementTree.Element) -> None:
        self._paths: dict[int, str] = {}
        self._remaining: dict[tuple[int, str, str], str] = {}

        def visit(element: ElementTree.Element, path: str) -> None:
            self._paths[id(element)] = path
            self._remaining[(id(element), "element", "")] = f"element {path}"
            for name in element.attrib:
                self._remaining[(id(element), "attribute", name)] = (
                    f"attribute {name!r} on {path}"
                )
            if (element.text or "").strip():
                self._remaining[(id(element), "text", "")] = f"text on {path}"
            if (element.tail or "").strip():
                self._remaining[(id(element), "tail", "")] = f"tail text after {path}"
            counters: dict[str, int] = defaultdict(int)
            for child in element:
                if not isinstance(child.tag, str):
                    continue
                local = _local_name(child.tag)
                counters[local] += 1
                visit(child, f"{path}/{local}[{counters[local]}]")

        try:
            visit(root, f"/{_local_name(root.tag)}[1]")
        finally:
            del visit

    def consume_element(self, element: ElementTree.Element) -> None:
        self._remaining.pop((id(element), "element", ""), None)

    def consume_attributes(
        self,
        element: ElementTree.Element,
        names: set[str] | None = None,
    ) -> None:
        for name in element.attrib if names is None else names:
            self._remaining.pop((id(element), "attribute", name), None)

    def consume_text(self, element: ElementTree.Element) -> None:
        self._remaining.pop((id(element), "text", ""), None)

    def assert_complete(self) -> None:
        if not self._remaining:
            return
        descriptions = sorted(self._remaining.values())
        detail = "; ".join(descriptions[:8])
        if len(descriptions) > 8:
            detail += f"; and {len(descriptions) - 8} more token(s)"
        raise BpmnXmlCodecError(
            f"Standard BPMN import left unconsumed source tokens: {detail}"
        )


_TASK_TAGS = {
    "task": "task",
    "userTask": "userTask",
    "serviceTask": "serviceTask",
    "manualTask": "manualTask",
    "scriptTask": "scriptTask",
    "businessRuleTask": "businessRuleTask",
    "sendTask": "sendTask",
    "receiveTask": "receiveTask",
}
_GATEWAY_TAGS = {
    "exclusiveGateway": "exclusive",
    "parallelGateway": "parallel",
    "inclusiveGateway": "inclusive",
    "eventBasedGateway": "event_based",
    "complexGateway": "complex",
}
_EVENT_TAGS = {
    "startEvent": ("bpmnStartEvent", "catch"),
    "endEvent": ("bpmnEndEvent", "throw"),
    "intermediateCatchEvent": ("bpmnIntermediateEvent", "catch"),
    "intermediateThrowEvent": ("bpmnIntermediateEvent", "throw"),
    "boundaryEvent": ("bpmnBoundaryEvent", "catch"),
}
_EVENT_DEFINITIONS = {
    "messageEventDefinition": "message",
    "timerEventDefinition": "timer",
    "signalEventDefinition": "signal",
    "errorEventDefinition": "error",
    "conditionalEventDefinition": "conditional",
    "escalationEventDefinition": "escalation",
    "compensateEventDefinition": "compensation",
    "terminateEventDefinition": "terminate",
    "cancelEventDefinition": "cancel",
    "linkEventDefinition": "link",
}
_REFERENCE_ATTRIBUTE = {
    "message": "messageRef",
    "signal": "signalRef",
    "error": "errorRef",
    "escalation": "escalationRef",
    "compensation": "activityRef",
}
_FLOW_TAGS = {"sequenceFlow", "messageFlow", "association"}
_IGNORED_STRUCTURAL_TAGS = {
    "definitions", "import", "collaboration", "participant", "process",
    "laneSet", "lane", "childLaneSet", "flowNodeRef", "incoming", "outgoing",
    "extensionElements", "semanticDocument", "diagramDocument",
    "BPMNDiagram", "BPMNPlane", "BPMNShape", "BPMNEdge", "BPMNLabel",
    "Bounds", "waypoint", "BPMNLabelStyle", "Font",
    "conditionExpression", "timeDate", "timeDuration", "timeCycle", "condition",
    "text",
    "message", "category", "categoryValue", "dataStore", "dataObject",
    "participantRef", "messageFlowRef", "conversationLink",
}


def _required_id(element: ElementTree.Element) -> str:
    value = element.attrib.get("id")
    if not value:
        raise BpmnXmlCodecError(f"Standard BPMN {_local_name(element.tag)} requires an id for Costruct import")
    return value


def _name(element: ElementTree.Element) -> str:
    return (element.attrib.get("name") or element.attrib.get("id") or _local_name(element.tag)).strip()


def _explicit_name(element: ElementTree.Element) -> str:
    value = (element.attrib.get("name") or "").strip()
    if not value:
        raise BpmnXmlCodecError(
            f"Imported {_local_name(element.tag)} {_required_id(element)!r} has no explicit name; synthesizing one would change the source model"
        )
    return value


def _event_metadata(
    element: ElementTree.Element,
    keys: _Keys,
) -> dict[str, object]:
    definitions = [child for child in element if _local_name(child.tag) in _EVENT_DEFINITIONS]
    if not definitions:
        if _optional_xsd_boolean_attribute(element, "parallelMultiple") is True:
            raise BpmnXmlCodecError(
                f"Imported {_local_name(element.tag)} {_required_id(element)!r} "
                "sets parallelMultiple=true without multiple concrete event definitions"
            )
        return {"event_definition": "none"}

    def spec(child: ElementTree.Element) -> BpmnEventDefinitionSpec:
        definition = _EVENT_DEFINITIONS[_local_name(child.tag)]
        reference_name = _REFERENCE_ATTRIBUTE.get(definition)
        allowed_attributes = {"id"}
        if reference_name:
            allowed_attributes.add(reference_name)
        if definition == "link":
            allowed_attributes.add("name")
        unsupported_attributes = {
            raw_name
            for raw_name in child.attrib
            if (
                not split_clark(raw_name)[0]
                and split_clark(raw_name)[1] not in allowed_attributes
            )
        }
        if unsupported_attributes:
            raise BpmnXmlCodecError(
                f"{_local_name(child.tag)} contains unconsumed attributes: {sorted(unsupported_attributes)!r}"
            )
        reference = _local_ref(child.attrib.get(reference_name or "")) if reference_name else None
        if definition == "link":
            # The native projection has no independent link-definition label;
            # the normative occurrence retains its exact optional name.
            pass
        expression = None
        timer_type = "timeDuration"
        if definition == "timer":
            expression_children = [
                item
                for item in child
                if _local_name(item.tag) in {"timeDate", "timeDuration", "timeCycle"}
            ]
            if len(expression_children) > 1:
                raise BpmnXmlCodecError(
                    "timerEventDefinition contains more than one timer-expression choice"
                )
            expression_child = expression_children[0] if expression_children else None
            if expression_child is not None:
                timer_type = _local_name(expression_child.tag)
                expression = (expression_child.text or "").strip() or None
        elif definition == "conditional":
            conditions = [item for item in child if _local_name(item.tag) == "condition"]
            if len(conditions) > 1:
                raise BpmnXmlCodecError(
                    "conditionalEventDefinition contains more than one condition occurrence"
                )
            condition = conditions[0] if conditions else None
            expression = (
                (condition.text or "").strip() or None
                if condition is not None else None
            )
        return BpmnEventDefinitionSpec(
            definition=definition,
            reference=keys.get(reference) if reference else None,
            expression=expression,
            timer_expression_type=timer_type,
        )

    specs = [spec(child) for child in definitions]
    parallel = element.attrib.get("parallelMultiple") in {"true", "1"}
    if parallel and len(specs) < 2:
        raise BpmnXmlCodecError(
            f"Imported {_local_name(element.tag)} {_required_id(element)!r} sets parallelMultiple without multiple concrete definitions"
        )
    if len(specs) > 1:
        return {
            "event_definition": "parallel_multiple" if parallel else "multiple",
            "event_definitions": specs,
        }
    item = specs[0]
    return {
        "event_definition": item.definition,
        "event_reference": item.reference,
        "event_expression": item.expression,
        "timer_expression_type": item.timer_expression_type,
    }


def _nearest_port(point: tuple[float, float], bounds: _Bounds) -> str:
    distances = {
        "left": abs(point[0] - bounds.x),
        "right": abs(point[0] - (bounds.x + bounds.width)),
        "top": abs(point[1] - bounds.y),
        "bottom": abs(point[1] - (bounds.y + bounds.height)),
    }
    return min(distances, key=lambda item: (distances[item], item))


def _nearest_anchor_offset(
    point: tuple[float, float],
    bounds: _Bounds,
    port: str,
) -> float:
    """Project an exact DI endpoint onto the nearest one of three side anchors."""

    span = bounds.height if port in {"left", "right"} else bounds.width
    origin = bounds.y if port in {"left", "right"} else bounds.x
    coordinate = point[1] if port in {"left", "right"} else point[0]
    ratio = (coordinate - origin) / span if span > 0 else 0.5
    return min((0.25, 0.5, 0.75), key=lambda offset: (abs(offset - ratio), offset))


def _assert_lossless_text(element: ElementTree.Element, *, label: str) -> str:
    raw = element.text or ""
    value = raw.strip()
    if not value:
        raise BpmnXmlCodecError(
            f"Explicit empty {label} has no lossless typed representation"
        )
    if raw != value:
        raise BpmnXmlCodecError(
            f"{label} surrounding whitespace is significant but would be normalized"
        )
    return value


def _consume_standard_import_token_ledger(
    ledger: _ImportTokenLedger,
    root: ElementTree.Element,
    *,
    native_elements: dict[str, ElementTree.Element],
    primary_participant: ElementTree.Element | None,
    collaboration: ElementTree.Element | None,
) -> None:
    """Consume every source occurrence that the typed adapter has anchored."""

    parent_by_id = {
        id(child): parent
        for parent in root.iter()
        for child in parent
        if isinstance(child.tag, str)
    }
    native_ids = {id(element) for element in native_elements.values()}
    event_parent_tags = set(_EVENT_TAGS)
    conversation_tags = {"conversation", "subConversation", "callConversation"}

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        namespace = element.tag[1:].split("}", 1)[0] if element.tag.startswith("{") else ""
        local = _local_name(element.tag)
        parent = parent_by_id.get(id(element))
        parent_local = _local_name(parent.tag) if parent is not None else None

        if id(element) in native_ids:
            ledger.consume_element(element)
            # Native attributes have already passed either a typed owner or
            # the XSD-governed native-attribute binding loop.
            ledger.consume_attributes(element)
            continue

        if element is root:
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id", "targetNamespace"})
            continue
        if collaboration is not None and element is collaboration:
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id", "name"})
            continue
        if primary_participant is not None and element is primary_participant:
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id", "name", "processRef"})
            continue

        if namespace == MODEL_NS and local == "laneSet":
            if parent_local not in {"process", "subProcess", "adHocSubProcess", "transaction"}:
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id"})
            continue
        if namespace == MODEL_NS and local == "childLaneSet":
            if parent_local != "lane":
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id"})
            continue
        if namespace == MODEL_NS and local == "flowNodeRef":
            if parent_local != "lane":
                continue
            ledger.consume_element(element)
            ledger.consume_text(element)
            continue
        if namespace == MODEL_NS and local in _EVENT_DEFINITIONS:
            if parent_local not in event_parent_tags:
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element)
            continue
        if namespace == MODEL_NS and local in {"timeDate", "timeDuration", "timeCycle"}:
            if parent_local != "timerEventDefinition":
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element)
            ledger.consume_text(element)
            continue
        if namespace == MODEL_NS and local == "condition":
            if parent_local != "conditionalEventDefinition":
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element)
            ledger.consume_text(element)
            continue
        if namespace == MODEL_NS and local == "conditionExpression":
            if parent_local != "sequenceFlow":
                continue
            ledger.consume_element(element)
            ledger.consume_attributes(element)
            ledger.consume_text(element)
            continue
        if namespace == MODEL_NS and local in {"participantRef", "messageFlowRef"}:
            if parent_local not in conversation_tags:
                continue
            ledger.consume_element(element)
            ledger.consume_text(element)
            continue
        if namespace == MODEL_NS and local == "text":
            if parent_local != "textAnnotation":
                continue
            ledger.consume_element(element)
            ledger.consume_text(element)
            continue

        if namespace == BPMNDI_NS and local == "BPMNDiagram" and parent is root:
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id"})
            continue
        if namespace == BPMNDI_NS and local == "BPMNPlane" and parent_local == "BPMNDiagram":
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id", "bpmnElement"})
            continue
        if namespace == BPMNDI_NS and local == "BPMNShape" and parent_local == "BPMNPlane":
            ledger.consume_element(element)
            ledger.consume_attributes(
                element,
                {"id", "bpmnElement", "isHorizontal", "isExpanded"},
            )
            continue
        if namespace == BPMNDI_NS and local == "BPMNEdge" and parent_local == "BPMNPlane":
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"id", "bpmnElement"})
            continue
        if namespace == DC_NS and local == "Bounds" and parent_local == "BPMNShape":
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"x", "y", "width", "height"})
            continue
        if namespace == DI_NS and local == "waypoint" and parent_local == "BPMNEdge":
            ledger.consume_element(element)
            ledger.consume_attributes(element, {"x", "y"})

    ledger.assert_complete()


_NORMALIZED_BOOLEAN_ATTRIBUTES = {
    "cancelActivity", "instantiate", "isClosed", "isCollection",
    "isExecutable", "isExpanded", "isForCompensation", "isHorizontal",
    "isSequential", "isUnlimited", "parallelMultiple", "triggeredByEvent",
    "waitForCompletion",
}


def _normalized_attributes(
    element: ElementTree.Element,
    *,
    canonical: bool,
) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_name, raw_value in element.attrib.items():
        namespace, local = split_clark(raw_name)
        if namespace == COSTRUCT_NS:
            continue
        if canonical and _local_name(element.tag) == "definitions" and local in {
            "exporter", "exporterVersion",
        }:
            continue
        value = raw_value
        if not namespace and local in _NORMALIZED_BOOLEAN_ATTRIBUTES:
            if raw_value in {"true", "1"}:
                value = "true"
            elif raw_value in {"false", "0"}:
                value = "false"
        values[raw_name] = value
    return values


def _semantic_and_di_counts(root: ElementTree.Element) -> Counter[tuple[str, str]]:
    extension_descendants: set[int] = set()
    for extension in root.iter(_tag(MODEL_NS, "extensionElements")):
        extension_descendants.update(id(item) for item in extension.iter())
    return Counter(
        (element.tag[1:].split("}", 1)[0], _local_name(element.tag))
        for element in root.iter()
        if isinstance(element.tag, str)
        and id(element) not in extension_descendants
        and (
            element.tag.startswith(f"{{{MODEL_NS}}}")
            or element.tag.startswith(f"{{{BPMNDI_NS}}}")
            or element.tag.startswith(f"{{{DI_NS}}}")
            or element.tag.startswith(f"{{{DC_NS}}}")
        )
    )


def _reference_text_receipts(
    root: ElementTree.Element,
) -> dict[tuple[str, str], Counter[str]]:
    receipts: dict[tuple[str, str], Counter[str]] = {}
    for owner in root.iter():
        if not isinstance(owner.tag, str) or not (owner_id := owner.attrib.get("id")):
            continue
        for local in {
            "flowNodeRef",
            "participantRef",
            "messageFlowRef",
            "sourceRef",
            "targetRef",
        }:
            values = Counter(
                (child.text or "").strip()
                for child in owner.findall(_tag(MODEL_NS, local))
            )
            if values:
                receipts[(owner_id, local)] = values
    return receipts


def _condition_receipts(
    root: ElementTree.Element,
) -> dict[str, tuple[dict[str, str], str]]:
    receipts: dict[str, tuple[dict[str, str], str]] = {}
    for flow in root.iter(_tag(MODEL_NS, "sequenceFlow")):
        expression = flow.find(_tag(MODEL_NS, "conditionExpression"))
        if expression is not None:
            receipts[_required_id(flow)] = (
                _normalized_attributes(expression, canonical=False),
                expression.text or "",
            )
    return receipts


def _annotation_text_receipts(root: ElementTree.Element) -> dict[str, str]:
    receipts: dict[str, str] = {}
    for annotation in root.iter(_tag(MODEL_NS, "textAnnotation")):
        text = annotation.find(_tag(MODEL_NS, "text"))
        if text is not None:
            receipts[_required_id(annotation)] = text.text or ""
    return receipts


def _event_definition_receipts(
    root: ElementTree.Element,
) -> dict[str, tuple[tuple[object, ...], ...]]:
    receipts: dict[str, tuple[tuple[object, ...], ...]] = {}
    for event in root.iter():
        if not isinstance(event.tag, str) or _local_name(event.tag) not in _EVENT_TAGS:
            continue
        definitions: list[tuple[object, ...]] = []
        for definition in event:
            if _local_name(definition.tag) not in _EVENT_DEFINITIONS:
                continue
            expressions = tuple(
                (
                    _local_name(child.tag),
                    tuple(sorted(_normalized_attributes(child, canonical=False).items())),
                    child.text or "",
                )
                for child in definition
                if _local_name(child.tag) in {"timeDate", "timeDuration", "timeCycle", "condition"}
            )
            definitions.append((
                _local_name(definition.tag),
                tuple(sorted(
                    (name, value)
                    for name, value in _normalized_attributes(definition, canonical=False).items()
                    if _local_name(name) != "id"
                )),
                expressions,
            ))
        if definitions:
            receipts[_required_id(event)] = tuple(definitions)
    return receipts


def _shape_receipts(
    root: ElementTree.Element,
) -> dict[str, tuple[dict[str, str], tuple[float, float, float, float]]]:
    receipts: dict[str, tuple[dict[str, str], tuple[float, float, float, float]]] = {}
    for shape in root.iter(_tag(BPMNDI_NS, "BPMNShape")):
        reference = shape.attrib.get("bpmnElement")
        bounds = shape.find(_tag(DC_NS, "Bounds"))
        if reference is None or bounds is None:
            continue
        attributes = {
            name: value
            for name, value in _normalized_attributes(shape, canonical=False).items()
            if _local_name(name) != "id"
        }
        receipts[reference] = (
            attributes,
            tuple(float(bounds.attrib[name]) for name in ("x", "y", "width", "height")),
        )
    return receipts


def _edge_receipts(
    root: ElementTree.Element,
) -> dict[str, tuple[dict[str, str], tuple[tuple[float, float], ...]]]:
    receipts: dict[str, tuple[dict[str, str], tuple[tuple[float, float], ...]]] = {}
    for edge in root.iter(_tag(BPMNDI_NS, "BPMNEdge")):
        reference = edge.attrib.get("bpmnElement")
        if reference is None:
            continue
        attributes = {
            name: value
            for name, value in _normalized_attributes(edge, canonical=False).items()
            if _local_name(name) != "id"
        }
        receipts[reference] = (
            attributes,
            tuple(
                (float(point.attrib["x"]), float(point.attrib["y"]))
                for point in edge.findall(_tag(DI_NS, "waypoint"))
            ),
        )
    return receipts


def _assert_source_canonical_token_equivalence(
    source_root: ElementTree.Element,
    document: BpmnProcessDocument,
    *,
    verified_canonical_xml: str | None = None,
) -> None:
    """Compare normalized source graph/DI receipts with actual canonical XML."""

    canonical_xml = verified_canonical_xml or serialize_bpmn_document(document, layout_document(document)).xml
    canonical_root = ElementTree.fromstring(canonical_xml)
    source_root_attributes = _normalized_attributes(source_root, canonical=False)
    canonical_root_attributes = _normalized_attributes(canonical_root, canonical=True)
    if source_root_attributes != canonical_root_attributes:
        raise BpmnXmlCodecError(
            "Canonical output changed Definitions attribute presence/value tokens: "
            f"source={source_root_attributes!r}, canonical={canonical_root_attributes!r}"
        )
    source_counts = _semantic_and_di_counts(source_root)
    canonical_counts = _semantic_and_di_counts(canonical_root)
    if source_counts != canonical_counts:
        raise BpmnXmlCodecError(
            "Canonical output invents or drops standard BPMN/DI element occurrences "
            f"(source={dict(source_counts)!r}, canonical={dict(canonical_counts)!r})"
        )

    canonical_by_id = {
        element.attrib["id"]: element
        for element in canonical_root.iter()
        if isinstance(element.tag, str) and element.attrib.get("id")
    }
    source_parent = {
        id(child): parent
        for parent in source_root.iter()
        for child in parent
        if isinstance(child.tag, str)
    }
    canonical_parent = {
        id(child): parent
        for parent in canonical_root.iter()
        for child in parent
        if isinstance(child.tag, str)
    }
    for source in source_root.iter():
        if not isinstance(source.tag, str) or not (xml_id := source.attrib.get("id")):
            continue
        canonical = canonical_by_id.get(xml_id)
        if canonical is None:
            raise BpmnXmlCodecError(
                f"Canonical output dropped source XML identity {xml_id!r}"
            )
        if source.tag != canonical.tag:
            raise BpmnXmlCodecError(
                f"Canonical output changed element {xml_id!r} from {_local_name(source.tag)!r} to {_local_name(canonical.tag)!r}"
            )
        source_attributes = _normalized_attributes(source, canonical=False)
        canonical_attributes = _normalized_attributes(canonical, canonical=True)
        if source_attributes != canonical_attributes:
            raise BpmnXmlCodecError(
                f"Canonical output changed attribute tokens on {xml_id!r}: "
                f"source={source_attributes!r}, canonical={canonical_attributes!r}"
            )
        source_owner = source_parent.get(id(source))
        canonical_owner = canonical_parent.get(id(canonical))
        if source_owner is not None and (source_owner_id := source_owner.attrib.get("id")):
            if canonical_owner is None or canonical_owner.attrib.get("id") != source_owner_id:
                raise BpmnXmlCodecError(
                    f"Canonical output changed the owning container of {xml_id!r}"
                )

    source_receipts = {
        "references": _reference_text_receipts(source_root),
        "conditions": _condition_receipts(source_root),
        "annotation_texts": _annotation_text_receipts(source_root),
        "event_definitions": _event_definition_receipts(source_root),
        "shapes": _shape_receipts(source_root),
        "edges": _edge_receipts(source_root),
    }
    canonical_receipts = {
        "references": _reference_text_receipts(canonical_root),
        "conditions": _condition_receipts(canonical_root),
        "annotation_texts": _annotation_text_receipts(canonical_root),
        "event_definitions": _event_definition_receipts(canonical_root),
        "shapes": _shape_receipts(canonical_root),
        "edges": _edge_receipts(canonical_root),
    }
    if source_receipts != canonical_receipts:
        changed = sorted(
            name
            for name in source_receipts
            if source_receipts[name] != canonical_receipts[name]
        )
        raise BpmnXmlCodecError(
            "Canonical output changed normalized source token receipts: "
            + ", ".join(changed)
        )


def _project_standard_bpmn_document(
    raw: bytes,
    normative_document: BpmnNormativeDocumentV1,
    *,
    selected_process_occurrence_key: str | None = None,
    selected_diagram_occurrence_key: str | None = None,
    verified_canonical_xml: str | None = None,
    selected_projection_view: BpmnNormativeProjectionView | None = None,
    allow_schema_errors: bool = False,
) -> BpmnNormativeProjectionResult:
    """Lift one validated graph into the governed native/canvas projection."""

    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise BpmnXmlCodecError(f"BPMN XML is not well formed: {error}") from error
    if root.tag != _tag(MODEL_NS, "definitions"):
        raise BpmnXmlCodecError("The XML root must be BPMN definitions")
    if root.find(f".//{_tag(COSTRUCT_NS, 'semanticDocument')}") is not None:
        raise BpmnXmlCodecError(
            "A normative standard-BPMN projection cannot contain a Costruct semanticDocument sidecar"
        )

    source_elements = list(root.iter())
    if len(source_elements) != len(normative_document.occurrences) or any(
        element.tag != occurrence.name.clark_name
        for element, occurrence in zip(
            source_elements,
            normative_document.occurrences,
            strict=True,
        )
    ):
        raise BpmnXmlCodecError(
            "Normative occurrence order does not match the XML used for projection"
        )
    occurrence_key_by_element_identity = {
        id(element): occurrence.key
        for element, occurrence in zip(
            source_elements,
            normative_document.occurrences,
            strict=True,
        )
    }
    occurrence_by_element_identity = {
        id(element): occurrence
        for element, occurrence in zip(
            source_elements,
            normative_document.occurrences,
            strict=True,
        )
    }
    occurrence_by_key = {
        occurrence.key: occurrence
        for occurrence in normative_document.occurrences
    }
    parent_by_element_identity = {
        id(child): parent
        for parent in root.iter()
        for child in parent
        if isinstance(child.tag, str)
    }

    def resolved_local_xml_id(
        element: ElementTree.Element,
        *,
        attribute_name: str | None = None,
    ) -> str | None:
        """Resolve one normative local QName/IDREF site to its target XML ID."""

        occurrence = occurrence_by_element_identity[id(element)]
        if attribute_name is None:
            value = occurrence.text
        else:
            value = next(
                (
                    attribute.value
                    for attribute in occurrence.attributes
                    if attribute.name.local_name == attribute_name
                    and attribute.name.namespace == ""
                ),
                None,
            )
        if value is None or len(value.resolved_occurrence_keys) != 1:
            return None
        return occurrence_by_key[value.resolved_occurrence_keys[0]].xml_id

    selected_view = selected_projection_view
    if selected_view is None:
        available_views = normative_projection_views(normative_document)
        selected_view = next(
            (
                view for view in available_views
                if (
                    selected_process_occurrence_key is None
                    or view.process_occurrence_key == selected_process_occurrence_key
                )
                and (
                    selected_diagram_occurrence_key is None
                    or view.diagram_occurrence_key == selected_diagram_occurrence_key
                )
            ),
            None,
        )
    if selected_view is None:
        raise BpmnXmlCodecError(
            "No coherent Process/Collaboration/Diagram projection matches the selected view"
        )
    selected_process_occurrence_key = selected_view.process_occurrence_key
    selected_diagram_occurrence_key = selected_view.diagram_occurrence_key
    projection_bindings: list[BpmnNormativeProjectionBinding] = []

    def bind_projection(
        native_kind: str,
        native_key: str,
        element: ElementTree.Element,
        *,
        ordinal: int = 0,
    ) -> None:
        occurrence_key = occurrence_key_by_element_identity.get(id(element))
        if occurrence_key is None:
            raise BpmnXmlCodecError(
                f"Projected {native_kind} {native_key!r} has no normative occurrence"
            )
        projection_bindings.append(BpmnNormativeProjectionBinding(
            native_kind=native_kind,  # type: ignore[arg-type]
            native_key=native_key,
            occurrence_key=occurrence_key,
            ordinal=ordinal,
        ))

    keys = _Keys()
    semantic_id_bindings: list[BpmnXmlIdBinding] = []
    diagram_id_bindings: list[BpmnDiagramXmlIdBinding] = []

    def bind_semantic_id(
        category: str,
        key: str,
        element: ElementTree.Element,
        *,
        ordinal: int = 0,
    ) -> None:
        projection_kind = {
            "participant": "pool",
            "laneSet": "lane_set",
            "conversationLink": "conversation_link",
            "eventDefinition": "event_definition",
            "ioSpecification": "io_specification",
            "inputSet": "input_set",
            "outputSet": "output_set",
            "activityIo": "activity_io",
            "dataObject": "data_object",
            "dataStore": "data_store",
            "categoryValue": "category_value",
        }.get(category, category)
        if projection_kind in {
            "pool", "lane_set", "lane", "node", "flow", "message",
            "correlation", "resource", "performer", "conversation",
            "conversation_link", "event_definition", "io_specification",
            "input_set", "output_set", "activity_io", "data_object",
            "data_store", "category", "category_value",
        }:
            bind_projection(projection_kind, key, element, ordinal=ordinal)
        if xml_id := element.attrib.get("id"):
            semantic_id_bindings.append(BpmnXmlIdBinding(
                category=category,  # type: ignore[arg-type]
                key=key,
                xml_id=xml_id,
            ))

    def bind_diagram_id(
        category: str,
        key: str,
        element: ElementTree.Element,
    ) -> None:
        bind_projection(category, key, element)
        if xml_id := element.attrib.get("id"):
            diagram_id_bindings.append(BpmnDiagramXmlIdBinding(
                category=category,  # type: ignore[arg-type]
                key=key,
                xml_id=xml_id,
            ))

    available_processes = list(root.findall(_tag(MODEL_NS, "process")))
    if not available_processes:
        raise BpmnXmlCodecError("Standard BPMN import requires at least one Process")
    if selected_process_occurrence_key is None:
        selected_process = available_processes[0]
    else:
        selected_process = next(
            (
                process for process in available_processes
                if occurrence_key_by_element_identity[id(process)]
                == selected_process_occurrence_key
            ),
            None,
        )
        if selected_process is None:
            raise BpmnXmlCodecError(
                "The selected Process occurrence does not exist in this graph"
            )
    processes = [selected_process]
    available_diagrams = list(root.findall(_tag(BPMNDI_NS, "BPMNDiagram")))
    if not available_diagrams:
        raise BpmnXmlCodecError(
            "The governed native projection requires at least one BPMNDiagram"
        )
    if selected_diagram_occurrence_key is None:
        selected_diagram = available_diagrams[0]
    else:
        selected_diagram = next(
            (
                diagram for diagram in available_diagrams
                if occurrence_key_by_element_identity[id(diagram)]
                == selected_diagram_occurrence_key
            ),
            None,
        )
        if selected_diagram is None:
            raise BpmnXmlCodecError(
                "The selected BPMNDiagram occurrence does not exist in this graph"
            )
    diagrams = [selected_diagram]
    planes = selected_diagram.findall(_tag(BPMNDI_NS, "BPMNPlane"))
    if len(planes) != 1:
        raise BpmnXmlCodecError(
            "The selected BPMNDiagram must contain exactly one BPMNPlane"
        )
    all_process_by_id = {_required_id(item): item for item in available_processes}
    available_collaborations = list(root.findall(_tag(MODEL_NS, "collaboration")))
    collaboration_by_id = {
        _required_id(item): item for item in available_collaborations
    }
    plane_target_id = resolved_local_xml_id(
        planes[0],
        attribute_name="bpmnElement",
    )
    collaboration = collaboration_by_id.get(plane_target_id or "")
    participants = (
        list(collaboration.findall(_tag(MODEL_NS, "participant")))
        if collaboration is not None
        else []
    )

    # Default selection pairs the first DI view with the first Process it
    # actually depicts.  This avoids independently choosing incompatible first
    # roots when document order interleaves multiple Process/Diagram views.
    if selected_process_occurrence_key is None:
        if plane_target_id in all_process_by_id:
            selected_process = all_process_by_id[plane_target_id]
        elif collaboration is not None:
            participant_process_ids = {
                resolved_local_xml_id(item, attribute_name="processRef")
                for item in participants
            }
            selected_process = next(
                (
                    process for process in available_processes
                    if _required_id(process) in participant_process_ids
                ),
                selected_process,
            )
        processes = [selected_process]

    participant_by_process: dict[str, ElementTree.Element] = {}
    participant_process_sites: dict[str, list[str]] = defaultdict(list)
    for participant in participants:
        process_ref = resolved_local_xml_id(
            participant,
            attribute_name="processRef",
        )
        if process_ref:
            participant_process_sites[process_ref].append(_required_id(participant))
            participant_by_process[process_ref] = participant
    unknown_process_refs = sorted(set(participant_process_sites) - set(all_process_by_id))
    if unknown_process_refs:
        raise BpmnXmlCodecError(
            "Participant processRef values must resolve to the one imported Process: "
            + ", ".join(unknown_process_refs)
        )
    duplicate_process_refs = {
        reference: sites
        for reference, sites in participant_process_sites.items()
        if len(sites) > 1
    }
    if duplicate_process_refs:
        raise BpmnXmlCodecError(
            "More than one Participant references the same Process, which cannot be represented without inventing duplicate Process bodies"
        )
    selected_process_id = _required_id(selected_process)
    if (
        collaboration is not None
        and len(participant_process_sites.get(selected_process_id, [])) != 1
    ):
        raise BpmnXmlCodecError(
            "A Collaboration projection requires exactly one white-box Participant for the selected Process"
        )
    primary_process = selected_process
    primary_process_id = _required_id(primary_process)
    primary_participant = participant_by_process.get(primary_process_id)
    primary_identity = _required_id(primary_participant) if primary_participant is not None else primary_process_id
    collaboration_wide = (
        selected_view.projection_scope == "collaboration"
        and len(selected_view.participating_process_xml_ids) > 1
    )
    # A multi-process Collaboration needs a non-semantic root distinct from
    # every visible participant.  Preserve the established primary-participant
    # root for ordinary one-process Collaboration imports.
    process_key = keys.get(primary_process_id if collaboration_wide else primary_identity)
    native_elements: dict[str, ElementTree.Element] = {process_key: primary_process}
    process_by_id = ({
        process_id: all_process_by_id[process_id]
        for process_id in selected_view.participating_process_xml_ids
        if process_id in all_process_by_id
    } if collaboration_wide else {primary_process_id: primary_process})
    processes = list(process_by_id.values())

    process_occurrence_key = occurrence_key_by_element_identity[id(primary_process)]
    diagram_occurrence_key = occurrence_key_by_element_identity[id(diagrams[0])]
    plane_occurrence_key = occurrence_key_by_element_identity[id(planes[0])]
    if (
        selected_process_occurrence_key is not None
        and selected_process_occurrence_key != process_occurrence_key
    ):
        raise BpmnXmlCodecError(
            "The selected Process occurrence is not the projected white-box Process"
        )
    # ``selected_diagram`` was resolved by occurrence identity above.  When no
    # key was supplied, document order deterministically selects the first DI
    # root and that explicit selection is persisted below.
    selection = BpmnNormativeProjectionSelection(
        process_occurrence_key=process_occurrence_key,
        collaboration_occurrence_key=(
            occurrence_key_by_element_identity[id(collaboration)]
            if collaboration is not None
            else None
        ),
        diagram_occurrence_key=diagram_occurrence_key,
        plane_occurrence_key=plane_occurrence_key,
        primary_participant_occurrence_key=(
            occurrence_key_by_element_identity[id(primary_participant)]
            if primary_participant is not None
            else None
        ),
    )
    bind_projection("definitions", process_key, root)
    bind_projection("process", process_key, primary_process)
    if collaboration is not None:
        bind_projection("collaboration", process_key, collaboration)
    if primary_participant is not None and not collaboration_wide:
        bind_projection("participant", process_key, primary_participant)
    bind_projection("diagram", process_key, diagrams[0])
    bind_projection("plane", process_key, planes[0])

    process_participant_key: dict[str, str] = (
        {} if collaboration_wide else {primary_process_id: process_key}
    )
    pools: list[BpmnPoolSpec] = []
    for participant in participants:
        participant_id = _required_id(participant)
        participant_key = keys.get(participant_id)
        process_ref = resolved_local_xml_id(
            participant,
            attribute_name="processRef",
        )
        if participant is primary_participant and not collaboration_wide:
            continue
        if process_ref:
            process_participant_key[process_ref] = participant_key
        bind_semantic_id("participant", participant_key, participant)
        pools.append(BpmnPoolSpec(
            key=participant_key,
            name=_name(participant),
            order=len(pools) + 1,
            black_box=not bool(process_ref),
            participant_binding=_participant_binding(participant),
        ))
        native_elements[participant_key] = participant

    lane_assignment: dict[str, str] = {}
    lane_reference_sites: dict[str, list[str]] = defaultdict(list)
    lanes: list[BpmnLaneSpec] = []

    def parse_lane_set(
        lane_set: ElementTree.Element,
        *,
        participant_key: str,
        owner_subprocess_key: str | None,
        parent_lane_key: str | None = None,
    ) -> None:
        lane_set_key = (
            parent_lane_key
            or owner_subprocess_key
            or f"{participant_key}:process"
        )
        _required_id(lane_set)
        bind_semantic_id("laneSet", lane_set_key, lane_set)
        lane_elements = lane_set.findall(_tag(MODEL_NS, "lane"))
        if not lane_elements:
            # An empty LaneSet is schema-valid semantic structure with no
            # native lane/canvas projection.  Its identity and exact position
            # remain authoritative in the normative occurrence graph.
            return
        for order, lane in enumerate(lane_elements):
            lane_id = _required_id(lane)
            lane_key = keys.get(lane_id)
            bind_semantic_id("lane", lane_key, lane)
            actor_binding = _lane_actor_binding(lane)
            if (
                actor_binding is not None
                and actor_binding.participant_affiliation is not None
            ):
                if (
                    actor_binding.participant_affiliation.participant_key
                    != participant_key
                    and actor_binding.mapping_state == "verified"
                ):
                    raise BpmnXmlCodecError(
                        "A verified lane participant affiliation does not match "
                        "the lane's BPMN participant"
                    )
                actor_binding = actor_binding.model_copy(
                    update={
                        "mapping_state": (
                            "needs_review"
                            if actor_binding.participant_affiliation.participant_key
                            != participant_key
                            else actor_binding.mapping_state
                        ),
                        "source_reference": (
                            BpmnLaneActorSourceReference(kind="manual")
                            if actor_binding.participant_affiliation.participant_key
                            != participant_key
                            else actor_binding.source_reference
                        ),
                        "participant_affiliation": (
                            actor_binding.participant_affiliation.model_copy(
                                update={"participant_key": participant_key}
                            )
                        )
                    }
                )
            lanes.append(BpmnLaneSpec(
                key=lane_key,
                name=_name(lane),
                pool_key=None if participant_key == process_key else participant_key,
                parent_lane_key=parent_lane_key,
                owner_subprocess_key=owner_subprocess_key if parent_lane_key is None else None,
                actor_binding=actor_binding,
                order=order,
            ))
            native_elements[lane_key] = lane
            for reference in lane.findall(_tag(MODEL_NS, "flowNodeRef")):
                if reference.attrib or list(reference):
                    raise BpmnXmlCodecError(
                        f"flowNodeRef in lane {lane_id!r} contains unconsumed metadata or child content"
                    )
                target = resolved_local_xml_id(reference)
                if not target:
                    raise BpmnXmlCodecError(
                        f"flowNodeRef in lane {lane_id!r} is explicitly empty"
                    )
                lane_reference_sites[target].append(lane_id)
                if target in lane_assignment:
                    raise BpmnXmlCodecError(
                        f"flowNodeRef {target!r} occurs more than once; one native node cannot preserve multiple lane assignments"
                    )
                lane_assignment[target] = lane_key
            child_sets = lane.findall(_tag(MODEL_NS, "childLaneSet"))
            if len(child_sets) > 1:
                raise BpmnXmlCodecError(
                    f"Lane {lane_id!r} has multiple childLaneSet occurrences"
                )
            child_set = child_sets[0] if child_sets else None
            if child_set is not None:
                if set(child_set.attrib) - {"id"}:
                    raise BpmnXmlCodecError(
                        "Named or attributed childLaneSets are not losslessly representable"
                    )
                parse_lane_set(
                    child_set,
                    participant_key=participant_key,
                    owner_subprocess_key=owner_subprocess_key,
                    parent_lane_key=lane_key,
                )

    subprocess_elements: dict[str, ElementTree.Element] = {}
    for process_id, process in process_by_id.items():
        participant_key = process_participant_key.get(process_id, process_key)
        lane_sets = process.findall(_tag(MODEL_NS, "laneSet"))
        if len(lane_sets) > 1:
            raise BpmnXmlCodecError(
                "Multiple LaneSets under one Process are not losslessly representable by the native lane model"
            )
        for lane_set in lane_sets:
            if set(lane_set.attrib) - {"id"}:
                raise BpmnXmlCodecError("Named or attributed LaneSets are not losslessly representable")
            parse_lane_set(lane_set, participant_key=participant_key, owner_subprocess_key=None)
        for item in process.iter():
            if _local_name(item.tag) in {"subProcess", "adHocSubProcess", "transaction"}:
                subprocess_elements[_required_id(item)] = item
    for subprocess_id, subprocess in subprocess_elements.items():
        process_owner = next(
            (process_id for process_id, process in process_by_id.items() if subprocess in list(process.iter())),
            primary_process_id,
        )
        participant_key = process_participant_key.get(process_owner, process_key)
        lane_sets = subprocess.findall(_tag(MODEL_NS, "laneSet"))
        if len(lane_sets) > 1:
            raise BpmnXmlCodecError(
                "Multiple LaneSets under one SubProcess are not losslessly representable"
            )
        for lane_set in lane_sets:
            if set(lane_set.attrib) - {"id"}:
                raise BpmnXmlCodecError("Named or attributed LaneSets are not losslessly representable")
            parse_lane_set(
                lane_set,
                participant_key=participant_key,
                owner_subprocess_key=keys.get(subprocess_id),
            )

    data_object_names = {
        _required_id(item): _name(item)
        for item in root.iter(_tag(MODEL_NS, "dataObject"))
    }
    root_data_stores = root.findall(_tag(MODEL_NS, "dataStore"))
    data_store_names = {
        _required_id(item): _name(item)
        for item in root_data_stores
    }
    category_values = {
        _required_id(item): item.attrib.get("value") or _name(item)
        for item in root.iter(_tag(MODEL_NS, "categoryValue"))
    }

    nodes: list[BpmnNodeSpec] = []
    node_xml_ids: set[str] = set()
    virtual_event_io_owners: dict[
        str,
        tuple[ElementTree.Element, str | None, str | None, str | None],
    ] = {}

    def parse_container(
        container: ElementTree.Element,
        *,
        participant_key: str,
        parent_subprocess_key: str | None,
    ) -> None:
        for element in list(container):
            local = _local_name(element.tag)
            node_type: str | None = None
            values: dict[str, object] = {}
            resolved_name: str | None = None
            if local in _TASK_TAGS:
                node_type = "bpmnTask"
                values["task_type"] = _TASK_TAGS[local]
            elif local in {"subProcess", "adHocSubProcess", "transaction"}:
                node_type = "bpmnSubProcess"
                values["is_ad_hoc"] = local == "adHocSubProcess"
                values["is_transaction"] = local == "transaction"
                values["triggered_by_event"] = _optional_xsd_boolean_attribute(
                    element,
                    "triggeredByEvent",
                )
            elif local == "callActivity":
                node_type = "bpmnCallActivity"
                called = element.attrib.get("calledElement")
                if called:
                    values["called_element"] = called
            elif local in _GATEWAY_TAGS:
                node_type = "bpmnGateway"
                values["gateway_type"] = _GATEWAY_TAGS[local]
            elif local in _EVENT_TAGS:
                node_type, behavior = _EVENT_TAGS[local]
                values["event_behavior"] = behavior
                values.update(_event_metadata(element, keys))
                if local == "boundaryEvent":
                    attached = resolved_local_xml_id(
                        element,
                        attribute_name="attachedToRef",
                    )
                    if not attached:
                        raise BpmnXmlCodecError("Imported boundaryEvent requires attachedToRef")
                    values["attached_to_key"] = keys.get(attached)
                    values["cancel_activity"] = element.attrib.get("cancelActivity", "true") in {"true", "1"}
            elif local == "dataObjectReference":
                node_type = "bpmnDataObject"
                reference = resolved_local_xml_id(
                    element,
                    attribute_name="dataObjectRef",
                )
                if reference and reference in data_object_names and not element.attrib.get("name"):
                    resolved_name = data_object_names[reference]
            elif local == "dataStoreReference":
                node_type = "bpmnDataStore"
                reference = resolved_local_xml_id(
                    element,
                    attribute_name="dataStoreRef",
                )
                if reference and reference in data_store_names and not element.attrib.get("name"):
                    resolved_name = data_store_names[reference]
            elif local == "textAnnotation":
                node_type = "bpmnAnnotation"
                text = element.find(_tag(MODEL_NS, "text"))
                if text is not None and (text.text or "").strip():
                    resolved_name = _assert_lossless_text(
                        text,
                        label=f"textAnnotation {_required_id(element)!r} text",
                    )
                else:
                    resolved_name = ""
            elif local == "group":
                node_type = "bpmnGroup"
                category_ref = resolved_local_xml_id(
                    element,
                    attribute_name="categoryValueRef",
                )
                values["category_value"] = category_values.get(category_ref or "", _name(element))
            elif local == "implicitThrowEvent":
                xml_id = _required_id(element)
                owner_key = keys.get(xml_id)
                bind_projection("event_io_owner", owner_key, element)
                native_elements[owner_key] = element
                virtual_event_io_owners[owner_key] = (
                    element,
                    lane_assignment.get(xml_id),
                    None if participant_key == process_key else participant_key,
                    parent_subprocess_key,
                )
                continue
            if node_type is None:
                continue
            xml_id = _required_id(element)
            node_xml_ids.add(xml_id)
            node_key = keys.get(xml_id)
            bind_semantic_id("node", node_key, element)
            definition_elements = [
                child
                for child in element
                if _local_name(child.tag) in _EVENT_DEFINITIONS
            ]
            for index, definition_element in enumerate(definition_elements):
                definition = _EVENT_DEFINITIONS[_local_name(definition_element.tag)]
                suffix = (
                    f"multiple:{index}:{definition}"
                    if len(definition_elements) > 1
                    else definition
                )
                bind_semantic_id(
                    "eventDefinition",
                    f"{node_key}:{suffix}",
                    definition_element,
                )
            lane_key = lane_assignment.get(xml_id)
            agent_binding = _agent_activity_binding(element)
            if agent_binding is not None and agent_binding.schema_version in {1, 2}:
                agent_binding = agent_binding.model_copy(update={
                    "human_review_activity_id": keys.get(
                        agent_binding.human_review_activity_id
                    ),
                    "manual_takeover_activity_id": keys.get(
                        agent_binding.manual_takeover_activity_id
                    ),
                    "failure_boundary_event_id": keys.get(
                        agent_binding.failure_boundary_event_id
                    ),
                })
            node = BpmnNodeSpec(
                key=node_key,
                node_type=node_type,  # type: ignore[arg-type]
                name=resolved_name if resolved_name is not None else _name(element),
                lane_key=lane_key,
                pool_key=None if participant_key == process_key else participant_key,
                parent_subprocess_key=parent_subprocess_key,
                is_for_compensation=element.attrib.get("isForCompensation") in {"true", "1"},
                execution_binding=_activity_execution_binding(element),
                agent_binding=agent_binding,
                **values,
            )
            nodes.append(node)
            native_elements[node.key] = element
            if node_type == "bpmnSubProcess":
                parse_container(element, participant_key=participant_key, parent_subprocess_key=node.key)

    for process_id, process in process_by_id.items():
        participant_key = process_participant_key.get(process_id, process_key)
        parse_container(process, participant_key=participant_key, parent_subprocess_key=None)
    if collaboration is not None:
        # Collaboration-scoped Artifacts are visible BPMN nodes in their own
        # right.  Keep them in the governed collaboration canvas instead of
        # treating their valid BPMNShapes as unrelated extras.
        parse_container(
            collaboration,
            participant_key=process_key,
            parent_subprocess_key=None,
        )

    # A depicted Activity/Event-owned DataInput/DataOutput is a genuine canvas node:
    # its BPMNShape and association route terminate on the ItemAwareElement,
    # not on the Activity rectangle.  An unshaped item remains the legacy
    # phantom endpoint represented by activity_item_key and projected visually
    # through its Activity owner.  The normative graph remains authoritative
    # for all optional tokens and compositor order in both cases.
    activity_nodes_by_key = {
        node.key: node
        for node in nodes
        if node.node_type in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}
    }
    activity_owner_key_by_element_identity = {
        id(native_elements[key]): key
        for key in activity_nodes_by_key
    }
    event_nodes_by_key = {
        node.key: node
        for node in nodes
        if node.node_type in {
            "bpmnStartEvent", "bpmnIntermediateEvent",
            "bpmnBoundaryEvent", "bpmnEndEvent",
        }
    }
    event_owner_key_by_element_identity = {
        id(native_elements[key]): key
        for key in event_nodes_by_key
    }
    io_owner_key_by_element_identity = {
        **activity_owner_key_by_element_identity,
        **event_owner_key_by_element_identity,
        **{
            id(owner[0]): owner_key
            for owner_key, owner in virtual_event_io_owners.items()
        },
    }
    activity_io_by_xml_id: dict[str, _ActivityIoProjection] = {}
    selected_shapes_by_reference_id = {
        reference: shape
        for shape in planes[0].findall(_tag(BPMNDI_NS, "BPMNShape"))
        if (
            reference := resolved_local_xml_id(
                shape,
                attribute_name="bpmnElement",
            )
        )
    }
    selected_shape_reference_ids = set(selected_shapes_by_reference_id)

    def indexed_io_anchor_key(
        owner_key: str,
        category: str,
        index: int,
        element: ElementTree.Element,
    ) -> str:
        if index == 0:
            return owner_key
        xml_id = element.attrib.get("id")
        if xml_id:
            return keys.get(xml_id)
        return keys.get(f"__{owner_key}:{category}:{index}")

    for owner_key, _activity in sorted(activity_nodes_by_key.items()):
        owner_element = native_elements[owner_key]
        io_specifications = owner_element.findall(
            _tag(MODEL_NS, "ioSpecification")
        )
        if len(io_specifications) > 1:
            # The pinned XSD already rejects this; retain an explicit adapter
            # invariant for callers projecting a pre-validated graph object.
            raise BpmnXmlCodecError(
                f"Activity {owner_element.attrib.get('id', owner_key)!r} has more than one ioSpecification"
            )
        if not io_specifications:
            continue
        direct_io_rule = embedded_subprocess_direct_io_rule()
        if semantic_rule_applies_to_native_child(
            direct_io_rule,
            owner_kind=_activity.node_type,
            child_element_qname=_tag(MODEL_NS, "ioSpecification"),
        ):
            raise BpmnXmlCodecError(
                "Embedded SubProcess, AdHocSubProcess, and Transaction "
                "elements must not define direct ioSpecification, "
                "DataInputs, DataOutputs, or DataAssociations "
                f"({direct_io_rule.rule_id})"
            )
        if (
            _activity.node_type == "bpmnCallActivity"
            and owner_element.attrib.get("calledElement")
        ):
            raise BpmnXmlCodecError(
                "CallActivity ioSpecification projection requires exact "
                "structural comparison with its resolved CallableElement"
            )
        io_specification = io_specifications[0]
        bind_semantic_id(
            "ioSpecification",
            owner_key,
            io_specification,
        )

        owner_io_by_xml_id: dict[str, _ActivityIoProjection] = {}
        owner_io_occurrence_counts: Counter[str] = Counter()
        for direction, local_name in (
            ("input", "dataInput"),
            ("output", "dataOutput"),
        ):
            for index, item in enumerate(
                io_specification.findall(_tag(MODEL_NS, local_name))
            ):
                xml_id = item.attrib.get("id")
                item_key = (
                    keys.get(xml_id)
                    if xml_id
                    else keys.get(
                        f"__{owner_key}:activity-io:{direction}:{index}"
                    )
                )
                bind_semantic_id("activityIo", item_key, item)
                visible = bool(xml_id and xml_id in selected_shape_reference_ids)
                if visible:
                    bind_projection("node", item_key, item)
                record = _ActivityIoProjection(
                    key=item_key,
                    owner_key=owner_key,
                    direction=direction,
                    element=item,
                    visible=visible,
                )
                owner_io_occurrence_counts[direction] += 1
                if xml_id:
                    activity_io_by_xml_id[xml_id] = record
                    owner_io_by_xml_id[xml_id] = record
                if visible:
                    data_state = item.find(_tag(MODEL_NS, "dataState"))
                    data_state_name = (
                        data_state.attrib.get("name")
                        if data_state is not None
                        else None
                    )
                    nodes.append(BpmnNodeSpec(
                        key=item_key,
                        node_type=(
                            "bpmnDataInput"
                            if direction == "input"
                            else "bpmnDataOutput"
                        ),
                        name=_name(item),
                        lane_key=_activity.lane_key,
                        pool_key=_activity.pool_key,
                        parent_subprocess_key=_activity.parent_subprocess_key,
                        io_owner_key=owner_key,
                        data_state=data_state_name or None,
                        collection=item.attrib.get("isCollection") in {"true", "1"},
                    ))
                    node_xml_ids.add(xml_id)

        owner_sets_by_xml_id: dict[str, tuple[str, str]] = {}
        owner_set_elements: list[tuple[str, str, ElementTree.Element]] = []
        owner_set_reference_targets: dict[tuple[str, str], list[str]] = (
            defaultdict(list)
        )
        for category, local_name, projection_ref_kind in (
            ("inputSet", "inputSet", "input_set_ref"),
            ("outputSet", "outputSet", "output_set_ref"),
        ):
            for index, io_set in enumerate(
                io_specification.findall(_tag(MODEL_NS, local_name))
            ):
                set_key = indexed_io_anchor_key(
                    owner_key,
                    category,
                    index,
                    io_set,
                )
                bind_semantic_id(category, set_key, io_set)
                owner_set_elements.append((category, set_key, io_set))
                if set_xml_id := io_set.attrib.get("id"):
                    owner_sets_by_xml_id[set_xml_id] = (category, set_key)
                for ordinal, reference in enumerate(
                    child
                    for child in io_set
                    if _local_name(child.tag).endswith("Refs")
                ):
                    bind_projection(
                        projection_ref_kind,
                        set_key,
                        reference,
                        ordinal=ordinal,
                    )

        # XML Schema constrains the referenced component kind but IDREF cannot
        # express the owning ioSpecification.  Enforce BPMN owner locality so a
        # typed projection never retargets one Activity's Set to another's IO.
        for category, _set_key, io_set in owner_set_elements:
            for reference in io_set:
                local_name = _local_name(reference.tag)
                if not local_name.endswith("Refs"):
                    continue
                target_xml_id = resolved_local_xml_id(reference)
                if not target_xml_id:
                    raise BpmnXmlCodecError(
                        f"{local_name} under Activity {owner_key!r} is empty"
                    )
                if local_name in {
                    "dataInputRefs", "optionalInputRefs",
                    "whileExecutingInputRefs",
                }:
                    target = owner_io_by_xml_id.get(target_xml_id)
                    valid = target is not None and target.direction == "input"
                elif local_name in {
                    "dataOutputRefs", "optionalOutputRefs",
                    "whileExecutingOutputRefs",
                }:
                    target = owner_io_by_xml_id.get(target_xml_id)
                    valid = target is not None and target.direction == "output"
                elif local_name == "outputSetRefs":
                    target_set = owner_sets_by_xml_id.get(target_xml_id)
                    valid = target_set is not None and target_set[0] == "outputSet"
                elif local_name == "inputSetRefs":
                    target_set = owner_sets_by_xml_id.get(target_xml_id)
                    valid = target_set is not None and target_set[0] == "inputSet"
                else:
                    continue
                if not valid:
                    raise BpmnXmlCodecError(
                        f"{local_name} under Activity {owner_key!r} must reference a sibling in the same ioSpecification"
                    )
                owner_set_reference_targets[(_set_key, local_name)].append(
                    target_xml_id
                )

        # BPMN's InputOutputSpecification semantics are stricter than the XSD
        # IDREF target types: every IO item participates in a primary Set,
        # optional/while-executing refs are subsets of that Set's primaries,
        # and Set cross-references are reciprocal.
        input_ids = {
            xml_id
            for xml_id, item in owner_io_by_xml_id.items()
            if item.direction == "input"
        }
        output_ids = {
            xml_id
            for xml_id, item in owner_io_by_xml_id.items()
            if item.direction == "output"
        }
        input_set_key_by_xml_id = {
            xml_id: set_key
            for xml_id, (category, set_key) in owner_sets_by_xml_id.items()
            if category == "inputSet"
        }
        output_set_key_by_xml_id = {
            xml_id: set_key
            for xml_id, (category, set_key) in owner_sets_by_xml_id.items()
            if category == "outputSet"
        }
        covered_inputs: set[str] = set()
        covered_outputs: set[str] = set()
        input_to_output: set[tuple[str, str]] = set()
        output_to_input: set[tuple[str, str]] = set()
        for category, set_key, _io_set in owner_set_elements:
            if category == "inputSet":
                primary = set(owner_set_reference_targets.get(
                    (set_key, "dataInputRefs"),
                    [],
                ))
                covered_inputs.update(primary)
                for local_name in {
                    "optionalInputRefs", "whileExecutingInputRefs",
                }:
                    if not set(owner_set_reference_targets.get(
                        (set_key, local_name),
                        [],
                    )).issubset(primary):
                        raise BpmnXmlCodecError(
                            f"{local_name} under Activity {owner_key!r} must be a subset of the same InputSet's dataInputRefs"
                        )
                for target_xml_id in owner_set_reference_targets.get(
                    (set_key, "outputSetRefs"),
                    [],
                ):
                    target_key = output_set_key_by_xml_id.get(target_xml_id)
                    if target_key is not None:
                        input_to_output.add((set_key, target_key))
            else:
                primary = set(owner_set_reference_targets.get(
                    (set_key, "dataOutputRefs"),
                    [],
                ))
                covered_outputs.update(primary)
                for local_name in {
                    "optionalOutputRefs", "whileExecutingOutputRefs",
                }:
                    if not set(owner_set_reference_targets.get(
                        (set_key, local_name),
                        [],
                    )).issubset(primary):
                        raise BpmnXmlCodecError(
                            f"{local_name} under Activity {owner_key!r} must be a subset of the same OutputSet's dataOutputRefs"
                        )
                for target_xml_id in owner_set_reference_targets.get(
                    (set_key, "inputSetRefs"),
                    [],
                ):
                    target_key = input_set_key_by_xml_id.get(target_xml_id)
                    if target_key is not None:
                        output_to_input.add((set_key, target_key))

        if (
            len(input_ids) != owner_io_occurrence_counts["input"]
            or input_ids - covered_inputs
        ):
            raise BpmnXmlCodecError(
                f"Every DataInput under Activity {owner_key!r} must be referenced by dataInputRefs in at least one sibling InputSet"
            )
        if (
            len(output_ids) != owner_io_occurrence_counts["output"]
            or output_ids - covered_outputs
        ):
            raise BpmnXmlCodecError(
                f"Every DataOutput under Activity {owner_key!r} must be referenced by dataOutputRefs in at least one sibling OutputSet"
            )
        if any(
            (output_key, input_key) not in output_to_input
            for input_key, output_key in input_to_output
        ) or any(
            (input_key, output_key) not in input_to_output
            for output_key, input_key in output_to_input
        ):
            raise BpmnXmlCodecError(
                f"InputSet/outputSetRefs and OutputSet/inputSetRefs under Activity {owner_key!r} must be reciprocal"
            )

    # Catch Events own DataOutputs and a single OutputSet; Throw Events own
    # DataInputs and a single InputSet.  When those ItemAwareElements are
    # depicted, retain them as real native nodes and keep the association's
    # visible endpoint on the item rather than remapping it to the Event.
    # implicitThrowEvent remains outside this native projection because the
    # typed canvas currently has no lossless node identity for it.
    for owner_key, event_node in sorted(event_nodes_by_key.items()):
        owner_element = native_elements[owner_key]
        direction = (
            "output" if event_node.event_behavior == "catch" else "input"
        )
        item_local_name = "dataOutput" if direction == "output" else "dataInput"
        set_local_name = "outputSet" if direction == "output" else "inputSet"
        primary_ref_name = (
            "dataOutputRefs" if direction == "output" else "dataInputRefs"
        )
        items = owner_element.findall(_tag(MODEL_NS, item_local_name))
        io_sets = owner_element.findall(_tag(MODEL_NS, set_local_name))
        if not items and not io_sets:
            continue
        if len(io_sets) != 1:
            raise BpmnXmlCodecError(
                f"Event {owner_element.attrib.get('id', owner_key)!r} with "
                f"{item_local_name} elements requires exactly one {set_local_name}"
            )

        io_set = io_sets[0]
        bind_semantic_id(set_local_name, owner_key, io_set)
        item_records: dict[str, _ActivityIoProjection] = {}
        item_count = 0
        for index, item in enumerate(items):
            item_count += 1
            xml_id = item.attrib.get("id")
            item_key = (
                keys.get(xml_id)
                if xml_id
                else keys.get(f"__{owner_key}:event-io:{direction}:{index}")
            )
            bind_semantic_id("activityIo", item_key, item)
            visible = bool(xml_id and xml_id in selected_shape_reference_ids)
            record = _ActivityIoProjection(
                key=item_key,
                owner_key=owner_key,
                direction=direction,
                element=item,
                visible=visible,
            )
            if xml_id:
                activity_io_by_xml_id[xml_id] = record
                item_records[xml_id] = record
            if not visible:
                continue
            bind_projection("node", item_key, item)
            data_state = item.find(_tag(MODEL_NS, "dataState"))
            nodes.append(BpmnNodeSpec(
                key=item_key,
                node_type=(
                    "bpmnDataOutput" if direction == "output"
                    else "bpmnDataInput"
                ),
                name=_name(item),
                lane_key=event_node.lane_key,
                pool_key=event_node.pool_key,
                parent_subprocess_key=event_node.parent_subprocess_key,
                io_owner_key=owner_key,
                data_state=(
                    data_state.attrib.get("name")
                    if data_state is not None
                    else None
                ),
                collection=item.attrib.get("isCollection") in {"true", "1"},
            ))
            node_xml_ids.add(xml_id)

        primary_targets: set[str] = set()
        reference_ordinal = 0
        for reference in io_set:
            if not _local_name(reference.tag).endswith("Refs"):
                continue
            bind_projection(
                "output_set_ref" if direction == "output" else "input_set_ref",
                owner_key,
                reference,
                ordinal=reference_ordinal,
            )
            reference_ordinal += 1
            target_xml_id = resolved_local_xml_id(reference)
            if not target_xml_id or target_xml_id not in item_records:
                raise BpmnXmlCodecError(
                    f"{_local_name(reference.tag)} under Event {owner_key!r} "
                    f"must reference its sibling {item_local_name}"
                )
            if _local_name(reference.tag) == primary_ref_name:
                primary_targets.add(target_xml_id)
        if item_count != len(item_records) or set(item_records) - primary_targets:
            raise BpmnXmlCodecError(
                f"Every {item_local_name} under Event {owner_key!r} must be "
                f"referenced by {primary_ref_name} in its sibling {set_local_name}"
            )

    # An ImplicitThrowEvent is not a standalone canvas node in this profile,
    # but its depicted DataInput and association are.  Bind the graph-only
    # owner occurrence explicitly and retain the visible item in the owner's
    # process/lane/subprocess scope.
    for owner_key, (
        owner_element,
        lane_key,
        pool_key,
        parent_subprocess_key,
    ) in sorted(virtual_event_io_owners.items()):
        items = owner_element.findall(_tag(MODEL_NS, "dataInput"))
        input_sets = owner_element.findall(_tag(MODEL_NS, "inputSet"))
        if not items and not input_sets:
            continue
        if len(input_sets) != 1:
            raise BpmnXmlCodecError(
                f"ImplicitThrowEvent {owner_key!r} with DataInputs requires exactly one InputSet"
            )
        input_set = input_sets[0]
        bind_semantic_id("inputSet", owner_key, input_set)
        item_records: dict[str, _ActivityIoProjection] = {}
        item_count = 0
        for index, item in enumerate(items):
            item_count += 1
            xml_id = item.attrib.get("id")
            item_key = (
                keys.get(xml_id)
                if xml_id
                else keys.get(f"__{owner_key}:event-io:input:{index}")
            )
            bind_semantic_id("activityIo", item_key, item)
            visible = bool(xml_id and xml_id in selected_shape_reference_ids)
            record = _ActivityIoProjection(
                key=item_key,
                owner_key=owner_key,
                direction="input",
                element=item,
                visible=visible,
            )
            if xml_id:
                activity_io_by_xml_id[xml_id] = record
                item_records[xml_id] = record
            if not visible:
                continue
            bind_projection("node", item_key, item)
            data_state = item.find(_tag(MODEL_NS, "dataState"))
            nodes.append(BpmnNodeSpec(
                key=item_key,
                node_type="bpmnDataInput",
                name=_name(item),
                lane_key=lane_key,
                pool_key=pool_key,
                parent_subprocess_key=parent_subprocess_key,
                io_owner_key=owner_key,
                data_state=(
                    data_state.attrib.get("name")
                    if data_state is not None
                    else None
                ),
                collection=item.attrib.get("isCollection") in {"true", "1"},
            ))
            node_xml_ids.add(xml_id)
        primary_targets: set[str] = set()
        reference_ordinal = 0
        for reference in input_set:
            if not _local_name(reference.tag).endswith("Refs"):
                continue
            bind_projection(
                "input_set_ref",
                owner_key,
                reference,
                ordinal=reference_ordinal,
            )
            reference_ordinal += 1
            target_xml_id = resolved_local_xml_id(reference)
            if not target_xml_id or target_xml_id not in item_records:
                raise BpmnXmlCodecError(
                    f"{_local_name(reference.tag)} under ImplicitThrowEvent "
                    f"{owner_key!r} must reference its sibling DataInput"
                )
            if _local_name(reference.tag) == "dataInputRefs":
                primary_targets.add(target_xml_id)
        if item_count != len(item_records) or set(item_records) - primary_targets:
            raise BpmnXmlCodecError(
                f"Every DataInput under ImplicitThrowEvent {owner_key!r} must "
                "be referenced by dataInputRefs in its sibling InputSet"
            )

    lane_assignable_ids = {
        xml_id
        for xml_id in node_xml_ids
        if next(
            (node.node_type for node in nodes if node.key == keys.get(xml_id)),
            None,
        ) not in {
            "bpmnDataObject", "bpmnDataStore", "bpmnDataInput", "bpmnDataOutput",
            "bpmnAnnotation", "bpmnGroup",
        }
    }
    unbound_lane_refs = sorted(set(lane_reference_sites) - lane_assignable_ids)
    if unbound_lane_refs:
        raise BpmnXmlCodecError(
            "Lane flowNodeRef values must resolve to imported FlowNodes: "
            + ", ".join(unbound_lane_refs)
        )

    endpoint_ids = set(node_xml_ids) | {_required_id(item) for item in participants}
    flows: list[BpmnFlowSpec] = []
    flow_xml_ids: set[str] = set()
    data_association_di_endpoints: dict[str, tuple[str, str]] = {}

    def add_flow(element: ElementTree.Element, kind: str) -> None:
        xml_id = _required_id(element)
        source = resolved_local_xml_id(element, attribute_name="sourceRef")
        target = resolved_local_xml_id(element, attribute_name="targetRef")
        if not source or not target or source not in endpoint_ids or target not in endpoint_ids:
            raise BpmnXmlCodecError(
                f"Imported {kind} {xml_id!r} must use in-document visible endpoints"
            )
        flow_xml_ids.add(xml_id)
        flow_key = keys.get(xml_id)
        bind_semantic_id("flow", flow_key, element)
        association_direction = element.attrib.get("associationDirection", "None")
        if association_direction not in {"None", "One", "Both"}:
            raise BpmnXmlCodecError(
                f"Association {xml_id!r} has an unsupported associationDirection lexical value"
            )
        direction = {"None": "none", "One": "one", "Both": "both"}[association_direction]
        conditions = element.findall(_tag(MODEL_NS, "conditionExpression"))
        if len(conditions) > 1:
            raise BpmnXmlCodecError(
                f"Flow {xml_id!r} contains more than one conditionExpression occurrence"
            )
        condition = conditions[0] if conditions else None
        condition_language = condition.attrib.get("language") if condition is not None else None
        if condition is not None:
            condition_text = (condition.text or "").strip()
        else:
            condition_text = ""
        if kind == "association" and "name" in element.attrib:
            raise BpmnXmlCodecError(
                f"Association {xml_id!r} name has no canonical standard-BPMN binding"
            )
        flows.append(BpmnFlowSpec(
            key=flow_key,
            source_key=keys.get(source),
            target_key=keys.get(target),
            flow_kind=kind,  # type: ignore[arg-type]
            name=element.attrib.get("name", ""),
            condition=condition_text,
            condition_language=condition_language,
            association_direction=direction,  # type: ignore[arg-type]
        ))
        native_elements[keys.get(xml_id)] = element

    def add_data_association(
        element: ElementTree.Element,
        *,
        kind: str,
    ) -> None:
        owner_element = parent_by_element_identity.get(id(element))
        owner_key = io_owner_key_by_element_identity.get(
            id(owner_element) if owner_element is not None else -1
        )
        if owner_key is None:
            raise BpmnXmlCodecError(
                "The DataAssociation owner is not supported by the native IO projection"
            )
        owner_node = activity_nodes_by_key.get(owner_key) or event_nodes_by_key.get(owner_key)
        if owner_node is None and owner_key not in virtual_event_io_owners:
            raise BpmnXmlCodecError(
                "The DataAssociation owner has no supported native IO identity"
            )
        if owner_key in activity_nodes_by_key:
            direct_io_rule = embedded_subprocess_direct_io_rule()
            if semantic_rule_applies_to_native_child(
                direct_io_rule,
                owner_kind=owner_node.node_type,
                child_element_qname=element.tag,
            ):
                raise BpmnXmlCodecError(
                    "Embedded SubProcess, AdHocSubProcess, and Transaction "
                    "elements must not define direct DataAssociations "
                    f"({direct_io_rule.rule_id})"
                )

        source_elements = element.findall(_tag(MODEL_NS, "sourceRef"))
        target_elements = element.findall(_tag(MODEL_NS, "targetRef"))
        source_refs = [resolved_local_xml_id(item) for item in source_elements]
        target_refs = [resolved_local_xml_id(item) for item in target_elements]
        if (
            len(source_refs) != 1
            or any(reference is None for reference in source_refs)
            or len(target_refs) != 1
            or target_refs[0] is None
        ):
            raise BpmnXmlCodecError(
                "A DataAssociation projection requires one distinct source endpoint and one target endpoint"
            )

        source_xml_id = source_refs[0]
        target_xml_id = target_refs[0]
        assert source_xml_id is not None and target_xml_id is not None
        if kind == "data_input":
            item_record = activity_io_by_xml_id.get(target_xml_id)
            external_xml_id = source_xml_id
            required_direction = "input"
        else:
            item_record = activity_io_by_xml_id.get(source_xml_id)
            external_xml_id = target_xml_id
            required_direction = "output"
        external_key = keys.get(external_xml_id)
        external_node = next(
            (node for node in nodes if node.key == external_key),
            None,
        )
        if (
            item_record is None
            or item_record.owner_key != owner_key
            or item_record.direction != required_direction
            or external_node is None
            or external_node.node_type not in {
                "bpmnDataObject", "bpmnDataStore",
                "bpmnDataInput", "bpmnDataOutput",
            }
            or external_node.io_owner_key is not None
        ):
            raise BpmnXmlCodecError(
                "A DataAssociation must bind an owner-scoped DataInput/DataOutput to one visible data element"
            )

        if owner_key in event_nodes_by_key:
            expected_kind = (
                "data_output"
                if owner_node.event_behavior == "catch"
                else "data_input"
            )
            if kind != expected_kind or not item_record.visible:
                raise BpmnXmlCodecError(
                    "Event DataAssociations require the BPMN catch/throw direction "
                    "and a depicted owner-scoped ItemAwareElement"
                )
        elif owner_key in virtual_event_io_owners:
            if kind != "data_input" or not item_record.visible:
                raise BpmnXmlCodecError(
                    "ImplicitThrowEvent DataInputAssociations require a depicted owner-scoped DataInput"
                )

        item_key = item_record.key
        item_element = item_record.element
        xml_id = _required_id(element)
        flow_key = keys.get(xml_id)
        bind_semantic_id("flow", flow_key, element)
        for ordinal, reference in enumerate(source_elements):
            bind_projection(
                "data_association_source_ref",
                flow_key,
                reference,
                ordinal=ordinal,
            )
        for ordinal, reference in enumerate(target_elements):
            bind_projection(
                "data_association_target_ref",
                flow_key,
                reference,
                ordinal=ordinal,
            )

        if kind == "data_input":
            source_key = external_key
            target_key = item_key if item_record.visible else owner_key
        else:
            source_key = item_key if item_record.visible else owner_key
            target_key = external_key
        flows.append(BpmnFlowSpec(
            key=flow_key,
            source_key=source_key,
            target_key=target_key,
            flow_kind=kind,  # type: ignore[arg-type]
            name=element.attrib.get("name", "") or item_element.attrib.get("name", ""),
            activity_item_key=item_key,
        ))
        flow_xml_ids.add(xml_id)
        native_elements[flow_key] = element
        data_association_di_endpoints[flow_key] = (
            source_xml_id,
            target_xml_id,
        )

    for process in processes:
        for element in process.iter():
            local = _local_name(element.tag)
            if local == "sequenceFlow":
                add_flow(element, "sequence")
            elif local == "association":
                add_flow(element, "association")
            elif local == "dataInputAssociation":
                add_data_association(element, kind="data_input")
            elif local == "dataOutputAssociation":
                add_data_association(element, kind="data_output")
    if collaboration is not None:
        for element in collaboration.findall(_tag(MODEL_NS, "messageFlow")):
            add_flow(element, "message")
        for element in collaboration.findall(_tag(MODEL_NS, "association")):
            add_flow(element, "association")

    default_sites: dict[str, list[str]] = defaultdict(list)
    for element in native_elements.values():
        if reference := resolved_local_xml_id(element, attribute_name="default"):
            default_sites[reference].append(_required_id(element))
    repeated_defaults = {
        reference: owners
        for reference, owners in default_sites.items()
        if len(owners) > 1
    }
    if repeated_defaults:
        raise BpmnXmlCodecError(
            "A default SequenceFlow cannot be declared by more than one source element"
        )
    sequence_elements = {
        _required_id(element): element
        for process in processes
        for element in process.iter(_tag(MODEL_NS, "sequenceFlow"))
    }
    for reference, owners in default_sites.items():
        flow_element = sequence_elements.get(reference)
        if (
            flow_element is None
            or resolved_local_xml_id(flow_element, attribute_name="sourceRef")
            != owners[0]
        ):
            raise BpmnXmlCodecError(
                f"Default reference {reference!r} must identify a SequenceFlow sourced by {owners[0]!r}"
            )

    default_flow_ids = {
        reference
        for element in native_elements.values()
        if (reference := resolved_local_xml_id(element, attribute_name="default"))
    }
    if default_flow_ids:
        flows = [
            flow.model_copy(update={
                "is_default": next(
                    (xml_id in default_flow_ids for xml_id, key in keys.values.items() if key == flow.key),
                    False,
                ),
            })
            for flow in flows
        ]

    messages: list[BpmnMessageSpec] = []
    for item in root.findall(_tag(MODEL_NS, "message")):
        message = BpmnMessageSpec(key=keys.get(_required_id(item)), name=item.attrib.get("name", ""))
        bind_semantic_id("message", message.key, item)
        messages.append(message)
        native_elements[message.key] = item
    conversations: list[BpmnConversationSpec] = []
    conversation_xml_ids: set[str] = set()
    conversation_links: list[BpmnConversationLinkSpec] = []
    conversation_link_xml_ids: set[str] = set()
    if collaboration is not None:
        def add_conversation(
            element: ElementTree.Element,
            *,
            parent_subconversation_key: str | None,
        ) -> None:
            local = _local_name(element.tag)
            if local not in {"conversation", "subConversation", "callConversation"}:
                return
            xml_id = _required_id(element)
            conversation_xml_ids.add(xml_id)
            participant_keys: list[str] = []
            for child in element.findall(_tag(MODEL_NS, "participantRef")):
                if child.attrib or list(child):
                    raise BpmnXmlCodecError(
                        f"participantRef on conversation {xml_id!r} contains unconsumed metadata"
                    )
                reference = resolved_local_xml_id(child)
                if not reference:
                    raise BpmnXmlCodecError(
                        f"participantRef on conversation {xml_id!r} is explicitly empty"
                    )
                participant_keys.append(keys.get(reference))
            message_flow_keys: list[str] = []
            for child in element.findall(_tag(MODEL_NS, "messageFlowRef")):
                if child.attrib or list(child):
                    raise BpmnXmlCodecError(
                        f"messageFlowRef on conversation {xml_id!r} contains unconsumed metadata"
                    )
                reference = resolved_local_xml_id(child)
                if not reference:
                    raise BpmnXmlCodecError(
                        f"messageFlowRef on conversation {xml_id!r} is explicitly empty"
                    )
                message_flow_keys.append(keys.get(reference))
            called = element.attrib.get("calledCollaborationRef")
            if "calledCollaborationRef" in element.attrib and not called:
                raise BpmnXmlCodecError(
                    f"Conversation {xml_id!r} has an explicitly empty calledCollaborationRef"
                )
            conversation_spec = BpmnConversationSpec(
                key=keys.get(xml_id),
                name=_name(element),
                conversation_type=local,  # type: ignore[arg-type]
                parent_subconversation_key=parent_subconversation_key,
                participant_keys=participant_keys,
                message_flow_keys=message_flow_keys,
                called_collaboration_ref=called,
            )
            bind_semantic_id("conversation", conversation_spec.key, element)
            conversations.append(conversation_spec)
            native_elements[conversation_spec.key] = element
            if local == "subConversation":
                for child in element:
                    if _local_name(child.tag) in {
                        "conversation", "subConversation", "callConversation",
                    }:
                        add_conversation(
                            child,
                            parent_subconversation_key=conversation_spec.key,
                        )

        for element in collaboration:
            add_conversation(element, parent_subconversation_key=None)
        for element in collaboration.findall(_tag(MODEL_NS, "conversationLink")):
            link_xml_id = _required_id(element)
            source = resolved_local_xml_id(element, attribute_name="sourceRef")
            target = resolved_local_xml_id(element, attribute_name="targetRef")
            participant_ids = {_required_id(item) for item in participants}
            if source in conversation_xml_ids and target in participant_ids:
                source, target = target, source
            if source not in participant_ids or target not in conversation_xml_ids:
                raise BpmnXmlCodecError("Imported conversationLink requires one Participant and one ConversationNode")
            link_spec = BpmnConversationLinkSpec(
                key=keys.get(link_xml_id),
                participant_key=keys.get(source),
                conversation_key=keys.get(target),
            )
            bind_semantic_id("conversationLink", link_spec.key, element)
            conversation_links.append(link_spec)
            native_elements[link_spec.key] = element
            conversation_link_xml_ids.add(link_xml_id)

    # The checksum-bound normative graph is the complete authority for every
    # schema-only, semantic-only, and wildcard occurrence.  The native adapter
    # below is intentionally a canvas projection, so absence from its typed
    # collections is not data loss.  Governed visual constructs are still
    # fail-closed by the exact BPMNShape/BPMNEdge reference-set checks below.

    participant_ids = {_required_id(item) for item in participants}
    plane = planes[0]
    expected_plane_reference = (
        _required_id(collaboration)
        if collaboration is not None
        else primary_process_id
    )
    if resolved_local_xml_id(plane, attribute_name="bpmnElement") != expected_plane_reference:
        raise BpmnXmlCodecError(
            "BPMNPlane bpmnElement must identify the imported Collaboration or Process"
        )

    direct_shapes = plane.findall(_tag(BPMNDI_NS, "BPMNShape"))
    if len(direct_shapes) != len(list(selected_diagram.iter(_tag(BPMNDI_NS, "BPMNShape")))):
        raise BpmnXmlCodecError(
            "Every BPMNShape must be a direct child of the one imported BPMNPlane"
        )
    selected_lane_xml_ids = {
        _required_id(item)
        for process in processes
        for item in process.iter(_tag(MODEL_NS, "lane"))
    }
    # A normative BPMN graph may contain standard or vendor drawable elements
    # for which Costruct has no specialised stencil.  Materialise each such DI
    # shape as an ordinary generic task-shaped BPMN node.  Its authoritative
    # QName, attributes, extensions, identity and owner remain in the
    # occurrence graph and its semantic/DI bindings below, so this projection
    # is editable without flattening the source XML.
    semantic_elements_by_xml_id = {
        xml_id: element
        for element in root.iter()
        if (xml_id := element.attrib.get("id"))
    }
    known_shape_references = participant_ids | selected_lane_xml_ids | node_xml_ids | conversation_xml_ids
    for shape in direct_shapes:
        reference = resolved_local_xml_id(shape, attribute_name="bpmnElement")
        element = semantic_elements_by_xml_id.get(reference or "")
        if not reference or element is None or reference in known_shape_references:
            continue
        owner = parent_by_element_identity.get(id(element))
        while owner is not None and owner.tag != _tag(MODEL_NS, "process"):
            owner = parent_by_element_identity.get(id(owner))
        owner_process_id = owner.attrib.get("id") if owner is not None else None
        node_key = keys.get(reference)
        nodes.append(BpmnNodeSpec(
            key=node_key,
            node_type="bpmnTask",
            name=_name(element),
            pool_key=process_participant_key.get(owner_process_id or ""),
        ))
        node_xml_ids.add(reference)
        known_shape_references.add(reference)
        bind_semantic_id("node", node_key, element)
        native_elements[node_key] = element

    required_shape_references = (
        (participant_ids if collaboration is not None else set())
        | selected_lane_xml_ids
        | node_xml_ids
        | conversation_xml_ids
    )
    # Unshaped Activity IO is a semantic-only phantom endpoint.  A supplied
    # BPMNShape made the item a required native node above, so it participates
    # in ordinary exact one-shape-per-node coverage.
    optional_activity_io_shape_references = {
        xml_id
        for xml_id, record in activity_io_by_xml_id.items()
        if not record.visible
    }
    allowed_shape_references = (
        required_shape_references | optional_activity_io_shape_references
    )
    shape_references: list[str] = []
    for shape in direct_shapes:
        reference = resolved_local_xml_id(shape, attribute_name="bpmnElement")
        bounds = shape.findall(_tag(DC_NS, "Bounds"))
        if not reference:
            raise BpmnXmlCodecError("Every BPMNShape requires a bpmnElement reference")
        if len(bounds) != 1:
            raise BpmnXmlCodecError(
                f"BPMNShape for {reference!r} requires exactly one direct Bounds occurrence"
            )
        shape_references.append(reference)
    shape_counts = Counter(shape_references)
    duplicate_shapes = sorted(reference for reference, count in shape_counts.items() if count != 1)
    missing_shapes = sorted(required_shape_references - set(shape_references))
    extra_shapes = sorted(set(shape_references) - allowed_shape_references)
    if duplicate_shapes or missing_shapes or extra_shapes:
        raise BpmnXmlCodecError(
            "BPMNShape coverage must be exactly one shape per visible imported element "
            f"(duplicates={duplicate_shapes!r}, missing={missing_shapes!r}, extra={extra_shapes!r})"
        )

    shape_bounds: dict[str, _Bounds] = {}
    diagram_shapes: list[BpmnDiagramShapeSpec] = []
    for shape in direct_shapes:
        reference = resolved_local_xml_id(shape, attribute_name="bpmnElement")
        bounds = shape.find(_tag(DC_NS, "Bounds"))
        if not reference or bounds is None:
            raise BpmnXmlCodecError("BPMNShape coverage audit failed unexpectedly")
        geometry = _Bounds(
            float(bounds.attrib["x"]), float(bounds.attrib["y"]),
            float(bounds.attrib["width"]), float(bounds.attrib["height"]),
        )
        shape_bounds[reference] = geometry
        key = keys.get(reference)
        bind_diagram_id("shape", key, shape)
        bind_projection("bounds", key, bounds)
        if reference in participant_ids:
            diagram_shapes.append(BpmnDiagramShapeSpec(
                key=key, shape_kind="participant",
                x=geometry.x, y=geometry.y, width=geometry.width, height=geometry.height,
                parent_key=process_key,
            ))
            if key != process_key:
                diagram_shapes.append(BpmnDiagramShapeSpec(
                    key=key, shape_kind="element",
                    x=geometry.x, y=geometry.y, width=geometry.width, height=geometry.height,
                    parent_key=process_key,
                ))
            continue
        node_key = key
        node = next((item for item in nodes if item.key == node_key), None)
        lane = next((item for item in lanes if item.key == node_key), None)
        conversation = next((item for item in conversations if item.key == node_key), None)
        if not node and not lane and not conversation:
            continue
        parent_key = (
            lane.parent_lane_key or lane.owner_subprocess_key or lane.pool_key or process_key
            if lane
            else (
                node.attached_to_key or node.parent_subprocess_key or node.lane_key or node.pool_key or process_key
                if node else process_key
            )
        )
        diagram_shapes.append(BpmnDiagramShapeSpec(
            key=node_key, shape_kind="element",
            x=geometry.x, y=geometry.y, width=geometry.width, height=geometry.height,
            parent_key=parent_key,
            lane_key=node.lane_key if node else (lane.key if lane else None),
            pool_key=node.pool_key if node else (lane.pool_key if lane else None),
        ))

    if not shape_bounds:
        raise BpmnXmlCodecError("Standard BPMN import requires BPMN DI shapes")
    if collaboration is None:
        # A process-only plane has no Participant shape; the serializer will
        # use only the non-semantic canvas root for persistence.
        pass
    elif collaboration_wide and not all(
        any(
            item.shape_kind == "participant" and item.key == keys.get(participant_id)
            for item in diagram_shapes
        )
        for participant_id in participant_ids
    ):
        raise BpmnXmlCodecError("Every Collaboration Participant requires a BPMNShape")
    elif not collaboration_wide and not any(
        item.shape_kind == "participant" and item.key == process_key
        for item in diagram_shapes
    ):
        raise BpmnXmlCodecError("The primary white-box Participant requires a BPMNShape")

    direct_edges = plane.findall(_tag(BPMNDI_NS, "BPMNEdge"))
    if len(direct_edges) != len(list(selected_diagram.iter(_tag(BPMNDI_NS, "BPMNEdge")))):
        raise BpmnXmlCodecError(
            "Every BPMNEdge must be a direct child of the one imported BPMNPlane"
        )
    # Do the same for extension/standard connector elements with resolvable
    # endpoints.  Association styling is the neutral canvas fallback; the
    # normative QName and every unedited token remain authoritative.
    known_endpoint_keys = {
        item.key for item in nodes
    } | {
        item.key for item in pools
    } | {
        item.key for item in conversations
    } | {process_key}
    for edge in direct_edges:
        reference = resolved_local_xml_id(edge, attribute_name="bpmnElement")
        element = semantic_elements_by_xml_id.get(reference or "")
        if (
            not reference
            or element is None
            or reference in flow_xml_ids
            or reference in conversation_link_xml_ids
        ):
            continue
        source = resolved_local_xml_id(element, attribute_name="sourceRef") or element.attrib.get("sourceRef")
        target = resolved_local_xml_id(element, attribute_name="targetRef") or element.attrib.get("targetRef")
        source_key = keys.get(source) if source else None
        target_key = keys.get(target) if target else None
        if source_key not in known_endpoint_keys or target_key not in known_endpoint_keys:
            continue
        edge_key = keys.get(reference)
        flows.append(BpmnFlowSpec(
            key=edge_key,
            source_key=source_key,
            target_key=target_key,
            flow_kind="association",
            name=element.attrib.get("name", ""),
        ))
        flow_xml_ids.add(reference)
        bind_semantic_id("flow", edge_key, element)
        native_elements[edge_key] = element

    expected_edge_references = flow_xml_ids | conversation_link_xml_ids
    edge_references: list[str] = []
    for edge in direct_edges:
        reference = resolved_local_xml_id(edge, attribute_name="bpmnElement")
        if not reference:
            raise BpmnXmlCodecError("Every BPMNEdge requires a bpmnElement reference")
        edge_references.append(reference)
    edge_counts = Counter(edge_references)
    duplicate_edges = sorted(reference for reference, count in edge_counts.items() if count != 1)
    missing_edges = sorted(expected_edge_references - set(edge_references))
    extra_edges = sorted(set(edge_references) - expected_edge_references)
    if duplicate_edges or missing_edges or extra_edges:
        raise BpmnXmlCodecError(
            "BPMNEdge coverage must be exactly one edge per imported flow/link "
            f"(duplicates={duplicate_edges!r}, missing={missing_edges!r}, extra={extra_edges!r})"
        )

    flows_by_xml = {xml_id: keys.get(xml_id) for xml_id in flow_xml_ids}
    links_by_xml = {xml_id: keys.get(xml_id) for xml_id in conversation_link_xml_ids}
    diagram_edges: list[BpmnDiagramEdgeSpec] = []
    flows_by_key = {item.key: item for item in flows}
    links_by_key = {item.key: item for item in conversation_links}
    for edge in direct_edges:
        reference = resolved_local_xml_id(edge, attribute_name="bpmnElement")
        if not reference:
            raise BpmnXmlCodecError("BPMNEdge coverage audit failed unexpectedly")
        edge_key = flows_by_xml.get(reference) or links_by_xml.get(reference)
        if not edge_key:
            raise BpmnXmlCodecError("BPMNEdge coverage audit failed unexpectedly")
        bind_diagram_id("edge", edge_key, edge)
        waypoint_elements = edge.findall(_tag(DI_NS, "waypoint"))
        for index, waypoint in enumerate(waypoint_elements):
            bind_projection("waypoint", edge_key, waypoint, ordinal=index)
        points = [
            (float(item.attrib["x"]), float(item.attrib["y"]))
            for item in waypoint_elements
        ]
        if len(points) < 2:
            raise BpmnXmlCodecError(f"BPMNEdge for {reference!r} requires at least two waypoints")
        if edge_key in flows_by_key:
            source_key = flows_by_key[edge_key].source_key
            target_key = flows_by_key[edge_key].target_key
            edge_kind = "flow"
        else:
            source_key = links_by_key[edge_key].participant_key
            target_key = links_by_key[edge_key].conversation_key
            edge_kind = "conversation_link"
        source_xml = next((xml_id for xml_id, key in keys.values.items() if key == source_key), None)
        target_xml = next((xml_id for xml_id, key in keys.values.items() if key == target_key), None)
        if source_xml not in shape_bounds or target_xml not in shape_bounds:
            raise BpmnXmlCodecError(f"BPMNEdge for {reference!r} has no endpoint shapes")
        di_source_xml, di_target_xml = data_association_di_endpoints.get(
            edge_key,
            (source_xml, target_xml),
        )
        # A supplied ItemAware Shape is the exact DI endpoint.  When the
        # semantic IO item is intentionally unshaped, the visible Activity is
        # the governed native endpoint.
        source_port_bounds = shape_bounds.get(di_source_xml, shape_bounds[source_xml])
        target_port_bounds = shape_bounds.get(di_target_xml, shape_bounds[target_xml])
        orthogonal = all(
            first[0] == second[0] or first[1] == second[1]
            for first, second in zip(points, points[1:], strict=False)
        )
        source_port = _nearest_port(points[0], source_port_bounds)
        target_port = _nearest_port(points[-1], target_port_bounds)
        diagram_edges.append(BpmnDiagramEdgeSpec(
            key=edge_key,
            edge_kind=edge_kind,  # type: ignore[arg-type]
            source_port=source_port,
            target_port=target_port,
            source_offset=_nearest_anchor_offset(points[0], source_port_bounds, source_port),
            target_offset=_nearest_anchor_offset(points[-1], target_port_bounds, target_port),
            source_point=BpmnPoint(x=points[0][0], y=points[0][1]),
            target_point=BpmnPoint(x=points[-1][0], y=points[-1][1]),
            waypoints=[BpmnPoint(x=x, y=y) for x, y in points[1:-1]],
            routing="smoothstep" if orthogonal else "straight",
        ))

    # The non-semantic canvas root is the clipping/translation boundary for
    # the exact imported DI.  It therefore encloses shapes, labels, and every
    # edge point rather than only the semantic shape rectangles.
    extent_x: list[float] = []
    extent_y: list[float] = []
    for item in shape_bounds.values():
        extent_x.extend((item.x, item.x + item.width))
        extent_y.extend((item.y, item.y + item.height))
    for label in selected_diagram.iter(_tag(BPMNDI_NS, "BPMNLabel")):
        bounds = label.find(_tag(DC_NS, "Bounds"))
        if bounds is not None:
            x = float(bounds.attrib["x"])
            y = float(bounds.attrib["y"])
            extent_x.extend((x, x + float(bounds.attrib["width"])))
            extent_y.extend((y, y + float(bounds.attrib["height"])))
    for edge in selected_diagram.iter(_tag(BPMNDI_NS, "BPMNEdge")):
        for point in edge.findall(_tag(DI_NS, "waypoint")):
            extent_x.append(float(point.attrib["x"]))
            extent_y.append(float(point.attrib["y"]))
    min_x, max_x = min(extent_x), max(extent_x)
    min_y, max_y = min(extent_y), max(extent_y)
    root_y = min_y - 24
    if collaboration is not None and primary_identity in shape_bounds:
        root_y = min(
            root_y,
            shape_bounds[primary_identity].y - (24 if collaboration_wide else 48),
        )
    root_bounds = _Bounds(
        min_x - 24,
        root_y,
        max(360, max_x - min_x + 48),
        max(240, max_y + 24 - root_y),
    )
    diagram_shapes.append(BpmnDiagramShapeSpec(
        key=process_key,
        shape_kind="canvas_root",
        x=root_bounds.x,
        y=root_bounds.y,
        width=root_bounds.width,
        height=root_bounds.height,
    ))

    diagram_flow_by_key = {
        edge.key: edge for edge in diagram_edges if edge.edge_kind == "flow"
    }
    flows = [
        flow.model_copy(update={
            "source_port": diagram_flow_by_key[flow.key].source_port,
            "target_port": diagram_flow_by_key[flow.key].target_port,
            "source_offset": diagram_flow_by_key[flow.key].source_offset,
            "target_offset": diagram_flow_by_key[flow.key].target_offset,
        })
        if flow.key in diagram_flow_by_key else flow
        for flow in flows
    ]

    document = BpmnProcessDocument(
        definitions_id=root.attrib.get("id"),
        collaboration_element_id=(
            _required_id(collaboration) if collaboration is not None else None
        ),
        collaboration_element_name=(
            (collaboration.attrib.get("name") or "").strip() or None
            if collaboration is not None else None
        ),
        definitions_target_namespace=root.attrib["targetNamespace"],
        process=BpmnProcessSpec(
            key=process_key,
            name=(
                (collaboration.attrib.get("name") or "").strip()
                if collaboration_wide and collaboration is not None
                else _name(
                    primary_participant
                    if primary_participant is not None
                    else primary_process
                )
            ) or _name(primary_process),
            process_element_id=primary_process_id,
            process_element_name=_name(primary_process),
            primary_participant_id=(
                None if collaboration_wide or primary_participant is None
                else _required_id(primary_participant)
            ),
            primary_participant_name=(
                None if collaboration_wide or primary_participant is None
                else _name(primary_participant)
            ),
            participant_binding=(
                _participant_binding(primary_participant)
                if primary_participant is not None else None
            ),
            view_binding=_process_view_binding(primary_process),
            catalogue_binding=_process_catalogue_binding(primary_process),
            is_executable=_optional_xsd_boolean_attribute(primary_process, "isExecutable"),
            x=root_bounds.x,
            y=root_bounds.y,
            minimum_width=root_bounds.width,
            minimum_height=root_bounds.height,
        ),
        pools=pools,
        lanes=lanes,
        nodes=nodes,
        flows=flows,
        messages=messages,
        conversations=conversations,
        conversation_links=conversation_links,
        diagram=BpmnDiagramSpec(
            diagram_element_id=diagrams[0].attrib.get("id"),
            plane_element_id=planes[0].attrib.get("id"),
            xml_id_bindings=diagram_id_bindings,
            shapes=diagram_shapes,
            edges=diagram_edges,
        ),
        xml_id_bindings=semantic_id_bindings,
        normative_document=normative_document,
        normative_projection_selection=selection,
        normative_projection_bindings=projection_bindings,
        lane_inference=BpmnLaneInference(enabled=False),
    )

    # Definitions/Collaboration/Participant metadata outside the ergonomic
    # native projection remains exact in the normative occurrence graph.

    # Labels, optional DI appearance attributes, foreign attributes and
    # alternate diagrams remain exact in the normative occurrence graph.  The
    # canvas consumes only geometry/routing fields it can edit; inability to
    # render an optional appearance token is advisory rather than an ingestion
    # gate.

    registry = normative_xsd_registry()
    reference_attributes = {
        (site.owner_type_qname, site.field_qname)
        for site in reference_site_manifest().attribute_sites
    }
    bindings: list[BpmnNativeAttributeBinding] = []
    for target_key, element in sorted(native_elements.items()):
        owned = _server_owned_native_attributes(document, target_key)
        values: list[BpmnXmlAttributeSpec] = []
        for raw_name, value in sorted(element.attrib.items()):
            namespace, local_name = split_clark(raw_name)
            if local_name in owned and not namespace:
                continue
            if namespace:
                # The normative occurrence graph is the lossless authority for
                # namespace-qualified wildcard attributes.  They do not need
                # a legacy native binding unless the canvas model edits them;
                # projection and canonical export retain the exact QName and
                # value from the graph.
                continue
            if split_clark(element.tag)[0] != MODEL_NS:
                # Vendor element attributes are governed by the preserved
                # occurrence graph; the native generic projection does not
                # reinterpret their schema.
                continue
            rule = registry.attribute_rule(
                element_qname=element.tag,
                namespace="",
                local_name=local_name,
            )
            if rule is None:
                raise BpmnXmlCodecError(
                    f"Native attribute {local_name!r} on {target_key!r} is not declared in this XSD context"
                )
            if (rule.owner_type_qname, rule.qname) in reference_attributes:
                # QName/IDREF identity is already resolved to occurrence keys
                # by the normative graph.  Do not flatten that authority into
                # a legacy raw-string attribute binding; graph operations and
                # canonical export retain the exact reference semantics.
                continue
            values.append(BpmnXmlAttributeSpec(local_name=local_name, value=value))
        if values:
            bindings.append(BpmnNativeAttributeBinding(
                key=keys.get(f"native-attributes:{target_key}"),
                target_key=target_key,
                attributes=values,
            ))
    # All projection members above are newly built. The authority graph is
    # read-only; copying it here adds no isolation to the native bindings.
    document = document.model_copy(update={"native_attribute_bindings": bindings})
    # The normative occurrence graph is now the complete token ledger. The
    # legacy adapter ledger remains for sidecar/native documents without it.
    if not allow_schema_errors:
        _assert_source_canonical_token_equivalence(root, document, verified_canonical_xml=verified_canonical_xml)
    return BpmnNormativeProjectionResult(
        document=document,
        selection=selection,
        occurrence_bindings=tuple(projection_bindings),
    )


def project_bpmn_normative_document(
    normative_document: BpmnNormativeDocumentV1,
    *,
    selected_process_occurrence_key: str | None = None,
    selected_diagram_occurrence_key: str | None = None,
    verified_serialized_xml: str | None = None,
) -> BpmnNormativeProjectionResult:
    """Deterministically re-lift native/canvas state from graph authority."""

    # Internal operation commits already performed strict serialization,
    # including XSD, references and exact graph round-trip checks. Reuse that
    # exact body while keeping ordinary callers on the strict path.
    raw = verified_serialized_xml
    if raw is None:
        raw = serialize_bpmn_normative_document(normative_document)
    elif (len(raw.encode("utf-8")) != normative_document.source_bytes
          or hashlib.sha256(raw.encode("utf-8")).hexdigest() != normative_document.source_sha256):
        raise BpmnXmlCodecError("Verified BPMN serialization does not match its source receipt")
    return _project_standard_bpmn_document(
        raw,
        normative_document,
        selected_process_occurrence_key=selected_process_occurrence_key,
        selected_diagram_occurrence_key=selected_diagram_occurrence_key,
        verified_canonical_xml=raw,
    )


def normative_native_projection_payload(
    document: BpmnProcessDocument,
) -> dict[str, object]:
    """Canonical payload of every persisted native/canvas projection field."""

    return canonical_semantic_document(document, include_authority=False, copy_result=False).model_dump(
        mode="json",
        exclude={"normative_document"},
    )


def normative_native_projection_equivalent(
    stored: BpmnProcessDocument,
    projected: BpmnProcessDocument,
) -> bool:
    """Compare the complete editable projection, including DI and bindings."""

    return normative_native_projection_payload(stored) == (
        normative_native_projection_payload(projected)
    )


def parse_standard_bpmn_document(
    xml: str | bytes,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    selected_process_xml_id: str | None = None,
    selected_diagram_xml_id: str | None = None,
    selected_view_token: str | None = None,
    allow_schema_errors: bool = False,
) -> BpmnProcessDocument:
    """Parse standard BPMN, then lift its native view from graph authority."""

    raw = xml.encode() if isinstance(xml, str) else bytes(xml)
    safe_root = safe_bpmn_xml_root(raw)
    safe_raw = etree.tostring(
        safe_root,
        encoding="UTF-8",
        xml_declaration=False,
    )
    normative_document = parse_bpmn_normative_document(
        raw,
        import_catalog=import_catalog,
        allow_schema_errors=allow_schema_errors,
    )
    root = ElementTree.fromstring(safe_raw)
    if root.find(f".//{_tag(COSTRUCT_NS, 'semanticDocument')}") is not None:
        if (
            selected_process_xml_id is not None
            or selected_diagram_xml_id is not None
            or selected_view_token is not None
        ):
            raise BpmnXmlCodecError(
                "Explicit standard-BPMN view selection is unavailable for legacy Costruct sidecars"
            )
        return parse_bpmn_document(safe_raw)
    views = normative_projection_views(normative_document)
    candidate_views = [
        view for view in views
        if (
            selected_process_xml_id is None
            or view.process_xml_id == selected_process_xml_id
        )
        and (
            selected_diagram_xml_id is None
            or view.diagram_xml_id == selected_diagram_xml_id
        )
        and (
            selected_view_token is None
            or view.view_token == selected_view_token
        )
    ]
    if not candidate_views:
        raise BpmnXmlCodecError(
            "No coherent BPMN projection view matches the selected Process/Diagram XML IDs"
        )
    first_projection_error: BpmnXmlCodecError | None = None
    for attempt, candidate in enumerate(candidate_views):
        if attempt >= MAX_IMPLICIT_PROJECTION_ATTEMPTS:
            raise BpmnProjectionViewBudgetError(
                "No projectable native BPMN view was found within the bounded "
                f"implicit search budget of {MAX_IMPLICIT_PROJECTION_ATTEMPTS}; "
                "select one of the graph-bound view tokens explicitly.",
                available_views=candidate_views,
            )
        try:
            return _project_standard_bpmn_document(
                safe_raw,
                normative_document,
                selected_process_occurrence_key=candidate.process_occurrence_key,
                selected_diagram_occurrence_key=candidate.diagram_occurrence_key,
                selected_projection_view=candidate,
                allow_schema_errors=allow_schema_errors,
            ).document
        except BpmnXmlCodecError as error:
            if first_projection_error is None:
                first_projection_error = error
            # An exact graph-bound token is an explicit user selection. Never
            # silently substitute another view when that projection is not
            # supported by the native/canvas adapter.
            if selected_view_token is not None:
                raise
    assert first_projection_error is not None
    raise first_projection_error
