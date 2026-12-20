from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Literal

from .capability_evidence_registry import capability_evidence_status
from .capability_manifest import process_modeling_capability_status


OMG_BPMN_202_SPEC_URL = "https://www.omg.org/spec/BPMN/2.0.2/PDF"
OMG_BPMN_202_MACHINE_READABLE_URL = "https://www.omg.org/spec/BPMN/machine-readable"
OMG_BPMN_202_XSD_URL = "https://www.omg.org/spec/BPMN/20100501/BPMN20.xsd"


@dataclass(frozen=True, slots=True)
class BpmnProcessModelingProfile:
    profile_id: str
    standard: str
    version: str
    target_conformance_class: str
    formal_conformance_claimed: bool
    description: str
    normative_spec_url: str
    machine_readable_url: str
    xsd_url: str


BPMN_PROCESS_MODELING_PROFILE = BpmnProcessModelingProfile(
    profile_id="costruct-bpmn-2.0.2-process-modeling-target-v1",
    standard="Business Process Model and Notation",
    version="2.0.2",
    target_conformance_class="Process Modeling Conformance",
    formal_conformance_claimed=False,
    description=(
        "Costruct's target profile is full BPMN 2.0.2 Process Modeling Conformance (Core, Process, "
        "Collaboration, and Conversation) plus BPMN DI. Operational authoring coverage is incomplete, "
        "so the conformance gate remains false and no formal OMG claim is made."
    ),
    normative_spec_url=OMG_BPMN_202_SPEC_URL,
    machine_readable_url=OMG_BPMN_202_MACHINE_READABLE_URL,
    xsd_url=OMG_BPMN_202_XSD_URL,
)


SupportLevel = Literal["supported", "supported_with_constraints", "planned", "unsupported"]
Coverage = Literal["complete", "partial", "missing", "not_applicable"]


@dataclass(frozen=True, slots=True)
class BpmnElementSupport:
    element: str
    category: str
    support: SupportLevel
    canvas_type: str | None
    constraints: str
    xml_elements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BpmnConformanceFamily:
    family: str
    spec_clause: str
    required_for_process_modeling: bool
    semantic_schema: Coverage
    canvas_persistence: Coverage
    xml_round_trip: Coverage
    validator_rules: Coverage
    evidence: str
    gap_code: str | None


