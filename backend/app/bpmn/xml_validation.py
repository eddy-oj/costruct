from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from io import BytesIO
from math import isfinite
from typing import Protocol
from xml.etree import ElementTree

from lxml import etree

from .conformance import (
    OMG_BPMN_202_XSD_URL,
    PROCESS_MODELING_REQUIRED_GATED_XML_ELEMENTS,
    supported_xml_element_names,
)
from .normative_codec import BpmnNormativeDocumentError, safe_bpmn_xml_root
from .normative_document import MAX_NORMATIVE_SOURCE_BYTES
from .reference_integrity import validate_bpmn_reference_integrity
from .schemas import BpmnValidationFinding, BpmnXmlValidationResult
from .semantic_rules import (
    embedded_subprocess_direct_io_rule,
    semantic_rule_applies_to_xml_child,
)
from .spatial_index import (
    StaticSpatialIndex as _StaticSpatialIndex,
)
from .spatial_index import (
    rectangle_spatial_bounds as _rectangle_spatial_bounds,
)
from .spatial_index import (
    segment_spatial_bounds as _segment_spatial_bounds,
)
from .validator import validation_report
from .xml_semantics import validate_bpmn_flow_ownership
from .xsd_registry import clark, normative_xsd_registry

BPMN_MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMN_DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
OMG_DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
OMG_DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
XML_SCHEMA_INSTANCE_NS = "http://www.w3.org/2001/XMLSchema-instance"
COSTRUCT_NS = "https://costruct.app/schema/bpmn/1.0"
MAX_XML_BYTES = MAX_NORMATIVE_SOURCE_BYTES
# Canonical layout reserves a small visual separator between adjacent lane
# bands.  A larger discontinuity means the sibling LaneSet no longer behaves
# as one partition, even when every individual Lane remains inside its owner.
CANONICAL_LANE_GUTTER = 16.0
DI_GEOMETRY_TOLERANCE = 0.5
DI_SHARED_ENDPOINT_STUB_MAX = 32.0
CANONICAL_PARTICIPANT_HEADER_HEIGHT = 48.0
CANONICAL_SUBPROCESS_LANE_HEADER_HEIGHT = 58.0
CANONICAL_LANE_CONTAINER_INSET = 16.0
BOUNDARY_EVENT_MIN_OVERLAP_RATIO = 0.20
BOUNDARY_EVENT_MAX_OVERLAP_RATIO = 0.55
# A malformed-but-parseable diagram can contain a quadratic number of real
# collisions.  Validation must remain fail-closed without allowing the report
# itself to grow quadratically with attacker-controlled DI geometry.
MAX_DI_COLLISION_FINDINGS_PER_CODE = 1024
MAX_DI_ROUTE_RELATION_CANDIDATE_WORK = 100_000
MAX_DI_COMPLETENESS_FINDINGS_PER_CODE = 1024
MAX_DI_COMPLETENESS_CANDIDATE_WORK = 10_000


class BpmnXsdValidationAdapter(Protocol):
    """Adapter boundary for a future pinned validator using OMG's XSD set."""

    @property
    def identity(self) -> str: ...

    def validate(self, xml: bytes) -> Iterable[BpmnValidationFinding]: ...


def _tag(namespace: str, local_name: str) -> str:
    return f"{{{namespace}}}{local_name}"


def _local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1]


def _namespace(value: str) -> str:
    return value[1:].split("}", 1)[0] if value.startswith("{") else ""


def _xsd_boolean(value: str | None) -> bool | None:
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    return None


def _finding(
    code: str,
    severity: str,
    message: str,
    *refs: str,
    data: Mapping[str, object] | None = None,
) -> BpmnValidationFinding:
    return BpmnValidationFinding(
        code=code,
        severity=severity,
        message=message,
        element_refs=list(refs),
        data=dict(data or {}),
    )


