from __future__ import annotations

"""Checksum-bound BPMN QName/IDREF inventory and integrity validation.

The official BPMN 2.0.2 schemas deliberately use ``xsd:QName`` and
``xsd:IDREF`` for model associations.  XML Schema validates the lexical form,
but it does not validate the BPMN target type (for example, that a gateway's
``default`` points at a SequenceFlow).  This module derives every such
declaration site from the pinned five-schema bundle and adds that missing,
normative reference pass.

There is intentionally no "unknown reference" fallback.  Importing this
module fails closed if the pinned schema inventory changes or if a newly
discovered QName/IDREF site has not been assigned an explicit target rule.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit

from lxml import etree

from .schemas import BpmnValidationFinding
from .xsd_registry import (
    BPMN_DI_NS,
    BPMN_MODEL_NS,
    OMG_DC_NS,
    OMG_DI_NS,
    XSD_NS,
    BpmnNormativeXsdRegistry,
    XsdAttributeRule,
    XsdElementParticle,
    clark,
    normative_xsd_registry,
    split_clark,
)
from .xml_names import is_ncname as _is_ncname


EXPECTED_SCHEMA_BUNDLE_SHA256 = (
    "69ad0e70b82a2ae1481ccb4b8448834bc9be43c4ec3c62fb09d48538864e0a87"
)
EXPECTED_XSD_INVENTORY_SHA256 = (
    "aaaf7217fffd85ee020d776dca9d13cdbcf874d27345252e5d16ed5ccd0911a7"
)
EXPECTED_REFERENCE_MANIFEST_SHA256 = (
    "c260194340cffad6264c8be0511c1fd24bbda65846c0180e669f0c6a91805631"
)
REFERENCE_MANIFEST_FORMAT_VERSION = 1
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
WSDL_NS = "http://schemas.xmlsoap.org/wsdl/"
MAX_IMPORT_DOCUMENTS = 16
MAX_IMPORT_TOTAL_BYTES = 2_000_000
MAX_IMPORT_DEPTH = 4

ReferenceKind = Literal["attribute", "child_element"]
ReferenceValueKind = Literal["QName", "IDREF", "IDREFS"]
ReferenceResolution = Literal[
    "local_required",
    "local_or_explicit_import",
    "declaration_or_explicit_import",
]

_REFERENCE_XSD_TYPES = {
    clark(XSD_NS, "QName"): "QName",
    clark(XSD_NS, "IDREF"): "IDREF",
    clark(XSD_NS, "IDREFS"): "IDREFS",
}


def _model(local_name: str) -> str:
    return clark(BPMN_MODEL_NS, local_name)


def _reference_value_kind(
    registry: BpmnNormativeXsdRegistry,
    type_qname: str | None,
    seen: frozenset[str] = frozenset(),
) -> ReferenceValueKind | None:
    """Resolve built-in or schema-derived QName/IDREF simple types."""

    if type_qname in _REFERENCE_XSD_TYPES:
        return _REFERENCE_XSD_TYPES[type_qname]  # type: ignore[return-value]
    if not type_qname or type_qname in seen:
        return None
    definition = registry.simple_types.get(type_qname)
    if definition is None:
        return None
    kinds = {
        kind
        for base in definition.base_type_qnames
        if (kind := _reference_value_kind(registry, base, seen | {type_qname})) is not None
    }
    if len(kinds) > 1:
        raise AssertionError(
            f"Ambiguous QName/IDREF simple-type derivation for {type_qname}: {sorted(kinds)!r}"
        )
    return next(iter(kinds), None)


def _bpmndi(local_name: str) -> str:
    return clark(BPMN_DI_NS, local_name)


def _di(local_name: str) -> str:
    return clark(OMG_DI_NS, local_name)


@dataclass(frozen=True, slots=True)
class ReferenceTargetRule:
    resolution: ReferenceResolution
    allowed_type_qnames: tuple[str, ...]
    forbidden_type_qnames: tuple[str, ...]
    allow_derived_types: bool
    normative_target: str


@dataclass(frozen=True, slots=True)
class BpmnReferenceSite:
    owner_type_qname: str
    kind: ReferenceKind
    field_qname: str
    value_kind: ReferenceValueKind
    target_rule: ReferenceTargetRule
    source_schema: str
    source_line: int
    evidence_id: str

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.owner_type_qname, self.kind, self.field_qname


@dataclass(frozen=True, slots=True)
class BpmnReferenceManifest:
    standard: str
    format_version: int
    schema_bundle_sha256: str
    xsd_inventory_sha256: str
    sites: tuple[BpmnReferenceSite, ...]
    manifest_sha256: str

    @property
    def attribute_sites(self) -> tuple[BpmnReferenceSite, ...]:
        return tuple(item for item in self.sites if item.kind == "attribute")

    @property
    def child_element_sites(self) -> tuple[BpmnReferenceSite, ...]:
        return tuple(item for item in self.sites if item.kind == "child_element")


@dataclass(frozen=True, slots=True)
class _TargetSpec:
    resolution: ReferenceResolution
    allowed_type_qnames: tuple[str, ...]
    forbidden_type_qnames: tuple[str, ...]
    allow_derived_types: bool
    normative_target: str


def _target(
    resolution: ReferenceResolution,
    normative_target: str,
    *allowed_types: str,
) -> _TargetSpec:
    return _TargetSpec(
        resolution,
        tuple(_model(item) for item in allowed_types),
        (),
        True,
        normative_target,
    )


def _di_target(
    resolution: ReferenceResolution,
    normative_target: str,
    *allowed_type_qnames: str,
    forbidden_type_qnames: tuple[str, ...] = (),
    allow_derived_types: bool = True,
) -> _TargetSpec:
    return _TargetSpec(
        resolution,
        tuple(allowed_type_qnames),
        forbidden_type_qnames,
        allow_derived_types,
        normative_target,
    )


def _build_target_specs() -> dict[str, _TargetSpec]:
    """Return the reviewed target rule for each of the 114 schema sites.

    Keys use ``OwnerType.@attribute`` and ``OwnerType/child`` notation.  The
    grouping below is only source-code compression: each site is named
    explicitly and the schema-derived inventory equality check below rejects
    omissions, duplicates, and extra rules.
    """

    values: dict[str, _TargetSpec] = {}

    def add(spec: _TargetSpec, *keys: str) -> None:
        for key in keys:
            if key in values:
                raise AssertionError(f"Duplicate BPMN reference target rule for {key}")
            values[key] = spec

    local_sequence = _target("local_required", "SequenceFlow", "tSequenceFlow")
    add(
        local_sequence,
        "tActivity.@default",
        "tComplexGateway.@default",
        "tExclusiveGateway.@default",
        "tInclusiveGateway.@default",
        "tFlowNode/incoming",
        "tFlowNode/outgoing",
    )
    add(
        _target("local_required", "FlowNode", "tFlowNode"),
        "tSequenceFlow.@sourceRef",
        "tSequenceFlow.@targetRef",
    )

    base_element = _target(
        "local_or_explicit_import", "BaseElement", "tBaseElement",
    )
    add(
        base_element,
        "tAssociation.@sourceRef",
        "tAssociation.@targetRef",
        "tLane.@partitionElementRef",
        "tRelationship/source",
        "tRelationship/target",
    )

    add(
        _target("local_required", "Activity", "tActivity"),
        "tBoundaryEvent.@attachedToRef",
        "tCompensateEventDefinition.@activityRef",
    )
    add(
        _target("local_or_explicit_import", "CallableElement", "tCallableElement"),
        "tCallActivity.@calledElement",
    )
    add(
        _target("local_or_explicit_import", "Choreography", "tChoreography"),
        "tCallChoreography.@calledChoreographyRef",
        "tCollaboration/choreographyRef",
    )
    add(
        _target("local_or_explicit_import", "Collaboration", "tCollaboration"),
        "tCallConversation.@calledCollaborationRef",
        "tProcess.@definitionalCollaborationRef",
    )
    add(
        _target("local_or_explicit_import", "Participant", "tParticipant"),
        "tChoreographyActivity.@initiatingParticipantRef",
        "tGlobalChoreographyTask.@initiatingParticipantRef",
        "tChoreographyActivity/participantRef",
        "tConversationNode/participantRef",
        "tParticipantAssociation/innerParticipantRef",
        "tParticipantAssociation/outerParticipantRef",
        "tPartnerEntity/participantRef",
        "tPartnerRole/participantRef",
    )
    add(
        _target("local_required", "ConversationNode", "tConversationNode"),
        "tConversationAssociation.@innerConversationNodeRef",
        "tConversationAssociation.@outerConversationNodeRef",
    )
    add(
        _target(
            "local_required",
            "Participant or ConversationNode",
            "tParticipant",
            "tConversationNode",
        ),
        "tConversationLink.@sourceRef",
        "tConversationLink.@targetRef",
    )
    add(
        _target("local_or_explicit_import", "CorrelationProperty", "tCorrelationProperty"),
        "tCorrelationPropertyBinding.@correlationPropertyRef",
        "tCorrelationKey/correlationPropertyRef",
    )
    add(
        _target("local_required", "CorrelationKey", "tCorrelationKey"),
        "tCorrelationSubscription.@correlationKeyRef",
    )

    declaration = _target(
        "declaration_or_explicit_import", "declared XML/BPMN type or implementation",
    )
    add(
        declaration,
        "tExtension.@definition",
        "tInterface.@implementationRef",
        "tItemDefinition.@structureRef",
        "tOperation.@implementationRef",
    )

    item_definition = _target(
        "local_or_explicit_import", "ItemDefinition", "tItemDefinition",
    )
    add(
        item_definition,
        "tDataInput.@itemSubjectRef",
        "tDataObject.@itemSubjectRef",
        "tDataObjectReference.@itemSubjectRef",
        "tDataOutput.@itemSubjectRef",
        "tDataStore.@itemSubjectRef",
        "tDataStoreReference.@itemSubjectRef",
        "tCorrelationProperty.@type",
        "tError.@structureRef",
        "tEscalation.@structureRef",
        "tFormalExpression.@evaluatesToTypeRef",
        "tMessage.@itemRef",
        "tProperty.@itemSubjectRef",
        "tResourceParameter.@type",
        "tSignal.@structureRef",
    )
    add(
        _target("local_required", "DataObject", "tDataObject"),
        "tDataObjectReference.@dataObjectRef",
    )
    add(
        _target("local_or_explicit_import", "DataStore", "tDataStore"),
        "tDataStoreReference.@dataStoreRef",
    )
    add(
        _target("local_or_explicit_import", "Error", "tError"),
        "tErrorEventDefinition.@errorRef",
        "tOperation/errorRef",
    )
    add(
        _target("local_or_explicit_import", "Escalation", "tEscalation"),
        "tEscalationEventDefinition.@escalationRef",
    )
    add(
        _target("local_or_explicit_import", "CategoryValue", "tCategoryValue"),
        "tGroup.@categoryValueRef",
        "tFlowElement/categoryValueRef",
    )
    add(
        _target("local_required", "DataInput", "tDataInput"),
        "tInputOutputBinding.@inputDataRef",
        "tInputSet/dataInputRefs",
        "tInputSet/optionalInputRefs",
        "tInputSet/whileExecutingInputRefs",
        "tMultiInstanceLoopCharacteristics/loopDataInputRef",
    )
    add(
        _target("local_required", "DataOutput", "tDataOutput"),
        "tInputOutputBinding.@outputDataRef",
        "tMultiInstanceLoopCharacteristics/loopDataOutputRef",
        "tOutputSet/dataOutputRefs",
        "tOutputSet/optionalOutputRefs",
        "tOutputSet/whileExecutingOutputRefs",
    )
    add(
        _target("local_required", "OutputSet", "tOutputSet"),
        "tInputSet/outputSetRefs",
    )
    add(
        _target("local_required", "InputSet", "tInputSet"),
        "tOutputSet/inputSetRefs",
    )
    add(
        _target("local_required", "FlowNode", "tFlowNode"),
        "tLane/flowNodeRef",
    )
    add(
        _target(
            "local_required",
            "ItemAwareElement",
            "tDataInput",
            "tDataOutput",
            "tProperty",
            "tDataObject",
            "tDataObjectReference",
            "tDataStoreReference",
        ),
        "tDataAssociation/sourceRef",
        "tDataAssociation/targetRef",
    )
    add(
        _target("local_or_explicit_import", "Message", "tMessage"),
        "tCorrelationPropertyRetrievalExpression.@messageRef",
        "tMessageEventDefinition.@messageRef",
        "tMessageFlow.@messageRef",
        "tReceiveTask.@messageRef",
        "tSendTask.@messageRef",
        "tOperation/inMessageRef",
        "tOperation/outMessageRef",
    )
    add(
        _target("local_or_explicit_import", "Operation", "tOperation"),
        "tInputOutputBinding.@operationRef",
        "tReceiveTask.@operationRef",
        "tSendTask.@operationRef",
        "tServiceTask.@operationRef",
        "tMessageEventDefinition/operationRef",
    )
    add(
        _target("local_required", "MessageFlow", "tMessageFlow"),
        "tMessageFlowAssociation.@innerMessageFlowRef",
        "tMessageFlowAssociation.@outerMessageFlowRef",
        "tChoreographyTask/messageFlowRef",
        "tConversationNode/messageFlowRef",
    )
    add(
        _target("local_required", "EventDefinition", "tEventDefinition"),
        "tCatchEvent/eventDefinitionRef",
        "tThrowEvent/eventDefinitionRef",
    )
    add(
        _target("local_required", "LinkEventDefinition", "tLinkEventDefinition"),
        "tLinkEventDefinition/source",
        "tLinkEventDefinition/target",
    )
    add(
        _target("local_required", "EventDefinition", "tEventDefinition"),
        "tMultiInstanceLoopCharacteristics.@oneBehaviorEventRef",
        "tMultiInstanceLoopCharacteristics.@noneBehaviorEventRef",
    )
    add(
        _target("local_or_explicit_import", "Interface", "tInterface"),
        "tCallableElement/supportedInterfaceRef",
        "tParticipant/interfaceRef",
    )
    add(
        _target("local_or_explicit_import", "EndPoint", "tEndPoint"),
        "tParticipant/endPointRef",
    )
    add(
        _target("local_or_explicit_import", "Process", "tProcess"),
        "tParticipant.@processRef",
        "tProcess/supports",
    )
    add(
        _target("local_required", "ResourceParameter", "tResourceParameter"),
        "tResourceParameterBinding.@parameterRef",
    )
    add(
        _target("local_required", "Resource", "tResource"),
        "tResourceRole/resourceRef",
    )
    add(
        _target("local_or_explicit_import", "Signal", "tSignal"),
        "tSignalEventDefinition.@signalRef",
    )
    add(
        _target(
            "local_required",
            "InteractionNode",
            "tParticipant",
            "tFlowNode",
            "tChoreographyActivity",
            "tConversationNode",
        ),
        "tMessageFlow.@sourceRef",
        "tMessageFlow.@targetRef",
    )

    add(
        _di_target(
            "local_required", "Process or Collaboration plane owner",
            _model("tProcess"), _model("tCollaboration"),
            allow_derived_types=False,
        ),
        "BPMNPlane.@bpmnElement",
    )
    add(
        _di_target(
            "local_required", "renderable BPMN connector",
            _model("tSequenceFlow"),
            _model("tMessageFlow"),
            _model("tAssociation"),
            _model("tDataAssociation"),
            _model("tConversationLink"),
        ),
        "BPMNEdge.@bpmnElement",
    )
    add(
        _di_target(
            "local_required", "renderable BPMN shape semantic",
            _model("tParticipant"),
            _model("tLane"),
            _model("tFlowNode"),
            _model("tDataObjectReference"),
            _model("tDataStoreReference"),
            _model("tDataInput"),
            _model("tDataOutput"),
            _model("tTextAnnotation"),
            _model("tGroup"),
            _model("tConversationNode"),
            forbidden_type_qnames=(_model("tChoreographyActivity"),),
        ),
        "BPMNShape.@bpmnElement",
    )
    add(
        _di_target(
            "local_required", "DI DiagramElement", _di("DiagramElement"),
        ),
        "BPMNEdge.@sourceElement",
        "BPMNEdge.@targetElement",
    )
    add(
        _di_target(
            "local_required", "BPMNShape", _bpmndi("BPMNShape"),
        ),
        "BPMNShape.@choreographyActivityShape",
    )
    add(
        _di_target(
            "local_required", "BPMNLabelStyle", _bpmndi("BPMNLabelStyle"),
        ),
        "BPMNLabel.@labelStyle",
    )
    return values


_TARGET_SPECS = _build_target_specs()


def _source_key(owner_type_qname: str, kind: ReferenceKind, field_qname: str) -> str:
    owner = split_clark(owner_type_qname)[1]
    field = split_clark(field_qname)[1]
    separator = ".@" if kind == "attribute" else "/"
    return f"{owner}{separator}{field}"


def _reference_evidence_id(owner: str, kind: str, field: str) -> str:
    value = json.dumps([owner, kind, field], separators=(",", ":")).encode()
    return "bpmn-2.0.2-reference-" + hashlib.sha256(value).hexdigest()[:20]


def _direct_sites(
    registry: BpmnNormativeXsdRegistry,
) -> tuple[tuple[ReferenceKind, XsdAttributeRule | XsdElementParticle], ...]:
    attributes = tuple(
        ("attribute", item)
        for item in registry.direct_attributes
        if _reference_value_kind(registry, item.type_qname) is not None
    )
    elements = tuple(
        ("child_element", item)
        for item in registry.direct_particles
        if _reference_value_kind(registry, item.declared_type_qname) is not None
    )
    return attributes + elements


@lru_cache(maxsize=1)
def reference_site_manifest() -> BpmnReferenceManifest:
    registry = normative_xsd_registry()
    if registry.bundle_sha256 != EXPECTED_SCHEMA_BUNDLE_SHA256:
        raise AssertionError(
            "Pinned BPMN schema bundle changed; reference rules require review: "
            f"{registry.bundle_sha256}"
        )
    if registry.inventory_sha256 != EXPECTED_XSD_INVENTORY_SHA256:
        raise AssertionError(
            "Pinned BPMN XSD inventory changed; reference rules require review: "
            f"{registry.inventory_sha256}"
        )

    discovered: dict[str, tuple[ReferenceKind, XsdAttributeRule | XsdElementParticle]] = {}
    for kind, declaration in _direct_sites(registry):
        field_qname = declaration.qname if kind == "attribute" else declaration.element_qname
        key = _source_key(declaration.owner_type_qname, kind, field_qname)
        if key in discovered:
            raise AssertionError(f"Duplicate QName/IDREF declaration site {key}")
        discovered[key] = kind, declaration

    missing = sorted(set(discovered) - set(_TARGET_SPECS))
    extra = sorted(set(_TARGET_SPECS) - set(discovered))
    if missing or extra:
        raise AssertionError(
            "BPMN QName/IDREF target-rule drift; "
            f"missing={missing!r}, extra={extra!r}"
        )

    sites: list[BpmnReferenceSite] = []
    for key in sorted(discovered):
        kind, declaration = discovered[key]
        field_qname = declaration.qname if kind == "attribute" else declaration.element_qname
        type_qname = declaration.type_qname if kind == "attribute" else declaration.declared_type_qname
        value_kind = _reference_value_kind(registry, type_qname)
        if value_kind is None:  # pragma: no cover - guarded by _direct_sites
            raise AssertionError(f"Reference site {key} lost its QName/IDREF type")
        spec = _TARGET_SPECS[key]
        resolution: ReferenceResolution = (
            "local_required"
            if value_kind in {"IDREF", "IDREFS"}
            else (
                "declaration_or_explicit_import"
                if spec.resolution == "declaration_or_explicit_import"
                else "local_or_explicit_import"
            )
        )
        target_rule = ReferenceTargetRule(
            resolution=resolution,
            allowed_type_qnames=spec.allowed_type_qnames,
            forbidden_type_qnames=spec.forbidden_type_qnames,
            allow_derived_types=spec.allow_derived_types,
            normative_target=spec.normative_target,
        )
        sites.append(BpmnReferenceSite(
            owner_type_qname=declaration.owner_type_qname,
            kind=kind,
            field_qname=field_qname,
            value_kind=value_kind,  # type: ignore[arg-type]
            target_rule=target_rule,
            source_schema=declaration.source_schema,
            source_line=declaration.source_line,
            evidence_id=_reference_evidence_id(
                declaration.owner_type_qname, kind, field_qname,
            ),
        ))

    payload = {
        "format_version": REFERENCE_MANIFEST_FORMAT_VERSION,
        "schema_bundle_sha256": registry.bundle_sha256,
        "xsd_inventory_sha256": registry.inventory_sha256,
        "sites": [asdict(item) for item in sites],
    }
    fingerprint = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    if fingerprint != EXPECTED_REFERENCE_MANIFEST_SHA256:
        raise AssertionError(
            "BPMN reference manifest changed without review: "
            f"expected {EXPECTED_REFERENCE_MANIFEST_SHA256}, got {fingerprint}"
        )
    return BpmnReferenceManifest(
        standard="BPMN 2.0.2",
        format_version=REFERENCE_MANIFEST_FORMAT_VERSION,
        schema_bundle_sha256=registry.bundle_sha256,
        xsd_inventory_sha256=registry.inventory_sha256,
        sites=tuple(sites),
        manifest_sha256=fingerprint,
    )


def _finding(
    code: str,
    message: str,
    *refs: str,
    data: dict[str, object] | None = None,
) -> BpmnValidationFinding:
    return BpmnValidationFinding(
        code=code,
        severity="error",
        message=message,
        element_refs=list(refs),
        suggested_fix="Use an in-document BPMN ID of the required type or add a complete BPMN import for an external QName.",
        data=data or {},
    )


def _type_is_assignable(
    registry: BpmnNormativeXsdRegistry,
    actual_type_qname: str | None,
    target_rule: ReferenceTargetRule,
) -> bool:
    allowed_type_qnames = target_rule.allowed_type_qnames
    if not allowed_type_qnames:
        return True
    if not target_rule.allow_derived_types:
        return actual_type_qname in allowed_type_qnames
    seen: set[str] = set()
    current = actual_type_qname
    while current and current not in seen:
        if current in target_rule.forbidden_type_qnames:
            return False
        if current in allowed_type_qnames:
            return True
        seen.add(current)
        definition = registry.types.get(current)
        current = definition.base_type_qname if definition is not None else None
    return False


def _expanded_lexical_qname(
    value: str,
    node: etree._Element,
) -> tuple[str | None, str | None, str | None]:
    """Return namespace/local/error for an XML Schema QName lexical value."""

    if value.count(":") > 1:
        return None, None, "contains more than one colon"
    if ":" in value:
        prefix, local_name = value.split(":", 1)
        if not _is_ncname(prefix) or not _is_ncname(local_name):
            return None, None, "is not a valid QName"
        namespace = node.nsmap.get(prefix)
        if namespace is None:
            return None, None, f"uses the unbound namespace prefix {prefix!r}"
        return str(namespace), local_name, None
    if not _is_ncname(value):
        return None, None, "is not a valid QName"
    return str(node.nsmap.get(None) or ""), value, None


@dataclass(frozen=True, slots=True)
class _TypedElement:
    node: etree._Element
    element_qname: str
    type_qname: str | None


@dataclass(frozen=True, slots=True)
class _ResolvedImportDocument:
    namespace: str
    location: str
    import_type: str
    root: etree._Element
    raw: bytes
    verified: bool
    typed_ids: Mapping[str, _TypedElement]
    declaration_names: frozenset[str]


def _import_document_kind(root: etree._Element) -> tuple[str | None, str | None]:
    """Return the normative BPMN importType and target namespace for a root."""

    if root.tag == clark(BPMN_MODEL_NS, "definitions"):
        return BPMN_MODEL_NS, str(root.get("targetNamespace") or "")
    if root.tag == clark(XSD_NS, "schema"):
        return XSD_NS, str(root.get("targetNamespace") or "")
    if root.tag == clark(WSDL_NS, "definitions"):
        return WSDL_NS, str(root.get("targetNamespace") or "")
    return None, None


def _import_declaration_names(root: etree._Element) -> frozenset[str]:
    """Index externally addressable declaration names without network access."""

    import_type, _ = _import_document_kind(root)
    if import_type == BPMN_MODEL_NS:
        return frozenset(
            identifier
            for element in root.iter()
            if isinstance(element.tag, str)
            and (identifier := element.get("id"))
        )
    if import_type == XSD_NS:
        # XML Schema permits only these named declarations as global schema
        # components.  Never treat an arbitrary direct child carrying a
        # ``name`` attribute as a declaration merely because the XML parses.
        global_declarations = {
            clark(XSD_NS, "attribute"),
            clark(XSD_NS, "attributeGroup"),
            clark(XSD_NS, "complexType"),
            clark(XSD_NS, "element"),
            clark(XSD_NS, "group"),
            clark(XSD_NS, "notation"),
            clark(XSD_NS, "simpleType"),
        }
        return frozenset(
            name
            for element in root
            if isinstance(element.tag, str)
            and element.tag in global_declarations
            and (name := element.get("name"))
        )
    return frozenset()


def _relative_catalog_location(owner_location: str, requested: str) -> str:
    """Resolve a schemaLocation without ever touching the host filesystem."""

    if urlsplit(owner_location).scheme:
        return urljoin(owner_location, requested)
    return str(PurePosixPath(owner_location).parent / requested)


def _matching_catalog_document(
    documents: Mapping[tuple[str, str], tuple[etree._Element, bytes, str]],
    *,
    owner_location: str,
    requested: str,
    namespace: str | None = None,
) -> tuple[str, etree._Element, bytes, str] | None:
    """Return one unambiguous catalog document for an XSD dependency."""

    candidate_locations = {requested, _relative_catalog_location(owner_location, requested)}
    matches = [
        (location, root, raw, import_type)
        for (candidate_namespace, location), (root, raw, import_type) in documents.items()
        if location in candidate_locations
        and (namespace is None or candidate_namespace == namespace)
    ]
    return matches[0] if len(matches) == 1 else None


def _compile_catalog_xsd(
    *,
    root: etree._Element,
    raw: bytes,
    namespace: str,
    location: str,
    documents: Mapping[tuple[str, str], tuple[etree._Element, bytes, str]],
) -> str | None:
    """Compile a supplied XML Schema against only supplied catalog bytes.

    ``no_network`` alone is insufficient because libxml2 may still read a
    ``file:`` schemaLocation.  Every explicit dependency is therefore first
    matched to a catalog entry, and the resolver serves bytes only from that
    in-memory map.
    """

    dependencies: dict[str, tuple[bytes, str]] = {}
    dependency_tags = {
        clark(XSD_NS, "import"),
        clark(XSD_NS, "include"),
        clark(XSD_NS, "redefine"),
        clark(XSD_NS, "override"),
    }
    pending = [(namespace, location, root)]
    scanned: set[tuple[str, str]] = set()
    while pending:
        owner_namespace, owner_location, owner_root = pending.pop()
        owner_key = (owner_namespace, owner_location)
        if owner_key in scanned:
            continue
        scanned.add(owner_key)
        for dependency in owner_root:
            if not isinstance(dependency.tag, str) or dependency.tag not in dependency_tags:
                continue
            requested = str(dependency.get("schemaLocation") or "")
            if not requested:
                # xsd:import may omit schemaLocation.  There is then
                # deliberately no external resource for an offline resolver.
                if dependency.tag == clark(XSD_NS, "import"):
                    continue
                return f"{split_clark(dependency.tag)[1]} requires schemaLocation"
            dependency_namespace = (
                str(dependency.get("namespace") or "")
                if dependency.tag == clark(XSD_NS, "import")
                else owner_namespace
            )
            match = _matching_catalog_document(
                documents,
                owner_location=owner_location,
                requested=requested,
                namespace=dependency_namespace,
            )
            if match is None:
                return (
                    f"schemaLocation {requested!r} does not identify one unambiguous "
                    "offline catalog document"
                )
            matched_location, matched_root, matched_raw, matched_type = match
            if matched_type != XSD_NS:
                return f"schemaLocation {requested!r} resolves to non-XSD content"
            authority = (matched_raw, matched_location)
            for alias in {
                requested,
                _relative_catalog_location(owner_location, requested),
            }:
                existing = dependencies.get(alias)
                if existing is not None and existing != authority:
                    return f"schemaLocation alias {alias!r} is ambiguous in the catalog"
                dependencies[alias] = authority
            pending.append((dependency_namespace, matched_location, matched_root))

    class OfflineCatalogResolver(etree.Resolver):
        def resolve(self, url, _public_id, context):
            requested_url = unquote(str(url))
            match = dependencies.get(requested_url)
            if match is None:
                path = unquote(urlsplit(requested_url).path)
                match = dependencies.get(path)
            if match is None:
                raise OSError(
                    f"XML Schema attempted to resolve non-catalog resource {requested_url!r}"
                )
            dependency_raw, dependency_location = match
            return self.resolve_string(
                dependency_raw,
                context,
                base_url=dependency_location,
            )

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
        huge_tree=False,
    )
    parser.resolvers.add(OfflineCatalogResolver())
    try:
        parsed = etree.fromstring(raw, parser=parser, base_url=location)
        etree.XMLSchema(etree.ElementTree(parsed))
    except (OSError, ValueError, etree.XMLSyntaxError, etree.XMLSchemaParseError) as error:
        return str(error)
    return None


def _typed_elements(
    root: etree._Element,
    registry: BpmnNormativeXsdRegistry,
) -> tuple[_TypedElement, ...]:
    root_type = registry.element_type(str(root.tag))
    values: list[_TypedElement] = []

    def visit(node: etree._Element, type_qname: str | None) -> None:
        xsi_type = node.get(clark(XSI_NS, "type"))
        if xsi_type:
            namespace, local_name, error = _expanded_lexical_qname(xsi_type.strip(), node)
            candidate = clark(namespace or "", local_name or "") if error is None else None
            if candidate in registry.types:
                type_qname = candidate
        values.append(_TypedElement(node=node, element_qname=str(node.tag), type_qname=type_qname))
        for child in node:
            if not isinstance(child.tag, str):
                continue
            resolved = registry.resolve_child(
                parent_type_qname=type_qname,
                child_element_qname=str(child.tag),
            )
            # A global declaration does not make that element legal in an
            # arbitrary parent context.  Falling back to its global type would
            # let an XSD-invalid child masquerade as a typed reference target.
            child_type = resolved.type_qname if resolved is not None else None
            visit(child, child_type)

    try:
        visit(root, root_type)
    finally:
        del visit
    return tuple(values)


def _resolved_import_catalog(
    entries: Sequence[Mapping[str, object]],
) -> tuple[
    dict[tuple[str, str], _ResolvedImportDocument],
    list[BpmnValidationFinding],
]:
    findings: list[BpmnValidationFinding] = []
    if len(entries) > MAX_IMPORT_DOCUMENTS:
        return {}, [_finding(
            "bpmn_import_catalog_too_many_documents",
            f"BPMN import catalogs are limited to {MAX_IMPORT_DOCUMENTS} documents.",
        )]
    total_bytes = 0
    parsed: dict[tuple[str, str], tuple[etree._Element, bytes, str]] = {}
    refs: dict[tuple[str, str], str] = {}
    for index, entry in enumerate(entries):
        namespace = entry.get("namespace")
        location = entry.get("location")
        xml = entry.get("xml")
        ref = f"import_catalog:{index}"
        if not all(isinstance(value, str) and value for value in (namespace, location, xml)):
            findings.append(_finding(
                "bpmn_import_catalog_entry_invalid",
                "Every import catalog entry requires non-empty namespace, location, and xml strings.",
                ref,
            ))
            continue
        raw = xml.encode()  # type: ignore[union-attr]
        total_bytes += len(raw)
        if total_bytes > MAX_IMPORT_TOTAL_BYTES:
            findings.append(_finding(
                "bpmn_import_catalog_too_large",
                f"BPMN import catalog content exceeds {MAX_IMPORT_TOTAL_BYTES} bytes.",
                ref,
            ))
            break
        key = (str(namespace), str(location))
        if key in parsed:
            findings.append(_finding(
                "bpmn_import_catalog_duplicate",
                f"Import catalog contains duplicate namespace/location {key!r}.",
                ref,
            ))
            continue
        try:
            # Parsers are stateful enough that a fresh hardened parser per
            # document is clearer than sharing resolver/error-log state.
            imported_root = etree.fromstring(raw, etree.XMLParser(
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                dtd_validation=False,
                recover=False,
                huge_tree=False,
            ))
        except (etree.XMLSyntaxError, ValueError) as error:
            findings.append(_finding(
                "bpmn_import_catalog_xml_invalid",
                f"Imported XML at {location!r} is not well formed: {error}.",
                ref,
            ))
            continue
        import_type, actual_namespace = _import_document_kind(imported_root)
        if import_type is None:
            findings.append(_finding(
                "bpmn_import_catalog_root_unsupported",
                "An import catalog document must be BPMN definitions, an XML Schema, or WSDL definitions.",
                ref,
            ))
            continue
        if actual_namespace != namespace:
            findings.append(_finding(
                "bpmn_import_catalog_namespace_mismatch",
                f"Catalog namespace {namespace!r} does not match imported targetNamespace {actual_namespace!r}.",
                ref,
            ))
            continue
        parsed[key] = (imported_root, raw, import_type)
        refs[key] = ref

    resolved: dict[tuple[str, str], _ResolvedImportDocument] = {}
    registry = normative_xsd_registry()
    for (namespace, location), (imported_root, raw, import_type) in parsed.items():
        ref = refs[(namespace, location)]
        verified = True
        if import_type == BPMN_MODEL_NS:
            from .xsd_validation import PINNED_OMG_BPMN_202_XSD_VALIDATOR

            xsd_findings = PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(raw)
            if any(item.severity == "error" for item in xsd_findings):
                details = "; ".join(item.message for item in xsd_findings[:3])
                findings.append(_finding(
                    "bpmn_import_normative_xsd_invalid",
                    f"Imported BPMN document {location!r} fails the pinned OMG BPMN 2.0.2 XSD: {details}",
                    ref,
                ))
                verified = False
        elif import_type == XSD_NS:
            schema_error = _compile_catalog_xsd(
                root=imported_root,
                raw=raw,
                namespace=namespace,
                location=location,
                documents=parsed,
            )
            if schema_error is not None:
                findings.append(_finding(
                    "bpmn_import_xsd_invalid",
                    f"Imported XML Schema {location!r} could not be compiled offline: {schema_error}",
                    ref,
                    f"import:{location}",
                ))
                verified = False
        elif import_type == WSDL_NS:
            # Well-formedness alone cannot establish which named children are
            # legal WSDL 1.1 declarations.  There is no checksum-pinned WSDL
            # schema in this repository, so WSDL stays non-authoritative.
            findings.append(_finding(
                "bpmn_import_wsdl_unverified",
                f"Imported WSDL document {location!r} cannot be verified because "
                "no pinned normative WSDL schema is available.",
                ref,
                f"import:{location}",
            ))
            verified = False
        typed_ids: dict[str, _TypedElement] = {}
        if verified and import_type == BPMN_MODEL_NS:
            for item in _typed_elements(imported_root, registry):
                identifier = item.node.get("id")
                if identifier and identifier not in typed_ids:
                    typed_ids[identifier] = item
        resolved[(namespace, location)] = _ResolvedImportDocument(
            namespace=str(namespace),
            location=str(location),
            import_type=import_type,
            root=imported_root,
            raw=raw,
            verified=verified,
            typed_ids=typed_ids,
            declaration_names=(
                _import_declaration_names(imported_root)
                if verified
                else frozenset()
            ),
        )
    return resolved, findings


def validate_bpmn_reference_integrity(
    xml: str | bytes,
    *,
    import_catalog: Sequence[Mapping[str, object]] | None = None,
    _catalog_override: Mapping[tuple[str, str], _ResolvedImportDocument] | None = None,
    _check_import_graph: bool = True,
    _validate_imported_documents: bool = True,
) -> tuple[BpmnValidationFinding, ...]:
    """Validate all schema-derived QName/IDREF sites in a BPMN document.

    The function is pure and offline.  It never dereferences an import
    location over the network.  External QName targets are accepted only when
    the declaration has the correct importType and the caller supplies the
    matching bounded catalog document so target existence/type can be proved.
    """

    manifest = reference_site_manifest()
    registry = normative_xsd_registry()
    raw = xml.encode() if isinstance(xml, str) else xml
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
        huge_tree=False,
    )
    try:
        root = etree.fromstring(raw, parser)
    except (etree.XMLSyntaxError, ValueError) as error:
        return (_finding(
            "bpmn_reference_xml_parse_error",
            f"BPMN reference validation could not parse the XML: {error}.",
        ),)

    if _catalog_override is None:
        catalog, catalog_findings = _resolved_import_catalog(tuple(import_catalog or ()))
    else:
        catalog, catalog_findings = dict(_catalog_override), []
    typed = _typed_elements(root, registry)
    by_node = {item.node: item for item in typed}
    ids: dict[str, _TypedElement] = {}
    findings: list[BpmnValidationFinding] = list(catalog_findings)
    id_counts = Counter(
        item.node.get("id")
        for item in typed
        if item.node.get("id")
    )
    for identifier, count in sorted(id_counts.items()):
        if count > 1:
            findings.append(_finding(
                "bpmn_reference_duplicate_id",
                f"BPMN ID {identifier!r} is declared {count} times.",
                f"xml:{identifier}",
            ))
    for item in typed:
        identifier = item.node.get("id")
        if identifier and identifier not in ids:
            ids[identifier] = item

    root_imports: dict[str, tuple[str, str]] = {}
    for item in root.iter(clark(BPMN_MODEL_NS, "import")):
        namespace = str(item.get("namespace") or "")
        location = str(item.get("location") or "")
        import_type = str(item.get("importType") or "")
        if not namespace or not location or not import_type:
            # The normative XSD also diagnoses this.  Keep the resolver from
            # accidentally treating an incomplete declaration as authority.
            continue
        existing = root_imports.get(namespace)
        if existing is not None and existing != (location, import_type):
            findings.append(_finding(
                "bpmn_import_namespace_ambiguous",
                f"Namespace {namespace!r} has more than one BPMN import declaration.",
                f"xml:{item.get('id') or 'import'}",
            ))
            continue
        root_imports[namespace] = (location, import_type)

    visited_imports: set[tuple[str, str]] = set()

    def validate_import_graph(owner: etree._Element, *, depth: int) -> None:
        for declaration in owner.iter(clark(BPMN_MODEL_NS, "import")):
            namespace = str(declaration.get("namespace") or "")
            location = str(declaration.get("location") or "")
            import_type = str(declaration.get("importType") or "")
            if not namespace or not location or not import_type:
                continue
            key = (namespace, location)
            if depth > MAX_IMPORT_DEPTH:
                findings.append(_finding(
                    "bpmn_import_depth_exceeded",
                    f"BPMN import graph exceeds the depth limit of {MAX_IMPORT_DEPTH}.",
                    f"import:{location}",
                ))
                continue
            document = catalog.get(key)
            if document is None:
                findings.append(_finding(
                    "bpmn_import_content_missing",
                    f"Import {location!r} for namespace {namespace!r} has no supplied offline catalog document.",
                    f"import:{location}",
                    data={"namespace": namespace, "location": location},
                ))
                continue
            if document.import_type != import_type:
                findings.append(_finding(
                    "bpmn_import_type_mismatch",
                    f"Import {location!r} declares importType {import_type!r}, but supplied content is {document.import_type!r}.",
                    f"import:{location}",
                    data={"namespace": namespace, "location": location},
                ))
                continue
            if not document.verified:
                # Catalog validation already emitted the normative failure.
                # Never recurse into or derive authority from invalid content.
                continue
            if key in visited_imports:
                continue
            visited_imports.add(key)
            if document.import_type == BPMN_MODEL_NS:
                validate_import_graph(document.root, depth=depth + 1)

    try:
        if _check_import_graph:
            validate_import_graph(root, depth=1)
    finally:
        del validate_import_graph
    target_namespace = str(root.get("targetNamespace") or "")
    internal_namespaces = {
        "",
        target_namespace,
        BPMN_MODEL_NS,
        BPMN_DI_NS,
        OMG_DI_NS,
        OMG_DC_NS,
    }
    site_by_identity = {item.identity: item for item in manifest.sites}

    def check_external_target(
        site: BpmnReferenceSite,
        *,
        namespace: str,
        local_name: str,
        lexical: str,
        field_ref: str,
    ) -> None:
        declaration = root_imports.get(namespace)
        if declaration is None:
            findings.append(_finding(
                "bpmn_external_reference_not_imported",
                f"External QName {lexical!r} is not backed by an explicit import for namespace {namespace!r}.",
                field_ref,
                data={"evidence_id": site.evidence_id, "namespace": namespace},
            ))
            return
        location, import_type = declaration
        if site.target_rule.allowed_type_qnames and import_type != BPMN_MODEL_NS:
            findings.append(_finding(
                "bpmn_external_import_type_invalid",
                f"External BPMN association {lexical!r} requires importType {BPMN_MODEL_NS!r}, not {import_type!r}.",
                field_ref,
                data={
                    "evidence_id": site.evidence_id,
                    "namespace": namespace,
                    "location": location,
                    "import_type": import_type,
                },
            ))
            return
        document = catalog.get((namespace, location))
        if (
            document is None
            or document.import_type != import_type
            or not document.verified
        ):
            findings.append(_finding(
                "bpmn_external_reference_unverified",
                f"External QName {lexical!r} cannot be verified without matching offline import content.",
                field_ref,
                data={
                    "evidence_id": site.evidence_id,
                    "namespace": namespace,
                    "location": location,
                },
            ))
            return
        if site.target_rule.allowed_type_qnames:
            target = document.typed_ids.get(local_name)
            if target is None:
                findings.append(_finding(
                    "bpmn_external_reference_unresolved",
                    f"External QName {lexical!r} is absent from imported BPMN document {location!r}.",
                    field_ref,
                    data={"evidence_id": site.evidence_id, "location": location},
                ))
                return
            if not _type_is_assignable(registry, target.type_qname, site.target_rule):
                actual = target.type_qname or target.element_qname
                findings.append(_finding(
                    "bpmn_reference_target_type",
                    f"External QName {lexical!r} resolves to {actual!r}, but {site.target_rule.normative_target} is required.",
                    field_ref,
                    f"import:{location}#{local_name}",
                    data={"evidence_id": site.evidence_id},
                ))
            return
        if local_name not in document.declaration_names:
            findings.append(_finding(
                "bpmn_external_reference_unresolved",
                f"External declaration {lexical!r} is absent from imported document {location!r}.",
                field_ref,
                data={"evidence_id": site.evidence_id, "location": location},
            ))

    def check_value(
        site: BpmnReferenceSite,
        lexical: str,
        source: _TypedElement,
        value_node: etree._Element,
    ) -> None:
        raw_values = lexical.split() if site.value_kind == "IDREFS" else [lexical.strip()]
        for value in raw_values:
            source_ref = f"xml:{source.node.get('id') or split_clark(source.element_qname)[1]}"
            field_ref = f"{source_ref}:{split_clark(site.field_qname)[1]}"
            if site.value_kind in {"IDREF", "IDREFS"}:
                if not _is_ncname(value):
                    findings.append(_finding(
                        "bpmn_reference_invalid_lexical",
                        f"{value!r} is not a valid XML IDREF.", field_ref,
                        data={"evidence_id": site.evidence_id},
                    ))
                    continue
                namespace, local_name, lexical_error = "", value, None
            else:
                namespace, local_name, lexical_error = _expanded_lexical_qname(value, value_node)
            if lexical_error is not None or local_name is None:
                code = (
                    "bpmn_reference_unbound_prefix"
                    if lexical_error and "unbound namespace prefix" in lexical_error
                    else "bpmn_reference_invalid_lexical"
                )
                findings.append(_finding(
                    code,
                    f"Reference {value!r} {lexical_error}.",
                    field_ref,
                    data={"evidence_id": site.evidence_id},
                ))
                continue

            # Local IDs are authoritative even when a conventional bpmn/tns
            # prefix is present.  The local part of a QName identifies the
            # BaseElement ID in BPMN's metamodel associations.
            target = ids.get(local_name)
            can_be_local = (
                site.value_kind in {"IDREF", "IDREFS"}
                or ":" not in value
                or namespace == target_namespace
            )
            if target is not None and can_be_local:
                if not _type_is_assignable(
                    registry,
                    target.type_qname,
                    site.target_rule,
                ):
                    actual = target.type_qname or target.element_qname
                    findings.append(_finding(
                        "bpmn_reference_target_type",
                        f"{value!r} resolves to {actual!r}, but {site.target_rule.normative_target} is required.",
                        field_ref,
                        f"xml:{local_name}",
                        data={"evidence_id": site.evidence_id},
                    ))
                return

            if target is not None and not can_be_local:
                if site.value_kind == "QName" and namespace not in internal_namespaces:
                    check_external_target(
                        site,
                        namespace=namespace or "",
                        local_name=local_name,
                        lexical=value,
                        field_ref=field_ref,
                    )
                    return
                findings.append(_finding(
                    "bpmn_reference_namespace_mismatch",
                    f"QName {value!r} uses namespace {namespace!r}, which cannot address the local BPMN ID {local_name!r}.",
                    field_ref,
                    f"xml:{local_name}",
                    data={"evidence_id": site.evidence_id, "namespace": namespace},
                ))
                return

            if site.target_rule.resolution == "declaration_or_explicit_import":
                declaration_qname = clark(namespace or "", local_name)
                if (
                    declaration_qname in registry.types
                    or declaration_qname in registry.simple_types
                    or declaration_qname in registry.elements
                    or namespace == XSD_NS
                ):
                    return

            if (
                site.value_kind == "QName"
                and namespace
                and namespace not in internal_namespaces
            ):
                check_external_target(
                    site,
                    namespace=namespace,
                    local_name=local_name,
                    lexical=value,
                    field_ref=field_ref,
                )
                return

            findings.append(_finding(
                "bpmn_reference_unresolved",
                f"Reference {value!r} does not resolve to an in-document {site.target_rule.normative_target}.",
                field_ref,
                f"xml:{local_name}",
                data={"evidence_id": site.evidence_id},
            ))

    for source in typed:
        if source.type_qname is None:
            continue
        for placement in registry.effective_attribute_placements(source.type_qname):
            rule = placement.rule
            if _reference_value_kind(registry, rule.type_qname) is None:
                continue
            value = source.node.get(rule.qname)
            if value is None:
                continue
            site = site_by_identity.get((rule.owner_type_qname, "attribute", rule.qname))
            if site is None:
                findings.append(_finding(
                    "bpmn_reference_context_unclassified",
                    f"No checksum-bound target rule exists for {_source_key(rule.owner_type_qname, 'attribute', rule.qname)}.",
                    f"xml:{source.node.get('id') or split_clark(source.element_qname)[1]}",
                ))
                continue
            check_value(site, value, source, source.node)

        for child in source.node:
            if not isinstance(child.tag, str):
                continue
            resolved = registry.resolve_child(
                parent_type_qname=source.type_qname,
                child_element_qname=str(child.tag),
            )
            if resolved is None or _reference_value_kind(registry, resolved.type_qname) is None:
                continue
            direct_owner = resolved.particle.owner_type_qname
            site = site_by_identity.get((direct_owner, "child_element", str(child.tag)))
            if site is None:
                findings.append(_finding(
                    "bpmn_reference_context_unclassified",
                    f"No checksum-bound target rule exists for {_source_key(direct_owner, 'child_element', str(child.tag))}.",
                    f"xml:{source.node.get('id') or split_clark(source.element_qname)[1]}",
                ))
                continue
            check_value(site, str(child.text or "").strip(), source, child)

    if _validate_imported_documents:
        validated_documents: set[tuple[str, str]] = set()

        def attribute_import_finding(
            finding: BpmnValidationFinding,
            location: str,
        ) -> BpmnValidationFinding:
            prefix = f"import:{location}#"
            refs = [
                prefix + ref.removeprefix("xml:")
                if ref.startswith("xml:")
                else ref
                for ref in finding.element_refs
            ]
            data = dict(finding.data)
            data.setdefault("import_location", location)
            return finding.model_copy(update={"element_refs": refs, "data": data})

        def validate_reachable_documents(
            owner: etree._Element,
            *,
            depth: int,
            ancestors: frozenset[tuple[str, str]],
        ) -> None:
            for declaration in owner.iter(clark(BPMN_MODEL_NS, "import")):
                namespace = str(declaration.get("namespace") or "")
                location = str(declaration.get("location") or "")
                import_type = str(declaration.get("importType") or "")
                if not namespace or not location or not import_type:
                    continue
                child_depth = depth + 1
                if child_depth > MAX_IMPORT_DEPTH:
                    continue
                key = (namespace, location)
                document = catalog.get(key)
                if (
                    document is None
                    or not document.verified
                    or document.import_type != import_type
                    or document.import_type != BPMN_MODEL_NS
                ):
                    continue
                # Imports may legally form a graph rather than a tree.  Each
                # verified BPMN document is checked once, while the ancestor
                # guard makes cycles finite and deterministic.
                if key in ancestors or key in validated_documents:
                    continue
                validated_documents.add(key)
                imported_findings = validate_bpmn_reference_integrity(
                    document.raw,
                    _catalog_override=catalog,
                    _check_import_graph=False,
                    _validate_imported_documents=False,
                )
                findings.extend(
                    attribute_import_finding(item, location)
                    for item in imported_findings
                )
                validate_reachable_documents(
                    document.root,
                    depth=child_depth,
                    ancestors=ancestors | {key},
                )

        try:
            validate_reachable_documents(root, depth=0, ancestors=frozenset())
        finally:
            del validate_reachable_documents

    return tuple(findings)


def reference_manifest_json() -> dict[str, object]:
    manifest = reference_site_manifest()
    return {
        "standard": manifest.standard,
        "format_version": manifest.format_version,
        "schema_bundle_sha256": manifest.schema_bundle_sha256,
        "xsd_inventory_sha256": manifest.xsd_inventory_sha256,
        "manifest_sha256": manifest.manifest_sha256,
        "counts": {
            "sites": len(manifest.sites),
            "attribute_sites": len(manifest.attribute_sites),
            "child_element_sites": len(manifest.child_element_sites),
        },
        "sites": [asdict(item) for item in manifest.sites],
    }