SUPPORTED_ELEMENT_MATRIX: tuple[BpmnElementSupport, ...] = (
    BpmnElementSupport(
        "Process", "process", "supported_with_constraints", "bpmnContainer",
        "One Costruct process-map root; non-executable descriptive process.", ("process",),
    ),
    BpmnElementSupport(
        "Participant / Pool", "collaboration", "supported_with_constraints", "bpmnPool",
        "White-box participants contain a native process; black-box participants persist without a processRef or internal nodes.", ("participant",),
    ),
    BpmnElementSupport(
        "Lane / LaneSet", "process", "supported", "bpmnLane",
        "Arbitrarily nested LaneSets are persisted with bounded validation; role-owned lanes can be inferred deterministically.",
        ("laneSet", "childLaneSet", "lane"),
    ),
    BpmnElementSupport(
        "Start Event", "event", "supported_with_constraints", "bpmnStartEvent",
        "Top-level and event-subprocess starts support typed definitions; context and required expressions are validated.", ("startEvent",),
    ),
    BpmnElementSupport(
        "Intermediate Catch/Throw Event", "event", "supported_with_constraints", "bpmnIntermediateEvent",
        "Rendered as one canvas type with a typed event-definition payload.", ("intermediateCatchEvent", "intermediateThrowEvent"),
    ),
    BpmnElementSupport(
        "End Event", "event", "supported_with_constraints", "bpmnEndEvent",
        "None/message/signal/error/escalation/terminate/compensation definitions are represented.", ("endEvent",),
    ),
    BpmnElementSupport(
        "Task", "activity", "supported", "bpmnTask",
        "Generic, user, service, manual, script, business-rule, send, and receive task subtypes.",
        ("task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask", "receiveTask"),
    ),
    BpmnElementSupport(
        "Gateway", "gateway", "supported_with_constraints", "bpmnGateway",
        "Exclusive, parallel, inclusive, event-based, and complex gateway identity with structural branch validation.",
        ("exclusiveGateway", "parallelGateway", "inclusiveGateway", "eventBasedGateway", "complexGateway"),
    ),
    BpmnElementSupport(
        "Sequence Flow", "connecting_object", "supported", None,
        "Must remain within one participant; default and conditional metadata are validated.", ("sequenceFlow",),
    ),
    BpmnElementSupport(
        "Message Flow", "connecting_object", "supported", None,
        "Must cross participant boundaries and connect supported flow nodes.", ("messageFlow",),
    ),
    BpmnElementSupport(
        "Data Object Reference", "artifact", "supported_with_constraints", "bpmnDataObject",
        "Visual/reference semantics only; data associations are not yet authored by this profile.", ("dataObjectReference",),
    ),
    BpmnElementSupport(
        "Text Annotation", "artifact", "supported_with_constraints", "bpmnAnnotation",
        "Visual annotation only; association connectors are not yet authored by this profile.", ("textAnnotation",),
    ),
    BpmnElementSupport(
        "Sub-process / Event Sub-process / Transaction / Call Activity", "activity", "supported_with_constraints", "bpmnSubProcess",
        "Expanded subprocesses support bounded recursive nesting; event/transaction markers and calledElement round-trip canonically.",
        ("subProcess", "adHocSubProcess", "transaction", "callActivity"),
    ),
    BpmnElementSupport(
        "Boundary Event", "event", "supported_with_constraints", "bpmnBoundaryEvent",
        "Activity attachment, interrupting flag, event definition, canvas placement, and XML/DI round-trip are represented.", ("boundaryEvent",),
    ),
    BpmnElementSupport(
        "Association / Data Association", "connecting_object", "supported_with_constraints", None,
        "Association direction and activity-to-data input/output abstractions persist with orthogonal DI and canonical XML.",
        ("association", "dataInputAssociation", "dataOutputAssociation"),
    ),
    BpmnElementSupport(
        "Conversation / Sub-conversation / Call Conversation / Conversation Link", "conversation", "supported_with_constraints", "bpmnConversation",
        "Participant, message-flow, correlation, conversation-link, canvas, and canonical XML/DI references are validated.",
        ("conversation", "subConversation", "callConversation", "conversationLink"),
    ),
    BpmnElementSupport(
        "Data Store / Data Input / Data Output", "data", "supported_with_constraints", "bpmnDataStore",
        "Native canvas elements, collection/capacity metadata, data associations, and canonical model/DI XML are represented.",
        ("dataStore", "dataStoreReference", "dataInput", "dataOutput"),
    ),
    BpmnElementSupport(
        "Group / Category", "artifact", "supported_with_constraints", "bpmnGroup",
        "Groups and category values are native canvas artifacts with canonical category/group XML and DI.",
        ("group", "category", "categoryValue"),
    ),
    BpmnElementSupport(
        "Resource / Performer / Human Performer / Potential Owner", "human_interaction", "supported_with_constraints", None,
        "Resources and activity resource roles are typed, reference-validated, and round-trip in canonical BPMN XML.",
        ("resource", "performer", "humanPerformer", "potentialOwner"),
    ),
    BpmnElementSupport(
        "Choreography", "choreography", "unsupported", None,
        "Covered by the separate BPMN Choreography conformance type, not the Process Modeling target.", ("choreography",),
    ),
)