def validate_bpmn_xml(
    xml: str | bytes,
    *,
    xsd_adapter: BpmnXsdValidationAdapter | None = None,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    normative_authority: bool = False,
) -> BpmnXmlValidationResult:
    """Validate the supported XML/DI profile and optionally invoke pinned XSDs.

    The structural pass produces product-specific diagnostics, then the default
    checksum-pinned offline adapter executes the official OMG BPMN20/BPMNDI/DC/DI
    schema set.  The result records whether that normative pass actually ran.
    """

    raw = xml.encode() if isinstance(xml, str) else xml
    findings: list[BpmnValidationFinding] = []
    try:
        safe_root = safe_bpmn_xml_root(raw)
    except BpmnNormativeDocumentError as error:
        code = {
            "normative_xml_too_large": "xml_too_large",
            "normative_xml_unsafe_declaration": "unsafe_xml_declaration",
        }.get(error.code, "xml_parse_error")
        findings.append(_finding(code, "error", str(error)))
        return BpmnXmlValidationResult(
            report=validation_report("xml_di", findings),
            parsed_element_count=0,
            normative_schema_url=OMG_BPMN_202_XSD_URL,
        )
    # All legacy ElementTree consumers operate only on a serialization of the
    # hardened no-DTD/no-entity lxml tree, never on attacker-controlled bytes.
    safe_raw = etree.tostring(safe_root, encoding="UTF-8", xml_declaration=False)
    root = ElementTree.fromstring(safe_raw)

    namespace_by_prefix: dict[str, str] = {}
    for _event, (prefix, namespace) in ElementTree.iterparse(
        BytesIO(safe_raw), events=("start-ns",),
    ):
        namespace_by_prefix[prefix or ""] = namespace

    elements = list(root.iter())
    occurrence_ordinal_by_identity = {
        id(element): ordinal
        for ordinal, element in enumerate(elements, start=1)
    }
    lxml_elements = [
        element
        for element in safe_root.iter()
        if isinstance(element.tag, str)
    ]
    namespace_by_element: dict[ElementTree.Element, dict[str, str]] = {}
    if len(lxml_elements) == len(elements):
        namespace_by_element = {
            element: {
                prefix or "": namespace
                for prefix, namespace in lxml_element.nsmap.items()
            }
            for element, lxml_element in zip(elements, lxml_elements, strict=True)
        }
    target_namespace = root.attrib.get("targetNamespace", "")

    def resolved_document_qname_reference(
        element: ElementTree.Element,
        value: str | None,
        *,
        diagram_reference: bool = False,
    ) -> str | None:
        if value is None or ":" not in value:
            return value
        prefix, local_name = value.split(":", 1)
        namespace = namespace_by_element.get(element, namespace_by_prefix).get(prefix)
        local_namespaces = {target_namespace} if target_namespace else set()
        if diagram_reference:
            local_namespaces.update({BPMN_DI_NS, OMG_DI_NS})
        return local_name if namespace in local_namespaces else value

    def effective_type_qname(element: ElementTree.Element) -> str | None:
        raw_type = element.attrib.get(
            _tag(XML_SCHEMA_INSTANCE_NS, "type"),
            "",
        ).strip()
        if raw_type:
            if ":" in raw_type:
                prefix, local_name = raw_type.split(":", 1)
                namespace = namespace_by_element.get(
                    element, namespace_by_prefix,
                ).get(prefix)
            else:
                local_name = raw_type
                namespace = namespace_by_element.get(
                    element, namespace_by_prefix,
                ).get("", "")
            if namespace:
                return _tag(namespace, local_name)
        return normative_xsd_registry().element_type(element.tag)

    findings.extend(validate_bpmn_flow_ownership(
        root,
        resolve_reference=lambda element, value: resolved_document_qname_reference(
            element, value,
        ) or value,
    ))
    if root.tag != _tag(BPMN_MODEL_NS, "definitions"):
        findings.append(_finding("definitions_root_missing", "error", "The XML root must be bpmn:definitions in the BPMN 2.0 model namespace."))
    identifiers = [element.attrib["id"] for element in elements if element.attrib.get("id")]
    for identifier, count in Counter(identifiers).items():
        if count > 1:
            findings.append(_finding("duplicate_xml_id", "error", f"XML ID {identifier!r} is declared more than once.", f"xml:{identifier}"))
    known_ids = set(identifiers)
    elements_by_id = {
        element.attrib["id"]: element
        for element in elements
        if element.attrib.get("id")
    }
    parent_by_element = {
        child: parent
        for parent in elements
        for child in list(parent)
    }

    def validate_typed_attribute_ref(
        element: ElementTree.Element,
        attribute: str,
        target_names: set[str],
        *,
        code: str,
    ) -> None:
        value = resolved_document_qname_reference(
            element, element.attrib.get(attribute),
        )
        if not value:
            return
        # A namespace-qualified QName may resolve through a declared external
        # BPMN import.  Native canonical references are local generated IDs and
        # are checked exhaustively here.
        if ":" in value:
            return
        target = elements_by_id.get(value)
        if target is None or _local_name(target.tag) not in target_names:
            findings.append(_finding(
                code, "error",
                f"{_local_name(element.tag)}@{attribute} references a missing or incompatible BPMN element.",
                f"xml:{element.attrib.get('id', _local_name(element.tag))}", f"xml:{value}",
            ))

    activity_names = {
        "task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask", "receiveTask",
        "subProcess", "adHocSubProcess", "transaction", "callActivity",
    }
    typed_attribute_refs = {
        "default": {"sequenceFlow"},
        "messageRef": {"message"},
        "signalRef": {"signal"},
        "errorRef": {"error"},
        "escalationRef": {"escalation"},
        "activityRef": activity_names,
        "processRef": {"process"},
        "categoryValueRef": {"categoryValue"},
        "dataObjectRef": {"dataObject"},
        "dataStoreRef": {"dataStore"},
        "attachedToRef": activity_names,
    }
    for element in elements:
        for attribute, target_names in typed_attribute_refs.items():
            if attribute in element.attrib:
                validate_typed_attribute_ref(
                    element, attribute, target_names, code="xml_typed_reference_unresolved",
                )
        default_ref = resolved_document_qname_reference(
            element, element.attrib.get("default"),
        )
        if default_ref and default_ref in elements_by_id:
            default_flow = elements_by_id[default_ref]
            default_source_ref = resolved_document_qname_reference(
                default_flow, default_flow.attrib.get("sourceRef"),
            )
            if default_source_ref != element.attrib.get("id"):
                findings.append(_finding(
                    "xml_default_flow_source_mismatch", "error",
                    "A default sequence flow must originate at the element that declares it.",
                    f"xml:{element.attrib.get('id', _local_name(element.tag))}", f"xml:{default_ref}",
                ))

    canonical_passthrough_names: set[str] = set()
    canonical_payload: dict[str, object] | None = None
    canonical_element = root.find(
        f".//{_tag(BPMN_MODEL_NS, 'extensionElements')}/{_tag(COSTRUCT_NS, 'semanticDocument')}"
    )
    if canonical_element is not None and canonical_element.text:
        try:
            decoded_payload = json.loads(canonical_element.text)
            canonical_payload = decoded_payload if isinstance(decoded_payload, dict) else None
            pending = [
                item.get("element")
                for item in (canonical_payload or {}).get("semantic_extensions", [])
                if isinstance(item, dict)
            ]
            while pending:
                item = pending.pop()
                if not isinstance(item, dict):
                    continue
                local_name = item.get("local_name")
                if isinstance(local_name, str):
                    canonical_passthrough_names.add(local_name)
                children = item.get("children")
                if isinstance(children, list):
                    pending.extend(children)
        except (json.JSONDecodeError, TypeError):
            pass
    supported = set(supported_xml_element_names()) | canonical_passthrough_names | {
        "definitions", "collaboration", "laneSet", "childLaneSet", "flowNodeRef", "extensionElements",
        "incoming", "outgoing", "conditionExpression", "documentation",
        "ioSpecification", "inputSet", "outputSet",
        "dataInputRefs", "optionalInputRefs", "whileExecutingInputRefs",
        "outputSetRefs", "dataOutputRefs", "optionalOutputRefs",
        "whileExecutingOutputRefs", "inputSetRefs",
        "sourceRef", "targetRef", "transformation", "assignment", "from", "to",
        "resourceRef", "participantRef",
        "messageFlowRef", "correlationKeyRef", "text",
        "condition", "timeDate", "timeDuration", "timeCycle", "dataState",
        "message", "signal", "error", "escalation",
        "resource", "performer", "humanPerformer", "potentialOwner",
        "dataObject", "dataStore", "dataStoreReference", "dataInput", "dataOutput",
        "dataInputAssociation", "dataOutputAssociation", "group", "category", "categoryValue",
        "association", "subProcess", "adHocSubProcess", "transaction", "callActivity",
        "boundaryEvent", "complexGateway", "standardLoopCharacteristics", "multiInstanceLoopCharacteristics",
        "conversation", "subConversation", "callConversation", "conversationLink", "correlationKey",
        "messageEventDefinition", "timerEventDefinition", "signalEventDefinition",
        "errorEventDefinition", "escalationEventDefinition", "conditionalEventDefinition",
        "compensateEventDefinition", "terminateEventDefinition", "cancelEventDefinition", "linkEventDefinition",
    }
    for element in elements:
        if (
            not normative_authority
            and _namespace(element.tag) == BPMN_MODEL_NS
            and _local_name(element.tag) not in supported
        ):
            local_name = _local_name(element.tag)
            if local_name in PROCESS_MODELING_REQUIRED_GATED_XML_ELEMENTS:
                findings.append(_finding(
                    "required_process_modeling_xml_element_gated", "error",
                    f"BPMN element {local_name!r} is required by the full Process Modeling target but is not yet covered by Costruct canvas/XML round trip.",
                    f"xml:{element.attrib.get('id') or local_name}",
                ))
                continue
            findings.append(_finding(
                "unsupported_bpmn_xml_element", "error",
                f"BPMN element {local_name!r} is outside the current operational authoring profile.",
                f"xml:{element.attrib.get('id') or local_name}",
            ))

    process_ids = {element.attrib.get("id") for element in elements if element.tag == _tag(BPMN_MODEL_NS, "process")}
    for participant in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, "participant")):
        process_ref = resolved_document_qname_reference(
            participant, participant.attrib.get("processRef"),
        )
        if process_ref and ":" not in process_ref and process_ref not in process_ids:
            findings.append(_finding("participant_process_ref_missing", "error", "A participant references a missing process.", f"xml:{participant.attrib.get('id', 'participant')}"))

    flow_ids: set[str] = set()
    flow_endpoints: dict[str, tuple[str, str]] = {}
    data_association_io_owner_fallbacks: dict[
        str,
        tuple[str | None, str | None],
    ] = {}
    for flow_name in ("sequenceFlow", "messageFlow", "association", "conversationLink"):
        for flow in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, flow_name)):
            if flow.attrib.get("id"):
                flow_ids.add(flow.attrib["id"])
            endpoint_references: dict[str, str | None] = {}
            for attribute in ("sourceRef", "targetRef"):
                reference = resolved_document_qname_reference(
                    flow, flow.attrib.get(attribute),
                )
                endpoint_references[attribute] = reference
                if not reference or (":" not in reference and reference not in known_ids):
                    findings.append(_finding("xml_flow_endpoint_missing", "error", f"{flow_name} references a missing {attribute}.", f"xml:{flow.attrib.get('id', flow_name)}"))
            source_ref = endpoint_references.get("sourceRef")
            target_ref = endpoint_references.get("targetRef")
            if (
                flow.attrib.get("id")
                and source_ref
                and target_ref
                and ":" not in source_ref
                and ":" not in target_ref
            ):
                flow_endpoints[flow.attrib["id"]] = (
                    source_ref, target_ref,
                )
                if flow_name == "conversationLink":
                    endpoint_names = {
                        _local_name(elements_by_id[value].tag)
                        for value in (source_ref, target_ref)
                        if value in elements_by_id
                    }
                    if not (
                        "participant" in endpoint_names
                        and endpoint_names & {"conversation", "subConversation", "callConversation"}
                    ):
                        findings.append(_finding(
                            "conversation_link_endpoint_kinds_invalid", "error",
                            "A Conversation Link must connect one Participant and one Conversation Node.",
                            f"xml:{flow.attrib.get('id', 'conversationLink')}",
                        ))

    explicit_flow_association_findings: set[tuple[str, str, str]] = set()
    for flow_node in elements:
        flow_node_id = flow_node.attrib.get("id", "")
        for association in flow_node:
            association_name = _local_name(association.tag)
            if (
                _namespace(association.tag) != BPMN_MODEL_NS
                or association_name not in {"incoming", "outgoing"}
            ):
                continue
            flow_ref = resolved_document_qname_reference(
                association, (association.text or "").strip(),
            ) or ""
            if not flow_ref or ":" in flow_ref:
                continue
            flow = elements_by_id.get(flow_ref)
            if flow is None or _local_name(flow.tag) != "sequenceFlow":
                continue
            endpoint_attribute = (
                "sourceRef" if association_name == "outgoing" else "targetRef"
            )
            actual_endpoint = resolved_document_qname_reference(
                flow, flow.attrib.get(endpoint_attribute),
            )
            if (
                not actual_endpoint
                or ":" in actual_endpoint
                or actual_endpoint == flow_node_id
            ):
                continue
            code = (
                "xml_flow_node_outgoing_source_mismatch"
                if association_name == "outgoing"
                else "xml_flow_node_incoming_target_mismatch"
            )
            key = (code, flow_node_id, flow_ref)
            if key in explicit_flow_association_findings:
                continue
            explicit_flow_association_findings.add(key)
            findings.append(_finding(
                code, "error",
                f"An explicit FlowNode {association_name} reference must name a SequenceFlow whose {endpoint_attribute} is that FlowNode.",
                f"xml:{flow_node_id or _local_name(flow_node.tag)}",
                f"xml:{flow_ref}", f"xml:{actual_endpoint}",
            ))

    # InputOutputSpecification has BPMN semantic constraints that IDREF typing
    # and the official XSD cannot express.  Validate them on the shared raw and
    # canonical XML path so an adapter cannot bypass owner/cardinality rules.
    direct_io_rule = embedded_subprocess_direct_io_rule()
    for io_specification in (
        element for element in elements
        if element.tag == _tag(BPMN_MODEL_NS, "ioSpecification")
    ):
        owner = parent_by_element.get(io_specification)
        io_specification_id = io_specification.attrib.get("id")
        io_specification_ref = (
            f"xml:{io_specification_id}"
            if io_specification_id
            else (
                "xml:occurrence:"
                f"{occurrence_ordinal_by_identity[id(io_specification)]:08d}:"
                "ioSpecification"
            )
        )
        owner_ref = (
            owner.attrib.get("id", _local_name(owner.tag))
            if owner is not None
            else "ioSpecification"
        )
        if (
            owner is not None
            and semantic_rule_applies_to_xml_child(
                direct_io_rule,
                owner_element_qname=owner.tag,
                child_element_qname=io_specification.tag,
                owner_effective_type_qname=effective_type_qname(owner),
            )
        ):
            findings.append(_finding(
                "xml_embedded_subprocess_direct_io_forbidden",
                "error",
                "An embedded SubProcess must not define direct DataInputs, DataOutputs, or ioSpecification; only indirect loop data is permitted.",
                io_specification_ref,
                f"xml:{owner_ref}",
                data={"normative_rule_id": direct_io_rule.rule_id},
            ))
            continue
        if (
            owner is not None
            and effective_type_qname(owner) == _tag(
                BPMN_MODEL_NS, "tCallActivity"
            )
            and owner.attrib.get("calledElement")
        ):
            findings.append(_finding(
                "xml_call_activity_io_callable_match_unverified",
                "error",
                "A CallActivity ioSpecification must exactly match its resolved CallableElement; this structural comparison is not yet supported.",
                f"xml:{owner_ref}",
            ))
            continue
        data_inputs = io_specification.findall(_tag(BPMN_MODEL_NS, "dataInput"))
        data_outputs = io_specification.findall(_tag(BPMN_MODEL_NS, "dataOutput"))
        input_sets = io_specification.findall(_tag(BPMN_MODEL_NS, "inputSet"))
        output_sets = io_specification.findall(_tag(BPMN_MODEL_NS, "outputSet"))
        input_elements = set(data_inputs)
        output_elements = set(data_outputs)
        input_set_elements = set(input_sets)
        output_set_elements = set(output_sets)
        covered_inputs: set[ElementTree.Element] = set()
        covered_outputs: set[ElementTree.Element] = set()
        input_to_output: set[tuple[ElementTree.Element, ElementTree.Element]] = set()
        output_to_input: set[tuple[ElementTree.Element, ElementTree.Element]] = set()

        def targets(
            io_set: ElementTree.Element,
            local_name: str,
        ) -> list[tuple[ElementTree.Element, ElementTree.Element | None]]:
            result: list[tuple[ElementTree.Element, ElementTree.Element | None]] = []
            for site in io_set.findall(_tag(BPMN_MODEL_NS, local_name)):
                reference = resolved_document_qname_reference(
                    site, (site.text or "").strip(),
                ) or ""
                result.append((site, elements_by_id.get(reference)))
            return result

        for input_set in input_sets:
            primary = {
                target
                for _site, target in targets(input_set, "dataInputRefs")
                if target in input_elements
            }
            covered_inputs.update(primary)
            for local_name, code in (
                ("optionalInputRefs", "xml_io_optional_input_not_primary"),
                (
                    "whileExecutingInputRefs",
                    "xml_io_while_executing_input_not_primary",
                ),
            ):
                for site, target in targets(input_set, local_name):
                    if target not in primary:
                        findings.append(_finding(
                            code,
                            "error",
                            f"{local_name} must be a subset of the same InputSet's dataInputRefs.",
                            f"xml:{site.text or local_name}", f"xml:{owner_ref}",
                        ))
            for site_name in (
                "dataInputRefs", "optionalInputRefs",
                "whileExecutingInputRefs",
            ):
                for site, target in targets(input_set, site_name):
                    if target not in input_elements:
                        findings.append(_finding(
                            "xml_io_set_reference_owner_mismatch",
                            "error",
                            f"{site_name} must target a DataInput in the same ioSpecification.",
                            f"xml:{site.text or site_name}", f"xml:{owner_ref}",
                        ))
            for site, target in targets(input_set, "outputSetRefs"):
                if target not in output_set_elements:
                    findings.append(_finding(
                        "xml_io_set_reference_owner_mismatch",
                        "error",
                        "outputSetRefs must target an OutputSet in the same ioSpecification.",
                        f"xml:{site.text or 'outputSetRefs'}", f"xml:{owner_ref}",
                    ))
                else:
                    input_to_output.add((input_set, target))

        for output_set in output_sets:
            primary = {
                target
                for _site, target in targets(output_set, "dataOutputRefs")
                if target in output_elements
            }
            covered_outputs.update(primary)
            for local_name, code in (
                ("optionalOutputRefs", "xml_io_optional_output_not_primary"),
                (
                    "whileExecutingOutputRefs",
                    "xml_io_while_executing_output_not_primary",
                ),
            ):
                for site, target in targets(output_set, local_name):
                    if target not in primary:
                        findings.append(_finding(
                            code,
                            "error",
                            f"{local_name} must be a subset of the same OutputSet's dataOutputRefs.",
                            f"xml:{site.text or local_name}", f"xml:{owner_ref}",
                        ))
            for site_name in (
                "dataOutputRefs", "optionalOutputRefs",
                "whileExecutingOutputRefs",
            ):
                for site, target in targets(output_set, site_name):
                    if target not in output_elements:
                        findings.append(_finding(
                            "xml_io_set_reference_owner_mismatch",
                            "error",
                            f"{site_name} must target a DataOutput in the same ioSpecification.",
                            f"xml:{site.text or site_name}", f"xml:{owner_ref}",
                        ))
            for site, target in targets(output_set, "inputSetRefs"):
                if target not in input_set_elements:
                    findings.append(_finding(
                        "xml_io_set_reference_owner_mismatch",
                        "error",
                        "inputSetRefs must target an InputSet in the same ioSpecification.",
                        f"xml:{site.text or 'inputSetRefs'}", f"xml:{owner_ref}",
                    ))
                else:
                    output_to_input.add((output_set, target))

        for item in data_inputs:
            if item not in covered_inputs:
                findings.append(_finding(
                    "xml_io_data_input_not_in_input_set",
                    "error",
                    "Every DataInput must be referenced by dataInputRefs in at least one sibling InputSet.",
                    f"xml:{item.attrib.get('id', 'dataInput')}", f"xml:{owner_ref}",
                ))
        for item in data_outputs:
            if item not in covered_outputs:
                findings.append(_finding(
                    "xml_io_data_output_not_in_output_set",
                    "error",
                    "Every DataOutput must be referenced by dataOutputRefs in at least one sibling OutputSet.",
                    f"xml:{item.attrib.get('id', 'dataOutput')}", f"xml:{owner_ref}",
                ))
        for input_set, output_set in sorted(
            input_to_output,
            key=lambda pair: (
                pair[0].attrib.get("id", ""), pair[1].attrib.get("id", ""),
            ),
        ):
            if (output_set, input_set) not in output_to_input:
                findings.append(_finding(
                    "xml_io_set_cross_reference_not_reciprocal",
                    "error",
                    "InputSet.outputSetRefs requires reciprocal OutputSet.inputSetRefs.",
                    f"xml:{input_set.attrib.get('id', 'inputSet')}",
                    f"xml:{output_set.attrib.get('id', 'outputSet')}",
                ))
        for output_set, input_set in sorted(
            output_to_input,
            key=lambda pair: (
                pair[0].attrib.get("id", ""), pair[1].attrib.get("id", ""),
            ),
        ):
            if (input_set, output_set) not in input_to_output:
                findings.append(_finding(
                    "xml_io_set_cross_reference_not_reciprocal",
                    "error",
                    "OutputSet.inputSetRefs requires reciprocal InputSet.outputSetRefs.",
                    f"xml:{output_set.attrib.get('id', 'outputSet')}",
                    f"xml:{input_set.attrib.get('id', 'inputSet')}",
                ))

    def expanded_qname_identity(
        element: ElementTree.Element,
        value: str | None,
    ) -> tuple[str, str] | None:
        if not value:
            return None
        if ":" in value:
            prefix, local_name = value.split(":", 1)
            namespace = namespace_by_element.get(
                element, namespace_by_prefix,
            ).get(prefix)
            return (namespace or "", local_name)
        # The shared reference contract treats an unprefixed local declaration
        # ID as a targetNamespace QName even when the default XML namespace is
        # BPMN's model namespace.
        target = elements_by_id.get(value)
        if target is not None and _local_name(target.tag) == "itemDefinition":
            return (target_namespace, value)
        namespace = namespace_by_element.get(
            element, namespace_by_prefix,
        ).get("", "")
        return (namespace, value)

    def item_subject_identity(
        element: ElementTree.Element | None,
    ) -> tuple[str, str] | None:
        seen = set()
        while element is not None and id(element) not in seen:
            seen.add(id(element))
            raw = element.attrib.get("itemSubjectRef")
            if raw:
                return expanded_qname_identity(element, raw)
            backing_attribute = {
                "dataObjectReference": "dataObjectRef",
                "dataStoreReference": "dataStoreRef",
            }.get(_local_name(element.tag))
            if not backing_attribute:
                return None
            backing_id = resolved_document_qname_reference(
                element, element.attrib.get(backing_attribute),
            )
            element = elements_by_id.get(backing_id or "")
        return None

    local_item_definitions = {
        (target_namespace, element.attrib["id"]): element
        for element in elements
        if element.tag == _tag(BPMN_MODEL_NS, "itemDefinition")
        and element.attrib.get("id")
    }
    for io_item in (
        element for element in elements
        if element.tag in {
            _tag(BPMN_MODEL_NS, "dataInput"),
            _tag(BPMN_MODEL_NS, "dataOutput"),
        }
    ):
        item_definition = local_item_definitions.get(
            item_subject_identity(io_item)
        )
        if item_definition is None:
            continue
        io_collection = _xsd_boolean(io_item.attrib.get("isCollection"))
        definition_collection = _xsd_boolean(
            item_definition.attrib.get("isCollection")
        )
        # Both XSD attributes default to false.
        io_collection = False if io_collection is None else io_collection
        definition_collection = (
            False if definition_collection is None else definition_collection
        )
        if io_collection != definition_collection:
            findings.append(_finding(
                "xml_activity_io_item_definition_collection_mismatch",
                "error",
                "DataInput/DataOutput isCollection must match its referenced ItemDefinition.",
                f"xml:{io_item.attrib.get('id', _local_name(io_item.tag))}",
                f"xml:{item_definition.attrib.get('id', 'itemDefinition')}",
            ))

    for flow_name in ("dataInputAssociation", "dataOutputAssociation"):
        for flow in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, flow_name)):
            if flow.attrib.get("id"):
                flow_ids.add(flow.attrib["id"])
            activity = parent_by_element.get(flow)
            if (
                activity is not None
                and semantic_rule_applies_to_xml_child(
                    direct_io_rule,
                    owner_element_qname=activity.tag,
                    child_element_qname=flow.tag,
                    owner_effective_type_qname=effective_type_qname(activity),
                )
            ):
                findings.append(_finding(
                    "xml_embedded_subprocess_direct_io_forbidden",
                    "error",
                    "An embedded SubProcess must not define direct DataInputAssociation or DataOutputAssociation children.",
                    f"xml:{flow.attrib.get('id', flow_name)}",
                    f"xml:{activity.attrib.get('id', _local_name(activity.tag))}",
                    data={"normative_rule_id": direct_io_rule.rule_id},
                ))
                continue
            for reference in (child for child in flow if _local_name(child.tag) in {"sourceRef", "targetRef"}):
                value = resolved_document_qname_reference(
                    reference, (reference.text or "").strip(),
                ) or ""
                if not value or (":" not in value and value not in known_ids):
                    findings.append(_finding(
                        "xml_data_association_endpoint_missing", "error",
                        f"{flow_name} contains an unresolved {_local_name(reference.tag)}.",
                        f"xml:{flow.attrib.get('id', flow_name)}",
                    ))
            source_sites = [
                child for child in flow
                if child.tag == _tag(BPMN_MODEL_NS, "sourceRef")
            ]
            target_sites = [
                child for child in flow
                if child.tag == _tag(BPMN_MODEL_NS, "targetRef")
            ]
            if (
                len(source_sites) > 1
                and flow.find(_tag(BPMN_MODEL_NS, "transformation")) is None
            ):
                findings.append(_finding(
                    "xml_data_association_multiple_sources_require_transformation",
                    "error",
                    "A DataAssociation with more than one sourceRef requires a transformation.",
                    f"xml:{flow.attrib.get('id', flow_name)}",
                ))
            source_values = [
                resolved_document_qname_reference(
                    site, (site.text or "").strip(),
                ) or ""
                for site in source_sites
            ]
            target_values = [
                resolved_document_qname_reference(
                    site, (site.text or "").strip(),
                ) or ""
                for site in target_sites
            ]
            if any(
                ":" in value
                for value in (*source_values, *target_values)
                if value
            ):
                continue
            source_elements = [
                elements_by_id.get(reference) for reference in source_values
            ]
            target_element = (
                elements_by_id.get(target_values[0])
                if len(target_values) == 1
                else None
            )
            transformation = flow.find(
                _tag(BPMN_MODEL_NS, "transformation")
            )
            if (
                transformation is None
                and target_element is not None
                and any(
                    source is not None
                    and item_subject_identity(source)
                    != item_subject_identity(target_element)
                    for source in source_elements
                )
            ):
                findings.append(_finding(
                    "xml_data_association_item_definition_mismatch",
                    "error",
                    "DataAssociation source and target ItemDefinitions must match unless a transformation is defined.",
                    f"xml:{flow.attrib.get('id', flow_name)}",
                ))
            item_aware_names = {
                "dataObject", "dataObjectReference", "dataStore", "dataStoreReference",
                "dataInput", "dataOutput", "property",
            }

            def io_owner(element: ElementTree.Element | None) -> ElementTree.Element | None:
                io = parent_by_element.get(element) if element is not None else None
                if io is None:
                    return None
                if _local_name(io.tag) == "ioSpecification":
                    return parent_by_element.get(io)
                if _local_name(io.tag) in {
                    "startEvent", "intermediateCatchEvent", "boundaryEvent",
                    "intermediateThrowEvent", "implicitThrowEvent", "endEvent",
                }:
                    return io
                return None

            def activity_io_owner(
                element: ElementTree.Element | None,
            ) -> ElementTree.Element | None:
                """Return only a structurally owning tActivity projection.

                Standard BPMN has no Costruct ``visual=false`` marker.  An
                Activity-owned DataInput/DataOutput may therefore be omitted
                from DI while its association is rendered against the owning
                Activity.  Event-owned IO deliberately remains outside this
                projection batch.
                """

                io = parent_by_element.get(element) if element is not None else None
                if io is None or _local_name(io.tag) != "ioSpecification":
                    return None
                owner = parent_by_element.get(io)
                if owner is None or _local_name(owner.tag) not in {
                    "task", "userTask", "serviceTask", "manualTask",
                    "scriptTask", "businessRuleTask", "sendTask",
                    "receiveTask", "subProcess", "adHocSubProcess",
                    "transaction", "callActivity",
                }:
                    return None
                return owner

            endpoint_valid = bool(
                activity is not None
                and source_elements
                and all(source is not None for source in source_elements)
                and target_element is not None
                and all(
                    _local_name(source.tag) in item_aware_names
                    for source in source_elements
                    if source is not None
                )
                and _local_name(target_element.tag) in item_aware_names
            )
            if endpoint_valid and flow_name == "dataInputAssociation":
                endpoint_valid = (
                    _local_name(target_element.tag) == "dataInput"
                    and io_owner(target_element) is activity
                )
            elif endpoint_valid:
                endpoint_valid = (
                    all(
                        source is not None
                        and _local_name(source.tag) == "dataOutput"
                        and io_owner(source) is activity
                        for source in source_elements
                    )
                )
            if not endpoint_valid:
                findings.append(_finding(
                    "xml_data_association_itemaware_invalid", "error",
                    f"{flow_name} must connect through an owner-scoped ItemAwareElement.",
                    f"xml:{flow.attrib.get('id', flow_name)}",
                ))
            elif flow.attrib.get("id"):
                # A transformed multi-source association is semantically
                # valid, but its one canvas endpoint must come from explicit
                # DI rather than an arbitrary first source.
                visual_source = (
                    source_elements[0] if len(source_elements) == 1 else None
                )
                visual_target = target_element
                source_owner = (
                    io_owner(visual_source)
                    if visual_source is not None
                    and visual_source.attrib.get(_tag(COSTRUCT_NS, "visual")) == "false"
                    else None
                )
                target_owner = (
                    io_owner(target_element)
                    if target_element.attrib.get(_tag(COSTRUCT_NS, "visual")) == "false"
                    else None
                )
                if source_owner is not None:
                    visual_source = source_owner
                if target_owner is not None:
                    visual_target = target_owner
                if visual_source is not None and visual_target is not None:
                    flow_endpoints[flow.attrib["id"]] = (
                        visual_source.attrib.get("id", ""),
                        visual_target.attrib.get("id", ""),
                    )
                    source_activity = activity_io_owner(visual_source)
                    target_activity = activity_io_owner(target_element)
                    data_association_io_owner_fallbacks[flow.attrib["id"]] = (
                        source_activity.attrib.get("id")
                        if source_activity is not None else None,
                        target_activity.attrib.get("id")
                        if target_activity is not None else None,
                    )
    for reference in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, "flowNodeRef")):
        value = resolved_document_qname_reference(
            reference, (reference.text or "").strip(),
        ) or ""
        if not value or (":" not in value and value not in known_ids):
            findings.append(_finding("lane_flow_node_ref_missing", "error", "A lane contains an unresolved flowNodeRef.", f"xml:{value or 'empty'}"))

    def root_lane_set(lane: ElementTree.Element) -> ElementTree.Element | None:
        lane_set = parent_by_element.get(lane)
        seen: set[ElementTree.Element] = set()
        while (
            lane_set is not None
            and lane_set not in seen
            and _local_name(lane_set.tag) == "childLaneSet"
        ):
            seen.add(lane_set)
            owner_lane = parent_by_element.get(lane_set)
            lane_set = parent_by_element.get(owner_lane) if owner_lane is not None else None
        if lane_set is not None and _local_name(lane_set.tag) == "laneSet":
            return lane_set
        return None

    flow_node_lane_memberships: dict[ElementTree.Element, dict[str, set[str]]] = {}
    for lane in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, "lane")):
        lane_id = lane.attrib.get("id", "lane")
        hierarchy = root_lane_set(lane)
        if hierarchy is None:
            continue
        memberships = flow_node_lane_memberships.setdefault(hierarchy, {})
        for reference in lane.findall(_tag(BPMN_MODEL_NS, "flowNodeRef")):
            value = resolved_document_qname_reference(
                reference, (reference.text or "").strip(),
            ) or ""
            if value and ":" not in value:
                memberships.setdefault(value, set()).add(lane_id)
    for lane_set, memberships in flow_node_lane_memberships.items():
        for flow_node_id, lane_ids in sorted(memberships.items()):
            if len(lane_ids) > 1:
                findings.append(_finding(
                    "lane_flow_node_multiple_partition_membership", "error",
                    "A FlowNode must not be listed in more than one Lane partition within the same LaneSet hierarchy.",
                    f"xml:{flow_node_id}",
                    *(f"xml:{lane_id}" for lane_id in sorted(lane_ids)),
                    f"xml:{lane_set.attrib.get('id', 'laneSet')}",
                ))

    def qname_parts(value: str) -> tuple[str | None, str]:
        if ":" not in value:
            return None, value
        prefix, local_name = value.split(":", 1)
        return namespace_by_prefix.get(prefix), local_name

    xsd_registry = normative_xsd_registry()
    base_element_type = clark(BPMN_MODEL_NS, "tBaseElement")

    def normalized_partition_type(element: ElementTree.Element) -> str | None:
        if _namespace(element.tag) != BPMN_MODEL_NS:
            return None
        local_name = _local_name(element.tag)
        type_qname: str | None
        if local_name == "partitionElement":
            raw_type = element.attrib.get(_tag(XML_SCHEMA_INSTANCE_NS, "type"), "").strip()
            if not raw_type:
                return None
            namespace, type_name = qname_parts(raw_type)
            if namespace != BPMN_MODEL_NS:
                return None
            type_qname = clark(namespace, type_name)
        else:
            type_qname = xsd_registry.element_type(clark(BPMN_MODEL_NS, local_name))
        if type_qname is None or type_qname not in xsd_registry.types:
            return None
        lineage: set[str] = set()
        cursor: str | None = type_qname
        while cursor and cursor in xsd_registry.types and cursor not in lineage:
            lineage.add(cursor)
            cursor = xsd_registry.types[cursor].base_type_qname
        if base_element_type not in lineage:
            return None
        type_name = type_qname.rsplit("}", 1)[-1]
        if len(type_name) > 1 and type_name.startswith("t") and type_name[1].isupper():
            type_name = type_name[1:]
        return type_name[:1].lower() + type_name[1:] if type_name else None

    target_namespace = root.attrib.get("targetNamespace", "")
    for lane_set in (
        element for element in elements
        if element.tag in {
            _tag(BPMN_MODEL_NS, "laneSet"),
            _tag(BPMN_MODEL_NS, "childLaneSet"),
        }
    ):
        partition_rows: list[tuple[str, str, str]] = []
        for lane in lane_set.findall(_tag(BPMN_MODEL_NS, "lane")):
            lane_id = lane.attrib.get("id", "lane")
            inline = lane.find(_tag(BPMN_MODEL_NS, "partitionElement"))
            raw_reference = lane.attrib.get("partitionElementRef", "").strip()
            if inline is not None and raw_reference:
                findings.append(_finding(
                    "lane_partition_element_ambiguous", "error",
                    "A Lane must not declare both partitionElement and partitionElementRef.",
                    f"xml:{lane_id}",
                ))
                continue
            target: ElementTree.Element | None = inline
            identity: str | None = None
            if inline is not None:
                identity = inline.attrib.get("id") or f"inline:{lane_id}"
            elif raw_reference:
                local_reference = resolved_document_qname_reference(
                    lane, raw_reference,
                ) or ""
                # Imported QNames are validated by the normative reference
                # integrity pass.  Lane partition homogeneity additionally
                # fails closed because this local document has no imported
                # metamodel instance whose type can be compared.
                if ":" in local_reference:
                    findings.append(_finding(
                        "lane_partition_element_target_unverifiable", "error",
                        "An imported partitionElementRef cannot be verified against the local LaneSet metamodel partition.",
                        f"xml:{lane_id}", f"xml:{raw_reference}",
                    ))
                    continue
                target = elements_by_id.get(local_reference)
                identity = local_reference
                if target is None:
                    findings.append(_finding(
                        "lane_partition_element_target_unverifiable", "error",
                        "A partitionElementRef must resolve to a locally declared BPMN metamodel instance.",
                        f"xml:{lane_id}", f"xml:{raw_reference}",
                    ))
                    continue
            else:
                continue
            target_type = normalized_partition_type(target)
            if target_type is None or identity is None:
                findings.append(_finding(
                    "lane_partition_element_target_unverifiable", "error",
                    "A Lane partition element must expose a verifiable BPMN metamodel target type.",
                    f"xml:{lane_id}",
                ))
                continue
            partition_rows.append((lane_id, identity, target_type))
        identities: dict[str, list[str]] = {}
        for lane_id, identity, _target_type in partition_rows:
            identities.setdefault(identity, []).append(lane_id)
        for identity, lane_ids in sorted(identities.items()):
            if len(lane_ids) > 1:
                findings.append(_finding(
                    "lane_partition_element_duplicate", "error",
                    "Every Lane in one LaneSet must reference a distinct partition element instance.",
                    f"xml:{identity}", *(f"xml:{lane_id}" for lane_id in sorted(lane_ids)),
                ))
        target_types = {target_type for _, _, target_type in partition_rows}
        if len(target_types) > 1:
            findings.append(_finding(
                "lane_partition_element_type_mismatch", "error",
                "All partition elements used by one LaneSet must have the same BPMN metamodel target type.",
                f"xml:{lane_set.attrib.get('id', 'laneSet')}",
                *(f"bpmn-type:{target_type}" for target_type in sorted(target_types)),
            ))
    for boundary in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, "boundaryEvent")):
        attached = resolved_document_qname_reference(
            boundary, boundary.attrib.get("attachedToRef"),
        )
        if not attached or (":" not in attached and attached not in known_ids):
            findings.append(_finding(
                "boundary_attachment_ref_missing", "error",
                "A boundaryEvent references a missing attached activity.",
                f"xml:{boundary.attrib.get('id', 'boundaryEvent')}",
            ))
    for performer_name in ("performer", "humanPerformer", "potentialOwner"):
        for performer in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, performer_name)):
            for reference in (child for child in performer if child.tag == _tag(BPMN_MODEL_NS, "resourceRef")):
                value = resolved_document_qname_reference(
                    reference, (reference.text or "").strip(),
                ) or ""
                if not value or (":" not in value and value not in known_ids):
                    findings.append(_finding(
                        "performer_resource_ref_missing", "error",
                        f"{performer_name} references a missing resource.",
                        f"xml:{performer.attrib.get('id', performer_name)}",
                    ))
    for conversation_name in ("conversation", "subConversation", "callConversation"):
        for conversation in (element for element in elements if element.tag == _tag(BPMN_MODEL_NS, conversation_name)):
            participant_refs = [
                resolved_document_qname_reference(
                    child, (child.text or "").strip(),
                ) or ""
                for child in conversation
                if child.tag == _tag(BPMN_MODEL_NS, "participantRef")
            ]
            if len(participant_refs) < 2 or any(
                not reference or (":" not in reference and reference not in known_ids)
                for reference in participant_refs
            ):
                findings.append(_finding(
                    "conversation_participant_refs_invalid", "error",
                    f"{conversation_name} must reference at least two declared participants.",
                    f"xml:{conversation.attrib.get('id', conversation_name)}",
                ))

    shape_by_di_id: dict[str, ElementTree.Element] = {}
    shape_refs_by_plane: dict[ElementTree.Element, dict[str, str]] = {}
    shape_ref_occurrences_by_plane: dict[ElementTree.Element, list[str]] = {}
    shape_bounds_by_plane: dict[
        ElementTree.Element,
        dict[str, tuple[float, float, float, float]],
    ] = {}
    label_bounds_by_plane: dict[
        ElementTree.Element,
        list[tuple[str, str, tuple[float, float, float, float]]],
    ] = {}
    semantic_by_id = {
        element.attrib["id"]: element
        for element in elements
        if _namespace(element.tag) == BPMN_MODEL_NS and element.attrib.get("id")
    }
    visible_shape_tags = {
        "participant", "lane",
        "startEvent", "endEvent", "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent",
        "task", "userTask", "serviceTask", "manualTask", "scriptTask", "businessRuleTask", "sendTask", "receiveTask",
        "subProcess", "adHocSubProcess", "transaction", "callActivity",
        "exclusiveGateway", "parallelGateway", "inclusiveGateway", "eventBasedGateway", "complexGateway",
        "dataObjectReference", "dataStoreReference", "dataInput", "dataOutput", "textAnnotation", "group",
        "conversation", "subConversation", "callConversation",
    }
    plane_scope_ids: dict[ElementTree.Element, frozenset[str]] = {}
    plane_semantic_target_by_plane: dict[
        ElementTree.Element, ElementTree.Element,
    ] = {}
    processes_by_id = {
        element.attrib["id"]: element
        for element in elements
        if element.tag == _tag(BPMN_MODEL_NS, "process") and element.attrib.get("id")
    }

    semantic_descendant_ids_by_target: dict[
        ElementTree.Element, frozenset[str],
    ] = {}

    def semantic_descendant_ids(element: ElementTree.Element) -> frozenset[str]:
        cached = semantic_descendant_ids_by_target.get(element)
        if cached is not None:
            return cached
        result = frozenset({
            child.attrib["id"]
            for child in element.iter()
            if _namespace(child.tag) == BPMN_MODEL_NS and child.attrib.get("id")
        })
        semantic_descendant_ids_by_target[element] = result
        return result

    permitted_plane_scope_ids_by_target: dict[
        ElementTree.Element, frozenset[str],
    ] = {}

    def permitted_plane_scope_ids(
        target: ElementTree.Element,
    ) -> frozenset[str]:
        cached = permitted_plane_scope_ids_by_target.get(target)
        if cached is not None:
            return cached
        scope_ids = set(semantic_descendant_ids(target))
        if _local_name(target.tag) == "collaboration":
            for participant in target.findall(_tag(BPMN_MODEL_NS, "participant")):
                process_ref = resolved_document_qname_reference(
                    participant, participant.attrib.get("processRef"),
                )
                process = processes_by_id.get(process_ref or "")
                if process is not None:
                    scope_ids.update(semantic_descendant_ids(process))
        result = frozenset(scope_ids)
        permitted_plane_scope_ids_by_target[target] = result
        return result

    for plane in (element for element in elements if element.tag == _tag(BPMN_DI_NS, "BPMNPlane")):
        reference = resolved_document_qname_reference(
            plane, plane.attrib.get("bpmnElement"),
        )
        target = semantic_by_id.get(reference or "")
        if target is None or _local_name(target.tag) not in {"process", "collaboration"}:
            findings.append(_finding(
                "di_plane_semantic_kind_invalid", "error",
                "A BPMNPlane must reference a Process or Collaboration semantic scope.",
                f"xml:{plane.attrib.get('id', 'plane')}", f"xml:{reference or 'missing'}",
            ))
            continue
        # Completeness is based on the Plane's directly referenced semantic
        # scope.  A Collaboration Plane must cover its Participants,
        # MessageFlows, and ConversationNodes, but is allowed to render a
        # participant as a black box; participant Process bodies remain valid
        # optional content in that Plane and are covered document-wide below.
        plane_semantic_target_by_plane[plane] = target
        plane_scope_ids[plane] = permitted_plane_scope_ids(target)
    for shape in (element for element in elements if element.tag == _tag(BPMN_DI_NS, "BPMNShape")):
        reference = resolved_document_qname_reference(
            shape, shape.attrib.get("bpmnElement"),
        )
        plane = parent_by_element.get(shape)
        valid_plane = plane is not None and plane.tag == _tag(BPMN_DI_NS, "BPMNPlane")
        shape_id = shape.attrib.get("id")
        if shape_id:
            shape_by_di_id[shape_id] = shape
        if not reference or reference not in known_ids:
            findings.append(_finding("di_shape_reference_missing", "error", "A BPMNShape references a missing semantic element.", f"xml:{shape.attrib.get('id', 'shape')}"))
        elif reference:
            if valid_plane:
                assert plane is not None
                shape_ref_occurrences_by_plane.setdefault(plane, []).append(reference)
                shape_refs_by_plane.setdefault(plane, {})[reference] = shape_id or ""
                if reference not in plane_scope_ids.get(plane, set()):
                    findings.append(_finding(
                        "di_shape_outside_plane_scope", "error",
                        "A BPMNShape must reference an element owned by its BPMNPlane Process or Collaboration scope.",
                        f"xml:{shape_id or 'shape'}", f"xml:{reference}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
            else:
                findings.append(_finding(
                    "di_shape_plane_missing", "error",
                    "A BPMNShape must be a direct child of a BPMNPlane.",
                    f"xml:{shape_id or 'shape'}",
                ))
            semantic_target = semantic_by_id.get(reference)
            if semantic_target is None or _local_name(semantic_target.tag) not in visible_shape_tags:
                findings.append(_finding(
                    "di_shape_semantic_kind_invalid", "error",
                    "A BPMNShape must reference a renderable Process Modeling element.",
                    f"xml:{shape.attrib.get('id', 'shape')}", f"xml:{reference}",
                ))
        bounds = next((child for child in shape if child.tag == _tag(OMG_DC_NS, "Bounds")), None)
        try:
            values = [float(bounds.attrib[name]) for name in ("x", "y", "width", "height")] if bounds is not None else []
        except (KeyError, TypeError, ValueError):
            values = []
        if len(values) != 4 or not all(isfinite(value) for value in values) or values[2] <= 0 or values[3] <= 0:
            findings.append(_finding("di_bounds_invalid", "error", "A BPMNShape must contain finite positive Bounds.", f"xml:{shape.attrib.get('id', 'shape')}"))
        elif reference and valid_plane:
            assert plane is not None
            shape_bounds_by_plane.setdefault(plane, {})[reference] = (
                values[0], values[1], values[2], values[3],
            )
        semantic = semantic_by_id.get(reference or "")
        if semantic is not None and _local_name(semantic.tag) in {"subProcess", "adHocSubProcess", "transaction"}:
            if _xsd_boolean(shape.attrib.get("isExpanded")) is not True:
                findings.append(_finding(
                    "di_subprocess_not_expanded", "error",
                    "A SubProcess with canonical child DI must declare BPMNShape isExpanded=true.",
                    f"xml:{reference}",
                ))

    for label in (element for element in elements if element.tag == _tag(BPMN_DI_NS, "BPMNLabel")):
        owner = parent_by_element.get(label)
        plane = parent_by_element.get(owner) if owner is not None else None
        owner_reference = (
            resolved_document_qname_reference(owner, owner.attrib.get("bpmnElement")) or ""
            if owner is not None
            else ""
        )
        label_reference = label.attrib.get("id") or (
            f"{owner.attrib.get('id', owner_reference or 'diagram-element')}:label"
            if owner is not None
            else "label"
        )
        bounds = next((child for child in label if child.tag == _tag(OMG_DC_NS, "Bounds")), None)
        if bounds is None:
            continue
        try:
            values = [float(bounds.attrib[name]) for name in ("x", "y", "width", "height")]
        except (KeyError, TypeError, ValueError):
            values = []
        if len(values) != 4 or not all(isfinite(value) for value in values) or values[2] <= 0 or values[3] <= 0:
            findings.append(_finding(
                "di_label_bounds_invalid", "error",
                "A BPMNLabel Bounds record must contain finite positive geometry.",
                f"xml:{label_reference}",
            ))
            continue
        if plane is not None and plane.tag == _tag(BPMN_DI_NS, "BPMNPlane"):
            label_bounds_by_plane.setdefault(plane, []).append((
                label_reference,
                owner_reference,
                (values[0], values[1], values[2], values[3]),
            ))

    for plane, references in shape_ref_occurrences_by_plane.items():
        for reference, count in Counter(references).items():
            if count > 1:
                findings.append(_finding(
                    "di_shape_duplicate", "error",
                    f"Semantic element {reference!r} has more than one BPMNShape in one BPMNPlane.",
                    f"xml:{reference}", f"xml:{plane.attrib.get('id', 'plane')}",
                ))
    expected_shape_refs = {
        element.attrib["id"]
        for element in elements
        if _namespace(element.tag) == BPMN_MODEL_NS
        and _local_name(element.tag) in visible_shape_tags
        # Standard CallableElement/Activity ioSpecification DataInput and
        # DataOutput occurrences are semantic ItemAwareElements, not
        # inherently canvas nodes.  Costruct-authored visual IO nodes carry a
        # governed semantic key and continue to require DI.
        and (
            _local_name(element.tag) not in {"dataInput", "dataOutput"}
            or element.attrib.get(_tag(COSTRUCT_NS, "key")) is not None
        )
        and element.attrib.get(_tag(COSTRUCT_NS, "visual")) != "false"
        and element.attrib.get("id")
    }
    # DI completeness is scoped to semantic roots actually governed by a
    # BPMNPlane.  An extension-free Definitions document may retain other
    # Process/GlobalConversation roots without depicting them in the selected
    # diagram; those graph-authoritative roots must not inherit a document-wide
    # shape obligation from an unrelated Process plane.
    diagram_scope_ids = {
        reference
        for references in plane_scope_ids.values()
        for reference in references
    }
    if plane_semantic_target_by_plane:
        expected_shape_refs.intersection_update(diagram_scope_ids)
    covered_shape_refs = {
        reference
        for references in shape_ref_occurrences_by_plane.values()
        for reference in references
    }
    completeness_finding_counts: Counter[str] = Counter()
    completeness_finding_keys: set[tuple[str, tuple[str, ...]]] = set()
    completeness_truncated_codes: set[str] = set()
    completeness_expected_refs_by_target: dict[
        tuple[str, ElementTree.Element], frozenset[str],
    ] = {}
    completeness_ordered_refs_by_target: dict[
        tuple[str, ElementTree.Element], tuple[str, ...],
    ] = {}
    completeness_candidate_work = 0
    completeness_candidate_work_exhausted = False

    def append_completeness_finding(
        code: str,
        message: str,
        *refs: str,
    ) -> bool:
        key = (code, refs)
        if key in completeness_finding_keys:
            return True
        if completeness_finding_counts[code] >= MAX_DI_COMPLETENESS_FINDINGS_PER_CODE:
            completeness_truncated_codes.add(code)
            return False
        completeness_finding_keys.add(key)
        completeness_finding_counts[code] += 1
        findings.append(_finding(code, "error", message, *refs))
        return True

    def validate_plane_completeness(
        *,
        code: str,
        expected_refs: set[str],
        covered_refs_by_plane: Mapping[ElementTree.Element, Iterable[str]],
        plane_message: str,
    ) -> set[str]:
        """Sample missing Plane refs without doing Plane x semantic work.

        Direct semantic scopes are cached per target.  Complete Planes are
        recognized by one linear scan of their actual DI refs; only a Plane
        already known to be incomplete consumes candidate-sampling work.
        """

        nonlocal completeness_candidate_work
        nonlocal completeness_candidate_work_exhausted

        plane_scoped_refs: set[str] = set()
        accounted_targets: set[ElementTree.Element] = set()
        for plane, target in plane_semantic_target_by_plane.items():
            if completeness_candidate_work_exhausted:
                break
            cache_key = (code, target)
            plane_expected_refs = completeness_expected_refs_by_target.get(cache_key)
            if plane_expected_refs is None:
                plane_expected_refs = frozenset(
                    reference
                    for reference in semantic_descendant_ids(target)
                    if reference in expected_refs
                )
                completeness_expected_refs_by_target[cache_key] = plane_expected_refs
            if target not in accounted_targets:
                plane_scoped_refs.update(plane_expected_refs)
                accounted_targets.add(target)
            plane_covered_refs = covered_refs_by_plane.get(plane, ())
            covered_required_count = sum(
                reference in plane_expected_refs
                for reference in plane_covered_refs
            )
            missing_count = len(plane_expected_refs) - covered_required_count
            if missing_count <= 0:
                continue
            available_findings = (
                MAX_DI_COMPLETENESS_FINDINGS_PER_CODE
                - completeness_finding_counts[code]
            )
            if available_findings <= 0:
                completeness_truncated_codes.add(code)
                break
            sample_count = min(missing_count, available_findings)
            if missing_count > sample_count:
                completeness_truncated_codes.add(code)
            ordered_refs = completeness_ordered_refs_by_target.get(cache_key)
            if ordered_refs is None:
                ordered_refs = tuple(sorted(plane_expected_refs))
                completeness_ordered_refs_by_target[cache_key] = ordered_refs
            for candidate in ordered_refs:
                if completeness_candidate_work >= MAX_DI_COMPLETENESS_CANDIDATE_WORK:
                    completeness_candidate_work_exhausted = True
                    break
                completeness_candidate_work += 1
                if candidate in plane_covered_refs:
                    continue
                append_completeness_finding(
                    code, plane_message,
                    f"xml:{candidate}", f"xml:{plane.attrib.get('id', 'plane')}",
                )
                sample_count -= 1
                if sample_count <= 0:
                    break
        return plane_scoped_refs

    def append_document_completeness_findings(
        *,
        code: str,
        missing_refs: set[str],
        message: str,
    ) -> None:
        ordered_missing_refs = sorted(missing_refs)
        available_findings = (
            MAX_DI_COMPLETENESS_FINDINGS_PER_CODE
            - completeness_finding_counts[code]
        )
        if len(ordered_missing_refs) > available_findings:
            completeness_truncated_codes.add(code)
        for missing in ordered_missing_refs[:available_findings]:
            append_completeness_finding(code, message, f"xml:{missing}")

    plane_scoped_shape_refs = validate_plane_completeness(
        code="di_shape_missing",
        expected_refs=expected_shape_refs,
        covered_refs_by_plane=shape_refs_by_plane,
        plane_message="A visible BPMN semantic element has no BPMNShape in its BPMNPlane.",
    )
    if not completeness_candidate_work_exhausted:
        append_document_completeness_findings(
            code="di_shape_missing",
            missing_refs=(
                expected_shape_refs
                - covered_shape_refs
                - plane_scoped_shape_refs
            ),
            message="A visible BPMN semantic element has no BPMNShape diagram interchange record.",
        )
    participant_ids = {
        element.attrib["id"]
        for element in elements
        if element.tag == _tag(BPMN_MODEL_NS, "participant") and element.attrib.get("id")
    }
    def rectangles_overlap(
        first: tuple[float, float, float, float],
        second: tuple[float, float, float, float],
    ) -> bool:
        first_x, first_y, first_width, first_height = first
        second_x, second_y, second_width, second_height = second
        return not (
            first_x + first_width <= second_x
            or second_x + second_width <= first_x
            or first_y + first_height <= second_y
            or second_y + second_height <= first_y
        )

    collision_finding_counts: Counter[str] = Counter()
    collision_finding_keys: set[tuple[str, tuple[str, ...]]] = set()
    collision_truncated_codes: set[str] = set()

    def append_collision_finding(
        code: str,
        message: str,
        *refs: str,
    ) -> None:
        key = (code, refs)
        if key in collision_finding_keys:
            return
        if collision_finding_counts[code] >= MAX_DI_COLLISION_FINDINGS_PER_CODE:
            collision_truncated_codes.add(code)
            return
        collision_finding_keys.add(key)
        collision_finding_counts[code] += 1
        findings.append(_finding(code, "error", message, *refs))

    for plane, plane_bounds in shape_bounds_by_plane.items():
        participant_rectangles = {
            key: plane_bounds[key] for key in participant_ids if key in plane_bounds
        }
        ordered_participants = sorted(participant_rectangles)
        participant_spatial_index = _StaticSpatialIndex(
            (_rectangle_spatial_bounds(bounds), (participant_id, bounds))
            for participant_id, bounds in participant_rectangles.items()
        )
        plane_ref = f"xml:{plane.attrib.get('id', 'plane')}"
        for first_id in ordered_participants:
            first = participant_rectangles[first_id]
            if first[2] < 120 or first[3] < 60:
                findings.append(_finding(
                    "di_participant_label_space_invalid", "error",
                    "A participant shape is too small to preserve its pool label band.",
                    f"xml:{first_id}", plane_ref,
                ))
        for first_id in ordered_participants:
            if "di_participant_overlap" in collision_truncated_codes:
                break
            first = participant_rectangles[first_id]
            candidates = sorted(
                participant_spatial_index.query(_rectangle_spatial_bounds(first)),
                key=lambda item: item[0],
            )
            for second_id, second in candidates:
                if second_id <= first_id or not rectangles_overlap(first, second):
                    continue
                append_collision_finding(
                    "di_participant_overlap",
                    "Participant/pool BPMNShape bounds overlap or contain another participant.",
                    f"xml:{first_id}", f"xml:{second_id}", plane_ref,
                )
                if "di_participant_overlap" in collision_truncated_codes:
                    break

    def rectangle_contains(
        parent: tuple[float, float, float, float],
        child: tuple[float, float, float, float],
        *,
        tolerance: float = 0.5,
    ) -> bool:
        parent_x, parent_y, parent_width, parent_height = parent
        child_x, child_y, child_width, child_height = child
        return (
            child_x >= parent_x - tolerance
            and child_y >= parent_y - tolerance
            and child_x + child_width <= parent_x + parent_width + tolerance
            and child_y + child_height <= parent_y + parent_height + tolerance
        )

    def boundary_attachment_geometry_valid(
        activity: tuple[float, float, float, float],
        boundary: tuple[float, float, float, float],
    ) -> tuple[bool, bool, float]:
        """Return perimeter contact, meaningful overlap, and overlap ratio.

        BPMN boundary events are centered on an Activity perimeter.  Merely
        intersecting the Activity is insufficient: a wholly-contained event or
        an almost-detached event would otherwise pass the DI check.
        """

        activity_x, activity_y, activity_width, activity_height = activity
        boundary_x, boundary_y, boundary_width, boundary_height = boundary
        activity_right = activity_x + activity_width
        activity_bottom = activity_y + activity_height
        boundary_right = boundary_x + boundary_width
        boundary_bottom = boundary_y + boundary_height
        overlap_width = max(0.0, min(activity_right, boundary_right) - max(activity_x, boundary_x))
        overlap_height = max(0.0, min(activity_bottom, boundary_bottom) - max(activity_y, boundary_y))
        overlap_ratio = (overlap_width * overlap_height) / (boundary_width * boundary_height)
        centre_x = boundary_x + boundary_width / 2.0
        centre_y = boundary_y + boundary_height / 2.0
        centre_in_span = (
            activity_x - DI_GEOMETRY_TOLERANCE <= centre_x <= activity_right + DI_GEOMETRY_TOLERANCE
            and activity_y - DI_GEOMETRY_TOLERANCE <= centre_y <= activity_bottom + DI_GEOMETRY_TOLERANCE
        )
        centre_on_perimeter = centre_in_span and min(
            abs(centre_x - activity_x),
            abs(centre_x - activity_right),
            abs(centre_y - activity_y),
            abs(centre_y - activity_bottom),
        ) <= DI_GEOMETRY_TOLERANCE
        overlap_valid = (
            BOUNDARY_EVENT_MIN_OVERLAP_RATIO - 1e-9
            <= overlap_ratio
            <= BOUNDARY_EVENT_MAX_OVERLAP_RATIO + 1e-9
        )
        return centre_on_perimeter, overlap_valid, overlap_ratio

    participant_ids_by_process: dict[str, list[str]] = {}
    for item in elements:
        if item.tag != _tag(BPMN_MODEL_NS, "participant"):
            continue
        process_ref = resolved_document_qname_reference(
            item, item.attrib.get("processRef"),
        )
        participant_id = item.attrib.get("id")
        if process_ref and ":" not in process_ref and participant_id:
            participant_ids_by_process.setdefault(process_ref, []).append(participant_id)
    semantic_lanes_by_id = {
        item.attrib["id"]: item
        for item in elements
        if item.tag == _tag(BPMN_MODEL_NS, "lane") and item.attrib.get("id")
    }
    lanes_by_plane_lane_set: dict[
        tuple[ElementTree.Element, ElementTree.Element],
        list[str],
    ] = {}
    for plane, plane_bounds in shape_bounds_by_plane.items():
        for lane_id in sorted(plane_bounds.keys() & semantic_lanes_by_id.keys()):
            lane = semantic_lanes_by_id[lane_id]
            lane_set = parent_by_element.get(lane)
            owner = parent_by_element.get(lane_set) if lane_set is not None else None
            if (
                lane_set is not None
                and _local_name(lane_set.tag) in {"laneSet", "childLaneSet"}
            ):
                lanes_by_plane_lane_set.setdefault((plane, lane_set), []).append(lane_id)
            container_id: str | None = None
            if lane_set is not None and _local_name(lane_set.tag) == "childLaneSet":
                if owner is not None and _local_name(owner.tag) == "lane":
                    container_id = owner.attrib.get("id")
            elif owner is not None and _local_name(owner.tag) in {
                "subProcess", "adHocSubProcess", "transaction",
            }:
                container_id = owner.attrib.get("id")
            elif owner is not None and _local_name(owner.tag) == "process":
                container_id = next(
                    (
                        participant_id
                        for participant_id in participant_ids_by_process.get(
                            owner.attrib.get("id", ""), [],
                        )
                        if participant_id in plane_bounds
                    ),
                    None,
                )
            if container_id and container_id in plane_bounds and not rectangle_contains(
                plane_bounds[container_id], plane_bounds[lane_id],
            ):
                findings.append(_finding(
                    "di_lane_outside_container", "error",
                    "A Lane BPMNShape must be contained by its parent Lane, SubProcess, or Participant shape.",
                    f"xml:{lane_id}", f"xml:{container_id}",
                    f"xml:{plane.attrib.get('id', 'plane')}",
                ))
                continue
            if not container_id or container_id not in plane_bounds:
                continue
            lane_bounds = plane_bounds[lane_id]
            container_bounds = plane_bounds[container_id]
            owner_name = _local_name(owner.tag) if owner is not None else ""
            if owner_name == "process":
                minimum_y = container_bounds[1] + CANONICAL_PARTICIPANT_HEADER_HEIGHT
                if lane_bounds[1] < minimum_y - DI_GEOMETRY_TOLERANCE:
                    findings.append(_finding(
                        "di_lane_header_clearance_invalid", "error",
                        "A top-level Lane BPMNShape must begin below its Participant label/header band.",
                        f"xml:{lane_id}", f"xml:{container_id}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
            elif owner_name in {"subProcess", "adHocSubProcess", "transaction"}:
                minimum_y = container_bounds[1] + CANONICAL_SUBPROCESS_LANE_HEADER_HEIGHT
                side_inset_valid = (
                    lane_bounds[0] >= container_bounds[0] + CANONICAL_LANE_CONTAINER_INSET - DI_GEOMETRY_TOLERANCE
                    and lane_bounds[0] + lane_bounds[2]
                    <= container_bounds[0] + container_bounds[2] - CANONICAL_LANE_CONTAINER_INSET + DI_GEOMETRY_TOLERANCE
                )
                if lane_bounds[1] < minimum_y - DI_GEOMETRY_TOLERANCE or not side_inset_valid:
                    findings.append(_finding(
                        "di_subprocess_lane_clearance_invalid", "error",
                        "A SubProcess-owned Lane BPMNShape must preserve the canonical header and side insets.",
                        f"xml:{lane_id}", f"xml:{container_id}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
            elif owner_name == "lane":
                side_inset_valid = (
                    lane_bounds[0] >= container_bounds[0] + CANONICAL_LANE_CONTAINER_INSET - DI_GEOMETRY_TOLERANCE
                    and lane_bounds[0] + lane_bounds[2]
                    <= container_bounds[0] + container_bounds[2] - CANONICAL_LANE_CONTAINER_INSET + DI_GEOMETRY_TOLERANCE
                )
                if not side_inset_valid:
                    findings.append(_finding(
                        "di_nested_lane_inset_invalid", "error",
                        "A nested Lane BPMNShape must preserve the canonical inset from its parent Lane.",
                        f"xml:{lane_id}", f"xml:{container_id}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))

    for (plane, lane_set), sibling_ids in lanes_by_plane_lane_set.items():
        if len(sibling_ids) < 2:
            continue
        ordered_ids = sorted(sibling_ids)
        plane_bounds = shape_bounds_by_plane[plane]
        rectangles = {lane_id: plane_bounds[lane_id] for lane_id in ordered_ids}
        lane_spatial_index = _StaticSpatialIndex(
            (_rectangle_spatial_bounds(bounds), (lane_id, bounds))
            for lane_id, bounds in rectangles.items()
        )
        for first_id in ordered_ids:
            if "di_sibling_lane_overlap" in collision_truncated_codes:
                break
            first_bounds = rectangles[first_id]
            candidates = sorted(
                lane_spatial_index.query(_rectangle_spatial_bounds(first_bounds)),
                key=lambda item: item[0],
            )
            for second_id, second_bounds in candidates:
                if second_id <= first_id or not rectangles_overlap(first_bounds, second_bounds):
                    continue
                append_collision_finding(
                    "di_sibling_lane_overlap",
                    "Sibling Lane BPMNShape bounds in one LaneSet must not overlap or be identical.",
                    f"xml:{first_id}", f"xml:{second_id}",
                    f"xml:{plane.attrib.get('id', 'plane')}",
                )
                if "di_sibling_lane_overlap" in collision_truncated_codes:
                    break

        x_centres = [rectangles[lane_id][0] + rectangles[lane_id][2] / 2 for lane_id in ordered_ids]
        y_centres = [rectangles[lane_id][1] + rectangles[lane_id][3] / 2 for lane_id in ordered_ids]
        stacked_vertically = max(y_centres) - min(y_centres) >= max(x_centres) - min(x_centres)
        if stacked_vertically:
            cross_starts = [rectangles[lane_id][0] for lane_id in ordered_ids]
            cross_ends = [rectangles[lane_id][0] + rectangles[lane_id][2] for lane_id in ordered_ids]
            bands = sorted(
                ((rectangles[lane_id][1], rectangles[lane_id][1] + rectangles[lane_id][3], lane_id)
                 for lane_id in ordered_ids),
                key=lambda item: (item[0], item[2]),
            )
        else:
            cross_starts = [rectangles[lane_id][1] for lane_id in ordered_ids]
            cross_ends = [rectangles[lane_id][1] + rectangles[lane_id][3] for lane_id in ordered_ids]
            bands = sorted(
                ((rectangles[lane_id][0], rectangles[lane_id][0] + rectangles[lane_id][2], lane_id)
                 for lane_id in ordered_ids),
                key=lambda item: (item[0], item[2]),
            )
        if (
            max(cross_starts) - min(cross_starts) > DI_GEOMETRY_TOLERANCE
            or max(cross_ends) - min(cross_ends) > DI_GEOMETRY_TOLERANCE
        ):
            findings.append(_finding(
                "di_sibling_lane_band_misaligned", "error",
                "Sibling Lane BPMNShapes in one LaneSet must span the same partition cross-axis.",
                *(f"xml:{lane_id}" for lane_id in ordered_ids),
                f"xml:{plane.attrib.get('id', 'plane')}",
            ))
        lane_set_id = lane_set.attrib.get("id", "laneSet")
        for (_, previous_end, previous_id), (next_start, _, next_id) in zip(bands, bands[1:]):
            gap = next_start - previous_end
            if gap > CANONICAL_LANE_GUTTER + DI_GEOMETRY_TOLERANCE:
                findings.append(_finding(
                    "di_sibling_lane_partition_gap", "error",
                    "Sibling Lane BPMNShapes contain a gap larger than the canonical lane-band gutter.",
                    f"xml:{previous_id}", f"xml:{next_id}", f"xml:{lane_set_id}",
                    f"xml:{plane.attrib.get('id', 'plane')}",
                ))

    lane_for_flow_node: dict[str, str] = {}
    for lane in (item for item in elements if item.tag == _tag(BPMN_MODEL_NS, "lane")):
        lane_id = lane.attrib.get("id")
        if not lane_id:
            continue
        for reference in lane.findall(_tag(BPMN_MODEL_NS, "flowNodeRef")):
            value = resolved_document_qname_reference(
                reference, (reference.text or "").strip(),
            ) or ""
            if value and ":" not in value:
                lane_for_flow_node[value] = lane_id
    key_to_id = {
        element.attrib[_tag(COSTRUCT_NS, "key")]: element.attrib["id"]
        for element in elements
        if element.attrib.get(_tag(COSTRUCT_NS, "key")) and element.attrib.get("id")
    }
    canonical_lane_by_id: dict[str, str] = {}
    if canonical_payload is not None:
        raw_nodes = canonical_payload.get("nodes")
        if isinstance(raw_nodes, list):
            for raw_node in raw_nodes:
                if not isinstance(raw_node, dict):
                    continue
                key = raw_node.get("key")
                lane_key = raw_node.get("lane_key")
                if isinstance(key, str) and isinstance(lane_key, str):
                    element_id = key_to_id.get(key)
                    lane_id = key_to_id.get(lane_key)
                    if element_id and lane_id:
                        canonical_lane_by_id[element_id] = lane_id

    def semantic_shape_container(
        element: ElementTree.Element,
        plane_bounds: Mapping[str, tuple[float, float, float, float]],
    ) -> str | None:
        element_id = element.attrib.get("id", "")
        if element_id in lane_for_flow_node:
            return lane_for_flow_node[element_id]
        if element_id in canonical_lane_by_id:
            return canonical_lane_by_id[element_id]
        parent = parent_by_element.get(element)
        while parent is not None:
            parent_name = _local_name(parent.tag)
            if parent_name in {"subProcess", "adHocSubProcess", "transaction"}:
                return parent.attrib.get("id")
            if parent_name == "process":
                return next(
                    (
                        participant_id
                        for participant_id in participant_ids_by_process.get(
                            parent.attrib.get("id", ""), [],
                        )
                        if participant_id in plane_bounds
                    ),
                    None,
                )
            if parent_name in {"collaboration", "definitions"}:
                return None
            parent = parent_by_element.get(parent)
        return None

    for plane, plane_bounds, reference in (
        (plane, shape_bounds_by_plane.get(plane, {}), reference)
        for plane, plane_shapes in shape_refs_by_plane.items()
        for reference in sorted(plane_shapes)
    ):
        semantic = semantic_by_id.get(reference)
        bounds = plane_bounds.get(reference)
        if semantic is None or bounds is None:
            continue
        if _local_name(semantic.tag) == "boundaryEvent":
            attached_id = resolved_document_qname_reference(
                semantic, semantic.attrib.get("attachedToRef"),
            )
            attached_bounds = plane_bounds.get(attached_id or "")
            if attached_bounds is not None:
                centre_on_perimeter, overlap_valid, overlap_ratio = boundary_attachment_geometry_valid(
                    attached_bounds, bounds,
                )
                if overlap_ratio <= 0:
                    findings.append(_finding(
                        "di_boundary_event_detached", "error",
                        "A Boundary Event BPMNShape must overlap its attached Activity perimeter.",
                        f"xml:{reference}", f"xml:{attached_id or 'missing'}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
                if not centre_on_perimeter:
                    findings.append(_finding(
                        "di_boundary_event_not_on_perimeter", "error",
                        "A Boundary Event BPMNShape must be centred on its attached Activity perimeter.",
                        f"xml:{reference}", f"xml:{attached_id or 'missing'}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
                if not overlap_valid:
                    findings.append(_finding(
                        "di_boundary_event_overlap_invalid", "error",
                        "A Boundary Event BPMNShape must meaningfully straddle, not sit inside or mostly outside, its attached Activity.",
                        f"xml:{reference}", f"xml:{attached_id or 'missing'}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    ))
            continue
        container_id = semantic_shape_container(semantic, plane_bounds)
        if (
            container_id
            and container_id in plane_bounds
            and not rectangle_contains(plane_bounds[container_id], bounds)
        ):
            findings.append(_finding(
                "di_element_outside_container", "error",
                "A visible BPMNShape lies outside its semantic Lane, SubProcess, or Participant container.",
                f"xml:{reference}", f"xml:{container_id}",
                f"xml:{plane.attrib.get('id', 'plane')}",
            ))

    collision_shape_names = visible_shape_tags - {"participant", "lane", "group"}

    def is_legitimate_boundary_attachment(
        first_ref: str,
        first_semantic: ElementTree.Element,
        first_bounds: tuple[float, float, float, float],
        second_ref: str,
        second_semantic: ElementTree.Element,
        second_bounds: tuple[float, float, float, float],
    ) -> bool:
        for boundary_semantic, boundary_bounds, activity_ref, activity_bounds in (
            (first_semantic, first_bounds, second_ref, second_bounds),
            (second_semantic, second_bounds, first_ref, first_bounds),
        ):
            if (
                _local_name(boundary_semantic.tag) != "boundaryEvent"
                or resolved_document_qname_reference(
                    boundary_semantic,
                    boundary_semantic.attrib.get("attachedToRef"),
                ) != activity_ref
            ):
                continue
            centre_on_perimeter, overlap_valid, _overlap_ratio = boundary_attachment_geometry_valid(
                activity_bounds, boundary_bounds,
            )
            if centre_on_perimeter and overlap_valid:
                return True
        return False

    def is_expanded_container_ancestor(
        possible_container_ref: str,
        possible_container: ElementTree.Element,
        possible_descendant: ElementTree.Element,
    ) -> bool:
        if _local_name(possible_container.tag) not in {"subProcess", "adHocSubProcess", "transaction"}:
            return False
        parent = parent_by_element.get(possible_descendant)
        while parent is not None:
            if parent.attrib.get("id") == possible_container_ref:
                return True
            parent = parent_by_element.get(parent)
        return False

    labels_by_plane = {
        plane: sorted(labels, key=lambda item: (item[0], item[1], item[2]))
        for plane, labels in label_bounds_by_plane.items()
    }
    label_spatial_index_by_plane = {
        plane: _StaticSpatialIndex(
            (
                _rectangle_spatial_bounds(bounds),
                (ordinal, label_ref, owner_ref, bounds),
            )
            for ordinal, (label_ref, owner_ref, bounds) in enumerate(labels)
        )
        for plane, labels in labels_by_plane.items()
    }
    obstacle_spatial_index_by_plane: dict[
        ElementTree.Element,
        _StaticSpatialIndex[
            tuple[str, ElementTree.Element, tuple[float, float, float, float]]
        ],
    ] = {}

    # Compare visual peers plane-locally. Participant/Lane shapes are handled
    # by their dedicated containment/partition rules, and an expanded
    # SubProcess may legitimately contain descendant shapes. Everything else,
    # including process-level Artifacts over lane-owned FlowNodes, must retain
    # an independent hit area.
    for plane, plane_shapes in shape_refs_by_plane.items():
        plane_bounds = shape_bounds_by_plane.get(plane, {})
        collision_shapes: list[
            tuple[str, ElementTree.Element, tuple[float, float, float, float]]
        ] = []
        for reference in plane_shapes:
            semantic = semantic_by_id.get(reference)
            bounds = plane_bounds.get(reference)
            if (
                semantic is not None
                and bounds is not None
                and _local_name(semantic.tag) in collision_shape_names
            ):
                collision_shapes.append((reference, semantic, bounds))
        collision_shapes.sort(key=lambda item: item[0])
        collision_shape_index = _StaticSpatialIndex(
            (_rectangle_spatial_bounds(bounds), item)
            for item in collision_shapes
            for bounds in (item[2],)
        )
        obstacle_shapes = sorted(
            (
                (reference, semantic, bounds)
                for reference in plane_shapes
                for semantic in (semantic_by_id.get(reference),)
                for bounds in (plane_bounds.get(reference),)
                if semantic is not None
                and bounds is not None
                and _local_name(semantic.tag) not in {"participant", "lane", "group"}
            ),
            key=lambda item: item[0],
        )
        obstacle_spatial_index_by_plane[plane] = _StaticSpatialIndex(
            (_rectangle_spatial_bounds(bounds), item)
            for item in obstacle_shapes
            for bounds in (item[2],)
        )
        for first_ref, first_semantic, first_bounds in collision_shapes:
            if "di_shape_overlap" in collision_truncated_codes:
                break
            candidates = sorted(
                collision_shape_index.query(_rectangle_spatial_bounds(first_bounds)),
                key=lambda item: item[0],
            )
            for second_ref, second_semantic, second_bounds in candidates:
                if "di_shape_overlap" in collision_truncated_codes:
                    break
                if second_ref <= first_ref or not rectangles_overlap(first_bounds, second_bounds):
                    continue
                if is_expanded_container_ancestor(first_ref, first_semantic, second_semantic) or (
                    is_expanded_container_ancestor(second_ref, second_semantic, first_semantic)
                ):
                    continue
                if is_legitimate_boundary_attachment(
                    first_ref, first_semantic, first_bounds,
                    second_ref, second_semantic, second_bounds,
                ):
                    continue
                append_collision_finding(
                    "di_shape_overlap",
                    "Peer renderable BPMNShape bounds overlap in the same BPMNPlane.",
                    f"xml:{first_ref}", f"xml:{second_ref}",
                    f"xml:{plane.attrib.get('id', 'plane')}",
                )

        labels = labels_by_plane.get(plane, [])
        # A label may intentionally lie within its own owning shape.  Every
        # other non-container shape must treat those explicit bounds as an
        # occupied hit area.
        for label_ref, owner_ref, label_bounds in labels:
            if "di_shape_intersects_label" in collision_truncated_codes:
                break
            owner_semantic = semantic_by_id.get(owner_ref)
            candidates = sorted(
                collision_shape_index.query(_rectangle_spatial_bounds(label_bounds)),
                key=lambda item: item[0],
            )
            for shape_ref, shape_semantic, bounds in candidates:
                if "di_shape_intersects_label" in collision_truncated_codes:
                    break
                if shape_ref == owner_ref or not rectangles_overlap(label_bounds, bounds):
                    continue
                if owner_semantic is not None and is_expanded_container_ancestor(
                    shape_ref, shape_semantic, owner_semantic,
                ):
                    continue
                append_collision_finding(
                    "di_shape_intersects_label",
                    "A renderable BPMNShape overlaps another diagram element's BPMNLabel Bounds.",
                    f"xml:{shape_ref}", f"xml:{label_ref}",
                )
        label_index = label_spatial_index_by_plane.get(plane)
        if label_index is not None:
            for first_ordinal, (first_ref, _first_owner, first_bounds) in enumerate(labels):
                if "di_label_overlap" in collision_truncated_codes:
                    break
                candidates = sorted(
                    label_index.query(_rectangle_spatial_bounds(first_bounds)),
                    key=lambda item: item[0],
                )
                for second_ordinal, second_ref, _second_owner, second_bounds in candidates:
                    if "di_label_overlap" in collision_truncated_codes:
                        break
                    if second_ordinal <= first_ordinal or not rectangles_overlap(
                        first_bounds, second_bounds,
                    ):
                        continue
                    append_collision_finding(
                        "di_label_overlap",
                        "BPMNLabel Bounds overlap in the same BPMNPlane.",
                        f"xml:{first_ref}", f"xml:{second_ref}",
                    )

    def point_touches_boundary(
        point: tuple[float, float],
        bounds: tuple[float, float, float, float],
        semantic: ElementTree.Element | None = None,
        *,
        tolerance: float = 2.0,
    ) -> bool:
        x, y = point
        left, top, width, height = bounds
        right = left + width
        bottom = top + height
        if not (left - tolerance <= x <= right + tolerance and top - tolerance <= y <= bottom + tolerance):
            return False
        local_name = _local_name(semantic.tag) if semantic is not None else ""
        radius_x = width / 2.0
        radius_y = height / 2.0
        centre_x = left + radius_x
        centre_y = top + radius_y
        if radius_x <= 0 or radius_y <= 0:
            return min(abs(x - left), abs(x - right), abs(y - top), abs(y - bottom)) <= tolerance
        if local_name in {
            "startEvent",
            "intermediateCatchEvent",
            "intermediateThrowEvent",
            "boundaryEvent",
            "endEvent",
        }:
            normalized_radius = (
                ((x - centre_x) / radius_x) ** 2
                + ((y - centre_y) / radius_y) ** 2
            ) ** 0.5
            return abs(normalized_radius - 1.0) * min(radius_x, radius_y) <= tolerance
        if local_name in {
            "exclusiveGateway",
            "parallelGateway",
            "inclusiveGateway",
            "eventBasedGateway",
            "complexGateway",
        }:
            normalized_radius = (
                abs(x - centre_x) / radius_x
                + abs(y - centre_y) / radius_y
            )
            return abs(normalized_radius - 1.0) * min(radius_x, radius_y) <= tolerance
        return min(abs(x - left), abs(x - right), abs(y - top), abs(y - bottom)) <= tolerance

    def segment_intersects_rectangle_interior(
        first: tuple[float, float],
        second: tuple[float, float],
        bounds: tuple[float, float, float, float],
        *,
        clearance: float = 0.5,
    ) -> bool:
        """Return whether a segment enters a shape's interior.

        Liang-Barsky clipping keeps this correct even when an already-invalid
        non-orthogonal route reaches this independent fail-closed check.
        """

        left, top, width, height = bounds
        xmin = left + clearance
        xmax = left + width - clearance
        ymin = top + clearance
        ymax = top + height - clearance
        if xmin >= xmax or ymin >= ymax:
            return False
        dx = second[0] - first[0]
        dy = second[1] - first[1]
        lower = 0.0
        upper = 1.0
        for p, q in (
            (-dx, first[0] - xmin),
            (dx, xmax - first[0]),
            (-dy, first[1] - ymin),
            (dy, ymax - first[1]),
        ):
            if p == 0:
                if q < 0:
                    return False
                continue
            ratio = q / p
            if p < 0:
                lower = max(lower, ratio)
            else:
                upper = min(upper, ratio)
            if lower > upper:
                return False
        return lower <= upper

    def same_di_point(first: tuple[float, float], second: tuple[float, float]) -> bool:
        return (
            abs(first[0] - second[0]) <= 0.01
            and abs(first[1] - second[1]) <= 0.01
        )

    def point_on_di_segment(
        point: tuple[float, float],
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> bool:
        tolerance = 0.01
        cross_product = (
            (point[0] - first[0]) * (second[1] - first[1])
            - (point[1] - first[1]) * (second[0] - first[0])
        )
        scale = max(1.0, abs(second[0] - first[0]), abs(second[1] - first[1]))
        return (
            abs(cross_product) <= tolerance * scale
            and min(first[0], second[0]) - tolerance
            <= point[0]
            <= max(first[0], second[0]) + tolerance
            and min(first[1], second[1]) - tolerance
            <= point[1]
            <= max(first[1], second[1]) + tolerance
        )

    def di_segment_relation(
        first_start: tuple[float, float],
        first_end: tuple[float, float],
        second_start: tuple[float, float],
        second_end: tuple[float, float],
    ) -> tuple[str, tuple[float, float], float] | None:
        """Classify an orthogonal segment crossing or shared interior span."""

        tolerance = 0.01
        first_horizontal = abs(first_start[1] - first_end[1]) <= tolerance
        first_vertical = abs(first_start[0] - first_end[0]) <= tolerance
        second_horizontal = abs(second_start[1] - second_end[1]) <= tolerance
        second_vertical = abs(second_start[0] - second_end[0]) <= tolerance
        if not ((first_horizontal or first_vertical) and (second_horizontal or second_vertical)):
            return None
        if first_horizontal and second_horizontal:
            if abs(first_start[1] - second_start[1]) > tolerance:
                return None
            low = max(min(first_start[0], first_end[0]), min(second_start[0], second_end[0]))
            high = min(max(first_start[0], first_end[0]), max(second_start[0], second_end[0]))
            if high - low > tolerance:
                return "overlap", ((low + high) / 2.0, first_start[1]), high - low
            return None
        if first_vertical and second_vertical:
            if abs(first_start[0] - second_start[0]) > tolerance:
                return None
            low = max(min(first_start[1], first_end[1]), min(second_start[1], second_end[1]))
            high = min(max(first_start[1], first_end[1]), max(second_start[1], second_end[1]))
            if high - low > tolerance:
                return "overlap", (first_start[0], (low + high) / 2.0), high - low
            return None
        if first_horizontal and second_vertical:
            horizontal_start, horizontal_end = first_start, first_end
            vertical_start, vertical_end = second_start, second_end
        elif first_vertical and second_horizontal:
            horizontal_start, horizontal_end = second_start, second_end
            vertical_start, vertical_end = first_start, first_end
        else:
            # A zero-length waypoint pair is independently rejected and does
            # not supply a meaningful route segment for pairwise geometry.
            return None
        point = (vertical_start[0], horizontal_start[1])
        if point_on_di_segment(point, horizontal_start, horizontal_end) and point_on_di_segment(
            point, vertical_start, vertical_end,
        ):
            return "crossing", point, 0.0
        return None

    di_flow_refs_by_plane: dict[ElementTree.Element, set[str]] = {}
    edge_routes_by_plane: dict[
        ElementTree.Element,
        list[tuple[str, tuple[str, str] | None, list[tuple[float, float]]]],
    ] = {}
    for edge in (element for element in elements if element.tag == _tag(BPMN_DI_NS, "BPMNEdge")):
        reference = resolved_document_qname_reference(
            edge, edge.attrib.get("bpmnElement"),
        )
        plane = parent_by_element.get(edge)
        valid_plane = plane is not None and plane.tag == _tag(BPMN_DI_NS, "BPMNPlane")
        if not reference or reference not in flow_ids:
            findings.append(_finding("di_edge_reference_missing", "error", "A BPMNEdge references a missing sequence/message flow.", f"xml:{edge.attrib.get('id', 'edge')}"))
        elif reference and valid_plane:
            assert plane is not None
            plane_flow_refs = di_flow_refs_by_plane.setdefault(plane, set())
            if reference in plane_flow_refs:
                findings.append(_finding(
                    "di_edge_duplicate", "error",
                    f"Flow {reference!r} has more than one BPMNEdge in one BPMNPlane.",
                    f"xml:{reference}", f"xml:{plane.attrib.get('id', 'plane')}",
                ))
            plane_flow_refs.add(reference)
        points: list[tuple[float, float]] = []
        for waypoint in (child for child in edge if child.tag == _tag(OMG_DI_NS, "waypoint")):
            try:
                point = (float(waypoint.attrib["x"]), float(waypoint.attrib["y"]))
                if not all(isfinite(value) for value in point):
                    raise ValueError("non-finite waypoint")
                points.append(point)
            except (KeyError, TypeError, ValueError):
                append_collision_finding(
                    "di_waypoint_invalid",
                    "A BPMNEdge waypoint is not numeric.",
                    f"xml:{edge.attrib.get('id', 'edge')}",
                )
        if len(points) < 2:
            append_collision_finding(
                "di_waypoints_missing",
                "A BPMNEdge must contain at least two DI waypoints.",
                f"xml:{edge.attrib.get('id', 'edge')}",
            )
        if any(first == second for first, second in zip(points, points[1:], strict=False)):
            append_collision_finding(
                "di_waypoint_duplicate",
                "A BPMNEdge contains a redundant consecutive waypoint.",
                f"xml:{edge.attrib.get('id', 'edge')}",
            )
        if not normative_authority and any(
            (first[0] == middle[0] == last[0]) or (first[1] == middle[1] == last[1])
            for first, middle, last in zip(points, points[1:], points[2:], strict=False)
        ):
            append_collision_finding(
                "di_waypoint_collinear",
                "A BPMNEdge contains an unnecessary collinear waypoint.",
                f"xml:{edge.attrib.get('id', 'edge')}",
            )
        if any(first[0] != second[0] and first[1] != second[1] for first, second in zip(points, points[1:], strict=False)):
            append_collision_finding(
                "di_route_not_orthogonal",
                "The Costruct profile requires orthogonal BPMN DI edge segments.",
                f"xml:{edge.attrib.get('id', 'edge')}",
            )
        endpoints = flow_endpoints.get(reference or "")
        edge_reference = edge.attrib.get("id") or reference or "edge"
        if (
            len(points) >= 2
            and plane is not None
            and plane.tag == _tag(BPMN_DI_NS, "BPMNPlane")
        ):
            edge_routes_by_plane.setdefault(plane, []).append((
                edge_reference,
                endpoints,
                points,
            ))
            label_index = label_spatial_index_by_plane.get(plane)
            intersected_labels: dict[
                int,
                tuple[str, tuple[float, float, float, float]],
            ] = {}
            if (
                label_index is not None
                and "di_edge_intersects_label" not in collision_truncated_codes
            ):
                remaining_label_findings = (
                    MAX_DI_COLLISION_FINDINGS_PER_CODE
                    - collision_finding_counts["di_edge_intersects_label"]
                    + 1
                )
                for first, second in zip(points, points[1:], strict=False):
                    for ordinal, label_ref, _owner_ref, label_bounds in label_index.query(
                        _segment_spatial_bounds(first, second),
                    ):
                        if segment_intersects_rectangle_interior(first, second, label_bounds):
                            intersected_labels[ordinal] = (label_ref, label_bounds)
                            if len(intersected_labels) >= remaining_label_findings:
                                break
                    if len(intersected_labels) >= remaining_label_findings:
                        break
            for ordinal in sorted(intersected_labels):
                label_ref, _label_bounds = intersected_labels[ordinal]
                append_collision_finding(
                        "di_edge_intersects_label",
                        "A BPMNEdge segment intersects explicit BPMNLabel Bounds.",
                        f"xml:{edge_reference}", f"xml:{label_ref}",
                    )
        if endpoints and len(points) >= 2 and valid_plane:
            assert plane is not None
            plane_shapes = shape_refs_by_plane.get(plane, {})
            plane_bounds = shape_bounds_by_plane.get(plane, {})
            owner_fallbacks = data_association_io_owner_fallbacks.get(
                reference or "",
                (None, None),
            )
            endpoints = tuple(
                owner_id
                if endpoint_id not in plane_bounds and owner_id is not None
                else endpoint_id
                for endpoint_id, owner_id in zip(
                    endpoints,
                    owner_fallbacks,
                    strict=True,
                )
            )
            source_shape_id = plane_shapes.get(endpoints[0], "")
            target_shape_id = plane_shapes.get(endpoints[1], "")
            source_bounds = plane_bounds.get(endpoints[0])
            target_bounds = plane_bounds.get(endpoints[1])
            if source_bounds is None or target_bounds is None:
                findings.append(_finding(
                    "di_edge_endpoint_shape_missing", "error",
                    "A BPMNEdge endpoint must resolve to source and target BPMNShapes in the same BPMNPlane.",
                    f"xml:{reference or edge.attrib.get('id', 'edge')}",
                ))
            else:
                for attribute, endpoint_id, expected_shape_id in (
                    ("sourceElement", endpoints[0], source_shape_id),
                    ("targetElement", endpoints[1], target_shape_id),
                ):
                    di_reference = edge.attrib.get(attribute)
                    if not di_reference:
                        continue
                    referenced_shape_id = resolved_document_qname_reference(
                        edge,
                        di_reference,
                        diagram_reference=True,
                    ) or ""
                    referenced_shape = shape_by_di_id.get(referenced_shape_id)
                    referenced_semantic_id = (
                        resolved_document_qname_reference(
                            referenced_shape,
                            referenced_shape.attrib.get("bpmnElement"),
                        )
                        if referenced_shape is not None
                        else None
                    )
                    if (
                        referenced_shape is None
                        or parent_by_element.get(referenced_shape) is not plane
                        or referenced_semantic_id != endpoint_id
                        or referenced_shape_id != expected_shape_id
                    ):
                        findings.append(_finding(
                            f"di_edge_{attribute.removesuffix('Element').lower()}_element_mismatch",
                            "error",
                            f"BPMNEdge@{attribute} must reference the in-plane BPMNShape for the semantic flow endpoint.",
                            f"xml:{edge.attrib.get('id', 'edge')}",
                            f"xml:{di_reference}", f"xml:{endpoint_id}",
                        ))
                if not point_touches_boundary(
                    points[0], source_bounds, semantic_by_id.get(endpoints[0]),
                ):
                    findings.append(_finding(
                        "di_edge_source_not_anchored", "error",
                        "The first BPMNEdge waypoint must touch the source BPMNShape boundary.",
                        f"xml:{reference or edge.attrib.get('id', 'edge')}",
                    ))
                if not point_touches_boundary(
                    points[-1], target_bounds, semantic_by_id.get(endpoints[1]),
                ):
                    findings.append(_finding(
                        "di_edge_target_not_anchored", "error",
                        "The last BPMNEdge waypoint must touch the target BPMNShape boundary.",
                        f"xml:{reference or edge.attrib.get('id', 'edge')}",
                    ))
                endpoint_ids = set(endpoints)
                obstacle_index = obstacle_spatial_index_by_plane.get(plane)
                obstacle_candidates: dict[
                    str,
                    tuple[ElementTree.Element, tuple[float, float, float, float]],
                ] = {}
                if (
                    obstacle_index is not None
                    and "di_edge_intersects_shape" not in collision_truncated_codes
                ):
                    remaining_shape_findings = (
                        MAX_DI_COLLISION_FINDINGS_PER_CODE
                        - collision_finding_counts["di_edge_intersects_shape"]
                        + 1
                    )
                    for first, second in zip(points, points[1:], strict=False):
                        for obstacle_ref, obstacle_semantic, obstacle_bounds in obstacle_index.query(
                            _segment_spatial_bounds(first, second),
                        ):
                            if obstacle_ref in endpoint_ids:
                                continue
                            # Expanded subprocesses and similar containers are
                            # not obstacles to routes between elements drawn
                            # inside them.
                            if rectangle_contains(obstacle_bounds, source_bounds) or rectangle_contains(
                                obstacle_bounds, target_bounds,
                            ):
                                continue
                            if segment_intersects_rectangle_interior(
                                first, second, obstacle_bounds,
                            ):
                                obstacle_candidates[obstacle_ref] = (
                                    obstacle_semantic, obstacle_bounds,
                                )
                                if len(obstacle_candidates) >= remaining_shape_findings:
                                    break
                        if len(obstacle_candidates) >= remaining_shape_findings:
                            break
                for obstacle_ref in sorted(obstacle_candidates):
                    _obstacle_semantic, _obstacle_bounds = obstacle_candidates[obstacle_ref]
                    append_collision_finding(
                        "di_edge_intersects_shape",
                        "A BPMNEdge segment intersects a non-endpoint renderable BPMNShape.",
                        f"xml:{reference or edge.attrib.get('id', 'edge')}",
                        f"xml:{obstacle_ref}",
                    )

    def route_endpoint_points(
        endpoints: tuple[str, str],
        points: list[tuple[float, float]],
        semantic_id: str,
    ) -> list[tuple[float, float]]:
        result: list[tuple[float, float]] = []
        if endpoints[0] == semantic_id:
            result.append(points[0])
        if endpoints[1] == semantic_id:
            result.append(points[-1])
        return result

    route_relation_candidate_work = 0
    route_candidate_work_exhausted = False
    for plane, routes in edge_routes_by_plane.items():
        if route_candidate_work_exhausted:
            break
        ordered_routes = sorted(routes, key=lambda item: item[0])
        route_segments: list[
            tuple[int, int, tuple[float, float], tuple[float, float]]
        ] = []
        for route_index, (_route_ref, _endpoints, points) in enumerate(ordered_routes):
            route_segments.extend(
                (route_index, segment_index, first, second)
                for segment_index, (first, second) in enumerate(
                    zip(points, points[1:], strict=False),
                )
            )
        route_segment_index = _StaticSpatialIndex(
            (_segment_spatial_bounds(first, second, padding=0.01), segment)
            for segment in route_segments
            for first, second in ((segment[2], segment[3]),)
        )
        segments_by_route: list[
            list[tuple[int, int, tuple[float, float], tuple[float, float]]]
        ] = [[] for _route in ordered_routes]
        for segment in route_segments:
            segments_by_route[segment[0]].append(segment)

        def route_pair_relation_kinds(
            first_index: int,
            second_index: int,
            relation_records: list[
                tuple[
                    int,
                    int,
                    tuple[float, float],
                    tuple[float, float],
                    tuple[float, float],
                    tuple[float, float],
                    tuple[str, tuple[float, float], float],
                ]
            ],
        ) -> set[str]:
            _first_ref, first_endpoints, first_points = ordered_routes[first_index]
            _second_ref, second_endpoints, second_points = ordered_routes[second_index]
            relation_records = sorted(
                relation_records,
                key=lambda item: (item[0], item[1]),
            )
            shared_route_points: list[tuple[float, float]] = []
            if first_endpoints is not None and second_endpoints is not None:
                shared_semantic_ids = set(first_endpoints) & set(second_endpoints)
                for shared_id in shared_semantic_ids:
                    for first_point in route_endpoint_points(
                        first_endpoints, first_points, shared_id,
                    ):
                        for second_point in route_endpoint_points(
                            second_endpoints, second_points, shared_id,
                        ):
                            if same_di_point(first_point, second_point):
                                shared_route_points.append(first_point)

            # A permitted shared stub has two legitimate contact points: the
            # coincident semantic endpoint and the nearby branch where the
            # routes separate.  Recording the branch prevents the following
            # perpendicular segments from becoming false crossings.
            allowed_contact_points = list(shared_route_points)
            for (
                _first_segment_index,
                _second_segment_index,
                first_start,
                first_end,
                second_start,
                second_end,
                relation,
            ) in relation_records:
                if (
                    relation[0] != "overlap"
                    or relation[2] > DI_SHARED_ENDPOINT_STUB_MAX + 0.01
                ):
                    continue
                _kind, midpoint, overlap_length = relation
                for shared_point in shared_route_points:
                    shared_anchors_overlap = (
                        point_on_di_segment(shared_point, first_start, first_end)
                        and point_on_di_segment(shared_point, second_start, second_end)
                        and (
                            abs(abs(shared_point[0] - midpoint[0]) - overlap_length / 2.0) <= 0.01
                            if abs(first_start[1] - first_end[1]) <= 0.01
                            else abs(abs(shared_point[1] - midpoint[1]) - overlap_length / 2.0) <= 0.01
                        )
                    )
                    if shared_anchors_overlap:
                        allowed_contact_points.append((
                            2.0 * midpoint[0] - shared_point[0],
                            2.0 * midpoint[1] - shared_point[1],
                        ))

            relation_kinds: set[str] = set()
            for (
                _first_segment_index,
                _second_segment_index,
                first_start,
                first_end,
                second_start,
                second_end,
                relation,
            ) in relation_records:
                kind, point, overlap_length = relation
                if kind == "crossing" and any(
                    same_di_point(point, contact_point)
                    for contact_point in allowed_contact_points
                ):
                    continue
                if (
                    kind == "overlap"
                    and overlap_length <= DI_SHARED_ENDPOINT_STUB_MAX + 0.01
                ):
                    common_stub_at_shared_endpoint = any(
                        point_on_di_segment(shared_point, first_start, first_end)
                        and point_on_di_segment(shared_point, second_start, second_end)
                        and (
                            abs(abs(shared_point[0] - point[0]) - overlap_length / 2.0) <= 0.01
                            if abs(first_start[1] - first_end[1]) <= 0.01
                            else abs(abs(shared_point[1] - point[1]) - overlap_length / 2.0) <= 0.01
                        )
                        for shared_point in shared_route_points
                    )
                    if common_stub_at_shared_endpoint:
                        continue
                relation_kinds.add(kind)
            return relation_kinds

        for first_index, first_segments in enumerate(segments_by_route):
            if (
                "di_edge_route_overlap" in collision_truncated_codes
                and "di_edge_route_crossing" in collision_truncated_codes
            ):
                break
            relation_records_by_second_route: dict[
                int,
                list[
                    tuple[
                        int,
                        int,
                        tuple[float, float],
                        tuple[float, float],
                        tuple[float, float],
                        tuple[float, float],
                        tuple[str, tuple[float, float], float],
                    ]
                ],
            ] = {}
            first_ref = ordered_routes[first_index][0]
            for _, first_segment_index, first_start, first_end in first_segments:
                candidates = route_segment_index.query(
                    _segment_spatial_bounds(first_start, first_end, padding=0.01),
                )
                for second_index, second_segment_index, second_start, second_end in candidates:
                    if second_index <= first_index or ordered_routes[second_index][0] == first_ref:
                        continue
                    if route_relation_candidate_work >= MAX_DI_ROUTE_RELATION_CANDIDATE_WORK:
                        route_candidate_work_exhausted = True
                        break
                    route_relation_candidate_work += 1
                    relation = di_segment_relation(
                        first_start, first_end, second_start, second_end,
                    )
                    if relation is None:
                        continue
                    relation_records_by_second_route.setdefault(second_index, []).append((
                        first_segment_index,
                        second_segment_index,
                        first_start,
                        first_end,
                        second_start,
                        second_end,
                        relation,
                    ))
                if route_candidate_work_exhausted:
                    break

            for second_index in sorted(relation_records_by_second_route):
                second_ref = ordered_routes[second_index][0]
                relation_kinds = route_pair_relation_kinds(
                    first_index,
                    second_index,
                    relation_records_by_second_route[second_index],
                )
                if "overlap" in relation_kinds:
                    append_collision_finding(
                        "di_edge_route_overlap",
                        "Unrelated BPMNEdges share an interior routing segment.",
                        f"xml:{first_ref}", f"xml:{second_ref}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    )
                if "crossing" in relation_kinds:
                    append_collision_finding(
                        "di_edge_route_crossing",
                        "BPMNEdges cross without a coincident shared semantic endpoint.",
                        f"xml:{first_ref}", f"xml:{second_ref}",
                        f"xml:{plane.attrib.get('id', 'plane')}",
                    )
            if route_candidate_work_exhausted:
                break
    if route_candidate_work_exhausted:
        findings.append(_finding(
            "di_collision_analysis_budget_exceeded",
            "error",
            "BPMNEdge collision analysis exceeded the deterministic route-candidate work budget.",
            f"route-candidate-budget:{MAX_DI_ROUTE_RELATION_CANDIDATE_WORK}",
        ))
    if collision_truncated_codes or route_candidate_work_exhausted:
        summary_refs = [
            *(f"finding-code:{code}" for code in sorted(collision_truncated_codes)),
            *(
                [f"route-candidate-budget:{MAX_DI_ROUTE_RELATION_CANDIDATE_WORK}"]
                if route_candidate_work_exhausted
                else []
            ),
        ]
        findings.append(_finding(
            "di_collision_findings_truncated",
            "warning",
            "DI collision validation reached deterministic report/work limits; additional diagnostics may be omitted.",
            *summary_refs,
        ))
    covered_flow_refs = {
        reference
        for references in di_flow_refs_by_plane.values()
        for reference in references
    }
    expected_flow_refs = (
        flow_ids & diagram_scope_ids
        if plane_semantic_target_by_plane
        else flow_ids
    )
    plane_scoped_flow_refs: set[str] = set()
    if not completeness_candidate_work_exhausted:
        plane_scoped_flow_refs = validate_plane_completeness(
            code="flow_di_missing",
            expected_refs=expected_flow_refs,
            covered_refs_by_plane=di_flow_refs_by_plane,
            plane_message="A supported flow has no BPMNEdge in its BPMNPlane.",
        )
    if not completeness_candidate_work_exhausted:
        append_document_completeness_findings(
            code="flow_di_missing",
            missing_refs=(
                expected_flow_refs
                - covered_flow_refs
                - plane_scoped_flow_refs
            ),
            message="A supported flow has no BPMNEdge diagram interchange record.",
        )
    if completeness_candidate_work_exhausted:
        findings.append(_finding(
            "di_completeness_analysis_budget_exceeded", "error",
            "DI completeness analysis exceeded the deterministic incomplete-Plane candidate work budget.",
            f"completeness-candidate-budget:{MAX_DI_COMPLETENESS_CANDIDATE_WORK}",
        ))
    if completeness_truncated_codes or completeness_candidate_work_exhausted:
        summary_refs = [
            *(f"finding-code:{code}" for code in sorted(completeness_truncated_codes)),
            *(
                [f"completeness-candidate-budget:{MAX_DI_COMPLETENESS_CANDIDATE_WORK}"]
                if completeness_candidate_work_exhausted
                else []
            ),
        ]
        findings.append(_finding(
            "di_completeness_findings_truncated", "warning",
            "DI completeness validation reached deterministic report/work limits; additional diagnostics may be omitted.",
            *summary_refs,
        ))

    # XSD validates QName/IDREF lexical forms, but BPMN target existence and
    # target-kind constraints require the checksum-bound 114-site pass.
    findings.extend(validate_bpmn_reference_integrity(raw, import_catalog=import_catalog))

    if xsd_adapter is None:
        from .xsd_validation import PINNED_OMG_BPMN_202_XSD_VALIDATOR

        xsd_adapter = PINNED_OMG_BPMN_202_XSD_VALIDATOR
    xsd_identity: str | None = None
    xsd_performed = False
    try:
        xsd_identity = xsd_adapter.identity
        findings.extend(xsd_adapter.validate(raw))
        xsd_performed = True
    except Exception as error:
        findings.append(_finding(
            "normative_xsd_validation_unavailable", "error",
            f"Pinned offline OMG BPMN 2.0.2 XSD validation could not run: {error}",
        ))
    return BpmnXmlValidationResult(
        report=validation_report("xml_di", findings),
        parsed_element_count=len(elements),
        xsd_validation_performed=xsd_performed,
        xsd_validator=xsd_identity,
        normative_schema_url=OMG_BPMN_202_XSD_URL,
    )