# OMG BPMN 2.0.2 §2.2.1 requires Core, Process (including Activities,
# Data, and Human Interaction), Collaboration, and Conversation packages.
# §2.2.2 enumerates their visible Process Modeling element families.  This
# matrix is the release gate: every required row must be complete before the
# product or a Goal may claim Process Modeling conformance.
PROCESS_MODELING_CONFORMANCE_MATRIX: tuple[BpmnConformanceFamily, ...] = (
    BpmnConformanceFamily(
        "Core (Infrastructure, Foundation, Common, Service)", "2.2.1; Clause 8", True,
        "partial", "partial", "partial", "partial",
        "Stable IDs, base elements, extension payloads, messages, and correlations are partially represented.",
        "core_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Process and Lane semantics", "2.2.1; Clause 10", True,
        "partial", "partial", "partial", "partial",
        "Processes, lanes, sequence flow, conditional/default metadata, and deterministic DI are implemented.",
        "process_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Activities and markers", "2.2.2; Clause 10.3", True,
        "partial", "partial", "partial", "partial",
        "Tasks, recursively nested embedded/event/ad-hoc subprocess, transaction, call activity, loop/multi-instance, and compensation markers round-trip; advanced activity attributes remain incomplete.",
        "activities_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Events", "2.2.2; Clause 10.5", True,
        "partial", "partial", "partial", "partial",
        "Start/intermediate/boundary/end definitions, attachment, cancel/link/multiple identity, and DI round-trip are typed; the complete event-definition attribute matrix remains incomplete.",
        "events_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Gateways", "2.2.2; Clause 10.6", True,
        "partial", "partial", "partial", "partial",
        "Exclusive, inclusive, parallel, event-based, and complex gateway identity round-trip; complete activation semantics remain outside structural modeling validation.",
        "gateways_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Data", "2.2.1, 2.2.2; Clause 10.4", True,
        "partial", "partial", "partial", "partial",
        "Data objects/stores/inputs/outputs and input/output associations round-trip; properties, item definitions, and full InputSet/OutputSet semantics remain incomplete.",
        "data_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Human Interaction", "2.2.1; Clause 10.3.4", True,
        "partial", "partial", "partial", "partial",
        "User/manual tasks, resources, performers, human performers, and potential owners round-trip; renderings and complete resource assignment expressions remain incomplete.",
        "human_interaction_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Collaboration", "2.2.1, 2.2.2; Clause 9", True,
        "partial", "partial", "partial", "partial",
        "White/black-box participants, pools, and message-flow participant rules are implemented; endpoint participant references and full message/correlation semantics remain incomplete.",
        "collaboration_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Conversation", "2.2.1, 2.2.2; Clause 9", True,
        "partial", "partial", "partial", "partial",
        "Conversation/sub-conversation/call-conversation/link semantics now have canvas and canonical XML/DI round-trip; participant associations and complete correlation choreography remain incomplete.",
        "conversation_package_incomplete",
    ),
    BpmnConformanceFamily(
        "Artifacts and Associations", "2.2.2; Clauses 9, 10", True,
        "partial", "partial", "partial", "partial",
        "Text annotations, data artifacts, groups/categories, and directed associations round-trip; correlation/compensation association specializations remain incomplete.",
        "artifact_association_package_incomplete",
    ),
    BpmnConformanceFamily(
        "BPMN Diagram Interchange", "Clause 12", True,
        "partial", "partial", "partial", "partial",
        "Canonical model/DI XML passes the checksum-pinned official OMG five-schema set offline; full label styles and arbitrary multi-plane import remain gated.",
        "bpmn_di_incomplete",
    ),
    BpmnConformanceFamily(
        "Visual Appearance", "2.2.3; Clause 7 and element notation clauses", True,
        "partial", "partial", "partial", "partial",
        "Native shapes distinguish supported element identities, but the exhaustive marker/label/style appearance matrix is not complete.",
        "visual_appearance_incomplete",
    ),
    BpmnConformanceFamily(
        "Structural Conformance", "2.2.4", True,
        "partial", "partial", "partial", "partial",
        "Typed references, containment, participant flow rules, and pinned XSD validation are present; exhaustive context/cardinality evidence is in progress.",
        "structural_conformance_incomplete",
    ),
    BpmnConformanceFamily(
        "Process Semantics", "2.2.5", True,
        "partial", "partial", "partial", "partial",
        "Graph reachability and selected event/gateway semantics are checked; the complete normative semantics matrix is not yet implemented.",
        "process_semantics_incomplete",
    ),
    BpmnConformanceFamily(
        "Attributes and Model Associations", "2.2.6", True,
        "partial", "partial", "partial", "partial",
        "The pinned registry records element/attribute declarations and structured bindings, but per-context association coverage remains incomplete.",
        "attribute_association_conformance_incomplete",
    ),
    BpmnConformanceFamily(
        "Extended and Optional Elements", "2.2.7", True,
        "partial", "partial", "partial", "partial",
        "Bounded structured semantic pass-through is available; lossless standard-document import and exhaustive optional-element evidence remain incomplete.",
        "extended_optional_elements_incomplete",
    ),
    BpmnConformanceFamily(
        "Visual Interchange", "2.2.8; Clause 12", True,
        "partial", "partial", "partial", "partial",
        "Native canonical DI is XSD-valid and orthogonal; arbitrary conformant external DI import is not yet lossless.",
        "visual_interchange_incomplete",
    ),
    BpmnConformanceFamily(
        "Choreography", "2.5; Clause 11", False,
        "missing", "missing", "missing", "missing",
        "Separate BPMN conformance type and intentionally outside this target.", None,
    ),
    BpmnConformanceFamily(
        "Process Execution / BPEL mapping", "2.3, 2.4; Clause 14", False,
        "not_applicable", "not_applicable", "not_applicable", "not_applicable",
        "Execution conformance and BPEL mapping are outside the modeling-only target.", None,
    ),
)


PROCESS_MODELING_REQUIRED_GATED_XML_ELEMENTS = frozenset({
    # Remaining Process Modeling families not covered by the native profile.
    "property",
    "resourceRole", "rendering",
    # Common/service and artifacts
    "interface", "operation", "endPoint",
    # Remaining collaboration/correlation structures.
    "participantAssociation", "correlationProperty",
    "correlationSubscription", "correlationPropertyBinding",
})


def supported_element_matrix_json() -> list[dict[str, object]]:
    return [asdict(item) for item in SUPPORTED_ELEMENT_MATRIX]


def supported_xml_element_names() -> frozenset[str]:
    return frozenset(
        name
        for item in SUPPORTED_ELEMENT_MATRIX
        if item.support in {"supported", "supported_with_constraints"}
        for name in item.xml_elements
    )


@lru_cache(maxsize=1)
def _runtime_executable_evidence_status_json() -> str:
    """Cache the immutable runtime evidence result, including safe failures.

    ``lru_cache`` does not cache exceptions. The activation verifier is an
    intentionally expensive source-integrity audit, so catching drift outside
    the cache caused the source tree to be parsed on every validation.
    """

    try:
        # Lazy import keeps the conservative baseline available even if an
        # integrity/source/fixture dependency is absent or has drifted.
        from .capability_builtin_coverage import activated_builtin_coverage_status

        value = dict(activated_builtin_coverage_status())
    except Exception as error:
        value = capability_evidence_status()
        value["builtin_coverage_activation"] = {
            "state": "fail_closed_integrity_error",
            "activated_evidence_count": 0,
            "activated_evidence_ids": [],
            "error_type": type(error).__name__,
            "runtime_receipts_accepted": False,
            "database_or_network_runner_executed_at_runtime": False,
        }
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _runtime_executable_evidence_status() -> dict[str, object]:
    """Return a copy-safe cached activation or fail-closed evidence result."""

    value = json.loads(_runtime_executable_evidence_status_json())
    if not isinstance(value, dict):  # pragma: no cover - internal invariant.
        raise TypeError("BPMN runtime evidence cache is not an object")
    return value


def clear_runtime_executable_evidence_status_cache() -> None:
    """Clear the public runtime cache after an explicit evidence reset."""

    _runtime_executable_evidence_status_json.cache_clear()


def process_modeling_conformance_status() -> dict[str, object]:
    required = [item for item in PROCESS_MODELING_CONFORMANCE_MATRIX if item.required_for_process_modeling]
    capability = process_modeling_capability_status()
    executable_evidence = _runtime_executable_evidence_status()
    gaps = list(dict.fromkeys([
        *[item.gap_code for item in required if item.gap_code],
        *[str(item) for item in capability.get("gap_codes", [])],
        *(
            ["bpmn_executable_capability_evidence_incomplete"]
            if executable_evidence.get("ready") is not True
            else []
        ),
    ]))
    return {
        "standard": "BPMN 2.0.2",
        "target": "Process Modeling Conformance",
        "ready": (
            capability.get("ready") is True
            and executable_evidence.get("ready") is True
            and not gaps
            and all(
            item.semantic_schema == item.canvas_persistence == item.xml_round_trip == item.validator_rules == "complete"
            for item in required
            )
        ),
        "formal_conformance_claimed": False,
        "gap_codes": gaps,
        "gap_evidence_count": capability.get("gap_evidence_count", 0),
        "residual_executable_evidence_count": executable_evidence.get("gap_evidence_count", 0),
        "capability": capability,
        "executable_evidence": executable_evidence,
        "families": [asdict(item) for item in PROCESS_MODELING_CONFORMANCE_MATRIX],
        "normative_spec_url": OMG_BPMN_202_SPEC_URL,
    }
