from __future__ import annotations

import re
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

from .xml_names import validate_xml_ncname
from ..definition_platform import (
    PLATFORM_AGENT_ROLE_KIND,
    PLATFORM_BOUNDARY,
    PLATFORM_DEFINITION_KIND,
    PLATFORM_OPERATIONS_FAMILY,
    PLATFORM_ROLE_KIND,
)
from .normative_document import BpmnNormativeDocumentV1, NormativeKey


SemanticKey = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$",
    ),
]
XmlLocalName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(validate_xml_ncname),
]
BpmnNodeType = Literal[
    "bpmnStartEvent",
    "bpmnTask",
    "bpmnSubProcess",
    "bpmnCallActivity",
    "bpmnIntermediateEvent",
    "bpmnBoundaryEvent",
    "bpmnEndEvent",
    "bpmnGateway",
    "bpmnDataObject",
    "bpmnDataStore",
    "bpmnDataInput",
    "bpmnDataOutput",
    "bpmnAnnotation",
    "bpmnGroup",
]
BpmnTaskType = Literal[
    "task",
    "userTask",
    "serviceTask",
    "manualTask",
    "scriptTask",
    "businessRuleTask",
    "sendTask",
    "receiveTask",
]
BpmnGatewayType = Literal["exclusive", "parallel", "inclusive", "event_based", "complex"]
BpmnEventDefinition = Literal[
    "none",
    "message",
    "timer",
    "signal",
    "error",
    "conditional",
    "escalation",
    "compensation",
    "terminate",
    "cancel",
    "link",
    "multiple",
    "parallel_multiple",
]
BpmnConcreteEventDefinition = Literal[
    "message",
    "timer",
    "signal",
    "error",
    "conditional",
    "escalation",
    "compensation",
    "terminate",
    "cancel",
    "link",
]
BpmnEventBehavior = Literal["catch", "throw"]
BpmnFlowKind = Literal["sequence", "message", "association", "data_input", "data_output"]
BpmnAssociationDirection = Literal["none", "one", "both"]
BpmnLoopCharacteristic = Literal["none", "standard", "multi_instance_parallel", "multi_instance_sequential"]
BpmnPort = Literal["top", "right", "bottom", "left"]
BpmnAnchorOffset = Literal[0.25, 0.5, 0.75]
BpmnValidationPhase = Literal["pre_apply", "post_apply", "xml_di"]
BpmnValidationSeverity = Literal["error", "warning", "info"]


class BpmnModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


_PROHIBITED_AGENT_ACTION_TOKENS = {
    "approve", "approval", "post", "pay", "sign", "signature",
}


def _action_authority_tokens(action_key: str) -> set[str]:
    """Split stable action keys across punctuation, underscores and camel case."""
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", action_key)
    return set(re.findall(r"[a-z0-9]+", separated.casefold()))


def _reject_prohibited_agent_actions(permitted_action_keys: list[str]) -> None:
    for action_key in permitted_action_keys:
        if _action_authority_tokens(action_key) & _PROHIBITED_AGENT_ACTION_TOKENS:
            raise ValueError("An agent cannot approve, post, pay or sign")


class BpmnPoint(BpmnModel):
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)


class BpmnDiagramShapeSpec(BpmnModel):
    key: SemanticKey
    shape_kind: Literal["canvas_root", "element", "participant"] = "element"
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    width: float = Field(gt=0, le=100_000)
    height: float = Field(gt=0, le=100_000)
    parent_key: SemanticKey | None = None
    lane_key: SemanticKey | None = None
    pool_key: SemanticKey | None = None


class BpmnDiagramEdgeSpec(BpmnModel):
    key: SemanticKey
    edge_kind: Literal["flow", "conversation_link"] = "flow"
    source_port: BpmnPort
    target_port: BpmnPort
    source_offset: BpmnAnchorOffset = 0.5
    target_offset: BpmnAnchorOffset = 0.5
    source_point: BpmnPoint | None = None
    target_point: BpmnPoint | None = None
    waypoints: list[BpmnPoint] = Field(default_factory=list, max_length=100)
    routing: Literal["smoothstep", "curved", "straight"] = "smoothstep"


class BpmnDiagramXmlIdBinding(BpmnModel):
    category: Literal["shape", "edge"]
    key: SemanticKey
    xml_id: XmlLocalName


class BpmnDiagramSpec(BpmnModel):
    diagram_element_id: XmlLocalName | None = None
    plane_element_id: XmlLocalName | None = None
    xml_id_bindings: list[BpmnDiagramXmlIdBinding] = Field(default_factory=list, max_length=2_000)
    shapes: list[BpmnDiagramShapeSpec] = Field(default_factory=list, max_length=1_000)
    edges: list[BpmnDiagramEdgeSpec] = Field(default_factory=list, max_length=1_000)

    @model_validator(mode="after")
    def diagram_identities_are_unique(self):
        shape_ids = [(item.shape_kind, item.key) for item in self.shapes]
        edge_ids = [(item.edge_kind, item.key) for item in self.edges]
        if len(shape_ids) != len(set(shape_ids)):
            raise ValueError("Diagram shapes must have unique (shape_kind, key) identities")
        if len(edge_ids) != len(set(edge_ids)):
            raise ValueError("Diagram edges must have unique (edge_kind, key) identities")
        binding_anchors = [(item.category, item.key) for item in self.xml_id_bindings]
        if len(binding_anchors) != len(set(binding_anchors)):
            raise ValueError("Diagram XML ID bindings must have unique (category, key) anchors")
        if len({item.xml_id for item in self.xml_id_bindings}) != len(self.xml_id_bindings):
            raise ValueError("Diagram XML ID bindings must have globally unique XML IDs")
        shape_keys = {item.key for item in self.shapes}
        edge_keys = {item.key for item in self.edges}
        for binding in self.xml_id_bindings:
            targets = shape_keys if binding.category == "shape" else edge_keys
            if binding.key not in targets:
                raise ValueError(
                    f"Diagram XML ID binding {binding.category}:{binding.key} has no target"
                )
        return self


class BpmnProcessCatalogueBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    source_id: UUID
    identity_id: UUID
    revision_id: UUID
    semantic_key: str = Field(min_length=1, max_length=600)
    source_version: str = Field(min_length=1, max_length=100)
    semantic_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    digest_contract_version: int = Field(ge=1)
    catalogue_key: SemanticKey
    service_key: SemanticKey
    process_definition_key: str | None = Field(default=None, max_length=200)
    process_definition_version: str | None = Field(default=None, max_length=100)
    process_definition_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnProcessSpec(BpmnModel):
    key: SemanticKey = "process"
    name: str = Field(min_length=1, max_length=200)
    # ``key`` and ``name`` identify the canvas root.  A white-box Participant
    # deliberately supplies that root identity and label, while its referenced
    # BPMN Process remains a distinct XML element.  These optional fields keep
    # both XML identities authoritative without changing older native payloads
    # that rely on generated IDs and the canvas-root name.
    process_element_id: XmlLocalName | None = None
    process_element_name: str | None = Field(default=None, min_length=1, max_length=200)
    primary_participant_id: XmlLocalName | None = None
    primary_participant_name: str | None = Field(default=None, min_length=1, max_length=200)
    participant_binding: "BpmnParticipantBindingV1 | None" = None
    view_binding: "BpmnProcessViewBindingV1 | None" = None
    catalogue_binding: BpmnProcessCatalogueBindingV1 | None = None
    # BPMN 2.0.2 tProcess.isExecutable is optional and has no XSD default.
    # None therefore means "attribute omitted"; False remains distinct from
    # omission so standard XML can round-trip all three semantic states.
    is_executable: StrictBool | None = None
    x: float = Field(default=120, ge=-10_000_000, le=10_000_000)
    y: float = Field(default=120, ge=-10_000_000, le=10_000_000)
    minimum_width: float = Field(default=900, ge=360, le=100_000)
    minimum_height: float = Field(default=480, ge=240, le=100_000)


class BpmnPoolSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(min_length=1, max_length=200)
    order: int = Field(default=0, ge=0, le=10_000)
    black_box: bool = False
    participant_binding: "BpmnParticipantBindingV1 | None" = None


class BpmnLaneActorSourceReference(BpmnModel):
    kind: Literal["linked_record", "package", "manual", PLATFORM_DEFINITION_KIND]
    locator: str | None = Field(default=None, min_length=1, max_length=1_000)
    digest: str | None = Field(
        default=None,
        pattern=r"^sha256:[0-9a-f]{64}$",
    )
    source_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    identity_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    revision_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    model_object_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    semantic_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=600,
        exclude_if=lambda value: value is None,
    )
    source_version: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        exclude_if=lambda value: value is None,
    )
    digest_contract_version: int | None = Field(
        default=None,
        ge=1,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def platform_reference_is_exact(self):
        if self.kind == PLATFORM_DEFINITION_KIND and any(value is None for value in (
            self.source_id,
            self.identity_id,
            self.revision_id,
            self.semantic_key,
            self.source_version,
            self.digest_contract_version,
            self.digest,
        )):
            raise ValueError("A definition-library reference requires its exact source identity, revision and digest")
        return self


class BpmnProcessViewBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    view_kind: Literal["business_responsibility", "execution_detail"]
    lane_basis: Literal["business_responsibility", "execution_actor"]

    @model_validator(mode="after")
    def view_and_lane_basis_match(self):
        expected = {
            "business_responsibility": "business_responsibility",
            "execution_detail": "execution_actor",
        }
        if self.lane_basis != expected[self.view_kind]:
            raise ValueError("The process view kind and lane basis must describe the same view")
        return self


class BpmnLaneRoleReleaseReference(BpmnModel):
    release_key: SemanticKey
    version: int = Field(ge=1)
    content_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnLaneBusinessRoleReference(BpmnModel):
    role_key: SemanticKey
    role_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200)
    kind: Literal[
        PLATFORM_ROLE_KIND,
        PLATFORM_AGENT_ROLE_KIND,
        "msp",
        "msp_agent",
        "client",
        "client_agent",
        "third_party",
        "third_party_agent",
    ] | None = None


class BpmnLaneApplicationRoleBinding(BpmnModel):
    application_key: SemanticKey
    application_version_reference: str = Field(min_length=1, max_length=200)
    role_key: SemanticKey
    name: str = Field(min_length=1, max_length=200)
    usage_kind: Literal["required", "supporting"]
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    display_order: int = Field(ge=0, le=10_000)
    source_reference: BpmnLaneActorSourceReference | None = None


class BpmnLaneSecondaryResponsibility(BpmnModel):
    role_key: SemanticKey
    role_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200)
    responsibility_kind: Literal["approver", "consulted", "informed"]
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    display_order: int = Field(ge=0, le=10_000)


class BpmnLaneNonHumanActor(BpmnModel):
    actor_key: SemanticKey
    name: str = Field(min_length=1, max_length=200)


class BpmnPartyReferenceV1(BpmnModel):
    party_key: SemanticKey
    party_version_reference: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)


PLATFORM_PARTICIPANT_FAMILIES = frozenset({"client_organisation", "managed_service_provider", PLATFORM_OPERATIONS_FAMILY})


class BpmnParticipantBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    participant_family: Literal[
        "client_organisation",
        "managed_service_provider",
        PLATFORM_OPERATIONS_FAMILY,
        "supplier",
        "bank",
        "external_party",
        "other",
    ]
    participant_classification: Literal[PLATFORM_BOUNDARY, "external"]
    party_reference: BpmnPartyReferenceV1 | None = None
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    source_reference: BpmnLaneActorSourceReference | None = None

    @model_validator(mode="after")
    def verification_requires_evidence(self):
        if self.mapping_state == "verified" and (
            self.source_reference is None or not self.source_reference.digest
        ):
            raise ValueError("A verified participant binding requires source evidence")
        if self.participant_classification == "external" and self.participant_family in PLATFORM_PARTICIPANT_FAMILIES:
            raise ValueError("An external participant cannot claim a platform participant family")
        if self.participant_classification == PLATFORM_BOUNDARY and self.participant_family in {
            "supplier", "bank", "external_party"
        }:
            raise ValueError("An external participant family cannot claim a platform boundary")
        return self


class BpmnLaneParticipantAffiliationV1(BpmnModel):
    participant_key: SemanticKey
    participant_family: str = Field(min_length=1, max_length=120)
    party_reference: BpmnPartyReferenceV1 | None = None


class BpmnLaneActorBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    actor_kind: Literal["human", "system", "agent", "external"]
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    source_reference: BpmnLaneActorSourceReference | None = None
    role_release: BpmnLaneRoleReleaseReference | None = None
    primary_business_role: BpmnLaneBusinessRoleReference | None = None
    supported_business_role_key: SemanticKey | None = None
    application_roles: list[BpmnLaneApplicationRoleBinding] = Field(
        default_factory=list,
        max_length=100,
    )
    secondary_responsibilities: list[BpmnLaneSecondaryResponsibility] = Field(
        default_factory=list,
        max_length=100,
    )
    non_human_actor: BpmnLaneNonHumanActor | None = None
    participant_affiliation: BpmnLaneParticipantAffiliationV1 | None = None

    @model_validator(mode="after")
    def actor_shape_and_verification_are_consistent(self):
        if self.actor_kind == "human":
            if self.role_release is None or self.primary_business_role is None:
                raise ValueError("A human lane actor requires a role release and primary business role")
            if self.non_human_actor is not None:
                raise ValueError("A human lane actor cannot declare a non-human actor")
            if self.supported_business_role_key is not None:
                raise ValueError("A human lane actor cannot declare a supported business role")
        elif self.actor_kind == "agent":
            if self.non_human_actor is None:
                raise ValueError("An agent lane actor requires an agent capability reference")
            if self.role_release is None or self.primary_business_role is None:
                raise ValueError("An agent lane actor requires a role release and AI business role")
            if (
                self.primary_business_role.kind is None
                or not self.primary_business_role.kind.endswith("_agent")
            ):
                raise ValueError("An agent lane business role must have an agent role kind")
            if self.supported_business_role_key is None:
                raise ValueError("An agent lane actor requires its accountable supported business role")
        else:
            if self.non_human_actor is None:
                raise ValueError("A non-human lane actor requires a non-human actor reference")
            if self.role_release is not None or self.primary_business_role is not None:
                raise ValueError("A non-human lane actor cannot declare a business role release")
            if self.supported_business_role_key is not None:
                raise ValueError("A non-human lane actor cannot declare a supported business role")
            if self.application_roles or self.secondary_responsibilities:
                raise ValueError("A non-human lane actor cannot declare human role responsibilities")

        application_identities = [
            (item.application_key, item.role_key) for item in self.application_roles
        ]
        if len(application_identities) != len(set(application_identities)):
            raise ValueError("Application role bindings must be unique within a lane")
        application_orders = [item.display_order for item in self.application_roles]
        if len(application_orders) != len(set(application_orders)):
            raise ValueError("Application role display orders must be unique within a lane")

        secondary_identities = [
            (item.role_key, item.responsibility_kind)
            for item in self.secondary_responsibilities
        ]
        if len(secondary_identities) != len(set(secondary_identities)):
            raise ValueError("Secondary responsibilities must be unique within a lane")
        secondary_orders = [item.display_order for item in self.secondary_responsibilities]
        if len(secondary_orders) != len(set(secondary_orders)):
            raise ValueError("Secondary responsibility display orders must be unique within a lane")

        if self.source_reference is not None and self.source_reference.kind == "manual" and self.mapping_state == "verified":
            raise ValueError("A manually entered lane actor cannot be verified")
        if self.mapping_state == "verified":
            if self.source_reference is None or not self.source_reference.digest:
                raise ValueError("A verified lane actor requires a source reference and digest")
            child_states = [
                *(item.mapping_state for item in self.application_roles),
                *(item.mapping_state for item in self.secondary_responsibilities),
            ]
            if any(state != "verified" for state in child_states):
                raise ValueError("A verified lane actor can contain only verified child mappings")
        return self


class BpmnLaneSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(min_length=1, max_length=200)
    pool_key: SemanticKey | None = None
    parent_lane_key: SemanticKey | None = None
    owner_subprocess_key: SemanticKey | None = None
    role: str | None = Field(default=None, min_length=1, max_length=160)
    actor_binding: BpmnLaneActorBindingV1 | None = None
    order: int = Field(default=0, ge=0, le=10_000)
    inferred: bool = False

    @model_validator(mode="after")
    def lane_cannot_parent_itself(self):
        if self.parent_lane_key == self.key:
            raise ValueError("A lane cannot be its own parent")
        if self.owner_subprocess_key == self.key:
            raise ValueError("A lane cannot be owned by itself")
        if self.parent_lane_key and self.owner_subprocess_key:
            raise ValueError("Only a top-level lane may declare owner_subprocess_key")
        return self


class BpmnRoleLaneDefault(BpmnModel):
    role: str = Field(min_length=1, max_length=160)
    lane_key: SemanticKey
    lane_name: str = Field(min_length=1, max_length=200)
    pool_key: SemanticKey | None = None
    parent_lane_key: SemanticKey | None = None
    owner_subprocess_key: SemanticKey | None = None
    order: int = Field(default=0, ge=0, le=10_000)


class BpmnLaneInference(BpmnModel):
    """Policy used when authors supply role ownership instead of explicit lanes."""

    enabled: bool = True
    defaults: list[BpmnRoleLaneDefault] = Field(default_factory=list, max_length=100)
    fallback_lane_key: SemanticKey = "process-owner"
    fallback_lane_name: str = Field(default="Process owner", min_length=1, max_length=200)
    include_fallback_for_unassigned: bool = True
    key_prefix: SemanticKey = "role"

    @model_validator(mode="after")
    def unique_role_defaults(self):
        roles: set[tuple[str | None, str | None, str]] = set()
        lane_keys: set[str] = set()
        for item in self.defaults:
            role_key = (item.pool_key, item.owner_subprocess_key, item.role.casefold())
            if role_key in roles:
                raise ValueError("Lane inference defaults must not repeat a role within one participant")
            if item.lane_key in lane_keys:
                raise ValueError("Lane inference defaults must use unique lane keys")
            roles.add(role_key)
            lane_keys.add(item.lane_key)
        return self


class BpmnEventDefinitionSpec(BpmnModel):
    """One concrete definition child used by Multiple Event notation."""

    definition: BpmnConcreteEventDefinition
    reference: SemanticKey | None = None
    expression: str | None = Field(default=None, min_length=1, max_length=10_000)
    timer_expression_type: Literal["timeDate", "timeDuration", "timeCycle"] = "timeDuration"

    @model_validator(mode="after")
    def metadata_matches_definition(self):
        if self.expression is not None and self.definition not in {"timer", "conditional"}:
            raise ValueError("expression is only valid for timer or conditional event definitions")
        if self.definition == "conditional" and not self.expression:
            raise ValueError("conditional event definitions require expression")
        return self


class BpmnApplicationComponentReferenceV1(BpmnModel):
    application_component_key: SemanticKey
    application_component_version_reference: str = Field(min_length=1, max_length=200)
    component_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnRegisteredActionReferenceV1(BpmnModel):
    action_key: SemanticKey
    action_version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    action_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnActivityExecutionBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    execution_location: Literal["platform", "msp", "client_cell", "external"]
    application_component: BpmnApplicationComponentReferenceV1
    registered_action: BpmnRegisteredActionReferenceV1
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    source_reference: BpmnLaneActorSourceReference | None = None

    @model_validator(mode="after")
    def verification_requires_evidence(self):
        if self.mapping_state == "verified" and (
            self.source_reference is None or not self.source_reference.digest
        ):
            raise ValueError("A verified activity execution binding requires source evidence")
        return self


class BpmnAgentDefinitionReferenceV1(BpmnModel):
    agent_key: SemanticKey
    name: str = Field(min_length=1, max_length=200)
    version: int | None = Field(default=None, ge=1)
    digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnAccountableBusinessRoleReferenceV1(BpmnModel):
    role_key: SemanticKey
    role_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200)


class BpmnAgentBusinessRoleAssumptionV1(BpmnModel):
    mode: Literal["delegated-assistance"] = "delegated-assistance"
    may_act_as_role: Literal[False] = False
    authority_inherited_from_role: Literal[False] = False


class BpmnAgentApplicationRoleReferenceV1(BpmnModel):
    role_key: SemanticKey
    name: str = Field(min_length=1, max_length=200)
    role_version: int = Field(ge=1)
    release_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnAgentActivityBindingV1(BpmnModel):
    schema_version: Literal[1] = 1
    executor_kind: Literal["agent"] = "agent"
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    agent_definition: BpmnAgentDefinitionReferenceV1
    accountable_business_role: BpmnAccountableBusinessRoleReferenceV1
    business_role_relationship: Literal["assists"] = "assists"
    business_role_assumption: BpmnAgentBusinessRoleAssumptionV1
    application_role: BpmnAgentApplicationRoleReferenceV1 | None = None
    agent_classification: Literal["deterministic", "non-deterministic"]
    authority_level: Literal["R0", "R1", "R2"]
    permitted_action_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    permitted_tool_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    human_review_activity_id: SemanticKey
    manual_takeover_activity_id: SemanticKey
    failure_boundary_event_id: SemanticKey
    input_references: list[SemanticKey] = Field(min_length=1, max_length=100)
    citation_classes: list[SemanticKey] = Field(min_length=1, max_length=100)
    output_reference: SemanticKey
    evidence_required: Literal[True] = True
    unresolved_reasons: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def verification_requires_exact_references(self):
        if self.mapping_state == "verified":
            if (
                self.agent_definition.version is None
                or self.agent_definition.digest is None
                or self.application_role is None
                or not self.permitted_action_keys
                or self.unresolved_reasons
            ):
                raise ValueError(
                    "A verified agent activity requires exact agent, application-role and action references"
                )
        elif not self.unresolved_reasons:
            raise ValueError("An unverified agent activity must record unresolved reasons")
        _reject_prohibited_agent_actions(self.permitted_action_keys)
        return self


class BpmnAgentCapabilityReferenceV2(BpmnModel):
    capability_key: SemanticKey
    name: str = Field(min_length=1, max_length=200)


class BpmnAgentReleaseReferenceV2(BpmnModel):
    agent_key: SemanticKey
    version: int = Field(ge=1)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnAgentReleaseContractV2(BpmnModel):
    key: SemanticKey
    version: str = Field(min_length=1, max_length=100)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class BpmnAgentToolPolicyV2(BpmnModel):
    mode: Literal["unresolved", "bounded", "no-tools"]
    tool_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)


class BpmnAgentActivityBindingV2(BpmnModel):
    schema_version: Literal[2] = 2
    participation_mode: Literal[
        "inline_assistant", "delegated_executor", "agentic_subprocess"
    ]
    executor_kind: Literal["human", "agent"]
    mapping_state: Literal["draft", "verified", "needs_review", "retired"]
    agent_capability: BpmnAgentCapabilityReferenceV2
    agent_release: BpmnAgentReleaseReferenceV2 | None = None
    accountable_business_role: BpmnAccountableBusinessRoleReferenceV1
    business_role_relationship: Literal["assists"] = "assists"
    business_role_assumption: BpmnAgentBusinessRoleAssumptionV1
    application_role: BpmnAgentApplicationRoleReferenceV1 | None = None
    agent_classification: Literal["deterministic", "non-deterministic"]
    authority_level: Literal["R0", "R1", "R2"]
    permitted_action_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    permitted_tool_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    human_review_activity_id: SemanticKey
    manual_takeover_activity_id: SemanticKey
    failure_boundary_event_id: SemanticKey
    input_references: list[SemanticKey] = Field(min_length=1, max_length=100)
    citation_classes: list[SemanticKey] = Field(min_length=1, max_length=100)
    output_reference: SemanticKey
    input_definition_releases: list[BpmnAgentReleaseContractV2] = Field(
        default_factory=list,
        max_length=100,
    )
    output_contract: BpmnAgentReleaseContractV2 | None = None
    evaluation_release: BpmnAgentReleaseContractV2 | None = None
    tool_policy: BpmnAgentToolPolicyV2 = Field(
        default_factory=lambda: BpmnAgentToolPolicyV2(
            mode="unresolved",
            tool_keys=[],
        )
    )
    takeover_procedure: BpmnAgentReleaseContractV2 | None = None
    evidence_required: Literal[True] = True
    unresolved_reasons: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def participation_and_verification_are_consistent(self):
        expected_executor = (
            "human" if self.participation_mode == "inline_assistant" else "agent"
        )
        if self.executor_kind != expected_executor:
            raise ValueError("The executor kind must match the AI participation mode")
        if self.mapping_state == "verified":
            if (
                self.agent_release is None
                or self.application_role is None
                or not self.permitted_action_keys
                or not self.input_definition_releases
                or self.output_contract is None
                or self.evaluation_release is None
                or self.takeover_procedure is None
                or self.tool_policy.mode not in {"bounded", "no-tools"}
                or self.unresolved_reasons
            ):
                raise ValueError(
                    "A verified agent activity requires exact agent, application-role, action, input, output, evaluation, tool-policy and takeover references"
                )
        elif not self.unresolved_reasons:
            raise ValueError("An unverified agent activity must record unresolved reasons")

        if self.executor_kind == "agent":
            _reject_prohibited_agent_actions(self.permitted_action_keys)
        if (
            self.tool_policy.mode == "bounded"
            and self.tool_policy.tool_keys != self.permitted_tool_keys
        ):
            raise ValueError(
                "A bounded agent tool policy must match the permitted tool keys"
            )
        if self.tool_policy.mode == "no-tools" and self.permitted_tool_keys:
            raise ValueError("A no-tools agent policy cannot permit tools")
        return self


class BpmnAgentActivityBindingV3(BpmnModel):
    """Classification metadata authored by the BPMN editor."""

    schema_version: Literal[3] = 3
    agent_classification: Literal["deterministic", "non-deterministic"]


BpmnAgentActivityBinding = Annotated[
    BpmnAgentActivityBindingV1 | BpmnAgentActivityBindingV2 | BpmnAgentActivityBindingV3,
    Field(discriminator="schema_version"),
]


class BpmnNodeSpec(BpmnModel):
    key: SemanticKey
    node_type: BpmnNodeType
    name: str = Field(max_length=300)
    lane_key: SemanticKey | None = None
    pool_key: SemanticKey | None = None
    role: str | None = Field(default=None, min_length=1, max_length=160)
    task_type: BpmnTaskType | None = None
    gateway_type: BpmnGatewayType | None = None
    event_definition: BpmnEventDefinition | None = None
    event_definitions: list[BpmnEventDefinitionSpec] = Field(default_factory=list, max_length=8)
    event_behavior: BpmnEventBehavior | None = None
    event_reference: SemanticKey | None = None
    event_expression: str | None = Field(default=None, min_length=1, max_length=10_000)
    timer_expression_type: Literal["timeDate", "timeDuration", "timeCycle"] = "timeDuration"
    parent_subprocess_key: SemanticKey | None = None
    # Activity-owned DataInput/DataOutput are genuine ItemAwareElements and
    # may have their own BPMNShape.  Their semantic XML owner is the Activity's
    # ioSpecification, while their canvas parent remains the Activity's visual
    # Process/SubProcess/Lane scope rather than the Activity rectangle itself.
    io_owner_key: SemanticKey | None = None
    attached_to_key: SemanticKey | None = None
    cancel_activity: bool = True
    called_element: str | None = Field(default=None, min_length=1, max_length=300)
    loop_characteristic: BpmnLoopCharacteristic = "none"
    is_for_compensation: bool = False
    is_ad_hoc: bool = False
    is_transaction: bool = False
    triggered_by_event: StrictBool | None = None
    data_state: str | None = Field(default=None, min_length=1, max_length=200)
    collection: bool = False
    capacity: int | None = Field(default=None, ge=0, le=2_147_483_647)
    category_value: str | None = Field(default=None, min_length=1, max_length=300)
    rank: int | None = Field(default=None, ge=0, le=1_000)
    execution_binding: BpmnActivityExecutionBindingV1 | None = None
    agent_binding: BpmnAgentActivityBinding | None = None

    @model_validator(mode="after")
    def subtype_matches_node(self):
        if not self.name and self.node_type != "bpmnAnnotation":
            raise ValueError("Only bpmnAnnotation may have an empty name")
        if self.node_type == "bpmnTask":
            self.task_type = self.task_type or "task"
        elif self.task_type is not None:
            raise ValueError("task_type is only valid for bpmnTask")
        if self.node_type == "bpmnGateway":
            self.gateway_type = self.gateway_type or "exclusive"
        elif self.gateway_type is not None:
            raise ValueError("gateway_type is only valid for bpmnGateway")
        event_types = {"bpmnStartEvent", "bpmnIntermediateEvent", "bpmnBoundaryEvent", "bpmnEndEvent"}
        if self.node_type not in event_types and self.event_definition is not None:
            raise ValueError("event_definition is only valid for BPMN events")
        if self.node_type not in event_types and self.event_definitions:
            raise ValueError("event_definitions is only valid for BPMN events")
        if self.node_type not in event_types and self.event_behavior is not None:
            raise ValueError("event_behavior is only valid for BPMN events")
        if self.node_type not in event_types and self.event_expression is not None:
            raise ValueError("event_expression is only valid for BPMN events")
        if self.node_type == "bpmnStartEvent":
            self.event_behavior = self.event_behavior or "catch"
            if self.event_behavior != "catch":
                raise ValueError("bpmnStartEvent behavior must be catch")
        if self.node_type == "bpmnEndEvent":
            self.event_behavior = self.event_behavior or "throw"
            if self.event_behavior != "throw":
                raise ValueError("bpmnEndEvent behavior must be throw")
        if self.node_type == "bpmnIntermediateEvent":
            self.event_behavior = self.event_behavior or "catch"
        if self.node_type == "bpmnBoundaryEvent":
            self.event_behavior = "catch"
            if not self.attached_to_key:
                raise ValueError("bpmnBoundaryEvent requires attached_to_key")
        elif self.attached_to_key is not None:
            raise ValueError("attached_to_key is only valid for bpmnBoundaryEvent")
        if self.event_definition in {"multiple", "parallel_multiple"}:
            if len(self.event_definitions) < 2:
                raise ValueError("Multiple Events require at least two concrete event_definitions")
            if self.event_reference is not None or self.event_expression is not None:
                raise ValueError("Multiple Events keep reference/expression on each event_definitions item")
            if self.event_definition == "parallel_multiple" and self.event_behavior != "catch":
                raise ValueError("parallel_multiple is only valid for catching events")
        elif self.event_definitions:
            raise ValueError("event_definitions is only valid when event_definition is multiple or parallel_multiple")
        # BPMN 2.0.2 makes tCallActivity@calledElement optional.  Preserve an
        # omitted reference as None; never invent a callable target merely to
        # satisfy the native projection.
        if self.node_type != "bpmnCallActivity" and self.called_element is not None:
            raise ValueError("called_element is only valid for bpmnCallActivity")
        if self.is_ad_hoc and self.node_type != "bpmnSubProcess":
            raise ValueError("is_ad_hoc is only valid for bpmnSubProcess")
        if self.is_transaction and self.node_type != "bpmnSubProcess":
            raise ValueError("is_transaction is only valid for bpmnSubProcess")
        if self.is_ad_hoc and self.is_transaction:
            raise ValueError("A bpmnSubProcess cannot be both ad hoc and a transaction")
        if self.triggered_by_event is not None and self.node_type != "bpmnSubProcess":
            raise ValueError("triggered_by_event is only valid for bpmnSubProcess")
        if self.parent_subprocess_key == self.key:
            raise ValueError("A BPMN element cannot contain itself")
        if self.io_owner_key == self.key:
            raise ValueError("An owner-scoped IO item cannot own itself")
        if self.io_owner_key is not None and self.node_type not in {
            "bpmnDataInput", "bpmnDataOutput",
        }:
            raise ValueError(
                "io_owner_key is only valid for owner-scoped DataInput/DataOutput"
            )
        activity_types = {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}
        if self.execution_binding is not None and self.node_type not in activity_types:
            raise ValueError("execution_binding is only valid for BPMN activities")
        if self.agent_binding is not None and self.node_type not in activity_types:
            raise ValueError("agent_binding is only valid for BPMN activities")
        if isinstance(self.agent_binding, BpmnAgentActivityBindingV2):
            if (
                self.agent_binding.participation_mode == "inline_assistant"
                and (self.node_type != "bpmnTask" or self.task_type != "userTask")
            ):
                raise ValueError("Inline AI assistance is valid only on a human user task")
            if (
                self.agent_binding.participation_mode == "delegated_executor"
                and (
                    self.node_type != "bpmnTask"
                    or self.task_type not in {"task", "serviceTask"}
                )
            ):
                raise ValueError(
                    "Delegated AI execution requires a generic or service task"
                )
            if (
                self.agent_binding.participation_mode == "agentic_subprocess"
                and self.node_type != "bpmnSubProcess"
            ):
                raise ValueError("Agentic subprocess participation requires a BPMN subprocess")
        if self.loop_characteristic != "none" and self.node_type not in activity_types:
            raise ValueError("loop_characteristic is only valid for activities")
        if self.is_for_compensation and self.node_type not in activity_types:
            raise ValueError("is_for_compensation is only valid for activities")
        if (self.data_state is not None or self.collection or self.capacity is not None) and self.node_type not in {
            "bpmnDataObject", "bpmnDataStore", "bpmnDataInput", "bpmnDataOutput",
        }:
            raise ValueError("data metadata is only valid for data elements")
        if self.collection and self.node_type not in {
            "bpmnDataObject", "bpmnDataInput", "bpmnDataOutput",
        }:
            raise ValueError("collection is only valid for BPMN data objects, inputs, or outputs")
        if self.capacity is not None and self.node_type != "bpmnDataStore":
            raise ValueError("capacity is only valid for bpmnDataStore")
        if self.category_value is not None and self.node_type != "bpmnGroup":
            raise ValueError("category_value is only valid for bpmnGroup")
        return self


class BpmnFlowSpec(BpmnModel):
    key: SemanticKey
    source_key: SemanticKey
    target_key: SemanticKey
    flow_kind: BpmnFlowKind = "sequence"
    name: str = Field(default="", max_length=500)
    condition: str = Field(default="", max_length=2_000)
    condition_language: str | None = Field(default=None, min_length=1, max_length=500)
    is_default: bool = False
    association_direction: BpmnAssociationDirection = "none"
    activity_item_key: SemanticKey | None = None
    routing: Literal["smoothstep"] = "smoothstep"
    source_port: BpmnPort | None = None
    target_port: BpmnPort | None = None
    source_offset: BpmnAnchorOffset = 0.5
    target_offset: BpmnAnchorOffset = 0.5
    waypoints: list[BpmnPoint] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def flow_metadata_matches_kind(self):
        if self.flow_kind != "association" and self.association_direction != "none":
            raise ValueError("association_direction is only valid for association flows")
        if self.flow_kind in {"data_input", "data_output"} and not self.activity_item_key:
            raise ValueError("Data associations require activity_item_key for the owner-scoped ItemAwareElement")
        if self.flow_kind not in {"data_input", "data_output"} and self.activity_item_key is not None:
            raise ValueError("activity_item_key is only valid for data associations")
        if self.condition_language is not None and (self.flow_kind != "sequence" or not self.condition):
            raise ValueError("condition_language requires a non-empty sequence-flow condition")
        return self


class BpmnMessageSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(default="", max_length=300)


class BpmnCorrelationSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(default="", max_length=300)


class BpmnResourceSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(min_length=1, max_length=300)


class BpmnPerformerSpec(BpmnModel):
    key: SemanticKey
    activity_key: SemanticKey
    performer_type: Literal["performer", "humanPerformer", "potentialOwner"] = "performer"
    name: str = Field(default="", max_length=300)
    resource_key: SemanticKey | None = None


class BpmnConversationSpec(BpmnModel):
    key: SemanticKey
    name: str = Field(min_length=1, max_length=300)
    conversation_type: Literal["conversation", "subConversation", "callConversation"] = "conversation"
    parent_subconversation_key: SemanticKey | None = None
    participant_keys: list[SemanticKey] = Field(min_length=2, max_length=30)
    message_flow_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    correlation_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    called_collaboration_ref: str | None = Field(default=None, min_length=1, max_length=300)

    @field_validator("message_flow_keys", "correlation_keys")
    @classmethod
    def conversation_refs_are_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Conversation reference lists must not repeat keys")
        return value

    @model_validator(mode="after")
    def called_collaboration_ref_belongs_to_call_conversation(self):
        if self.conversation_type != "callConversation" and self.called_collaboration_ref:
            raise ValueError("called_collaboration_ref is only valid for callConversation")
        if self.parent_subconversation_key == self.key:
            raise ValueError("A ConversationNode cannot contain itself")
        return self


class BpmnConversationLinkSpec(BpmnModel):
    key: SemanticKey
    conversation_key: SemanticKey
    participant_key: SemanticKey


class BpmnXmlAttributeSpec(BpmnModel):
    namespace: str = Field(default="", max_length=500)
    local_name: XmlLocalName
    value: str = Field(max_length=10_000)


class BpmnSemanticElementSpec(BpmnModel):
    """Safe structured BPMN-namespace pass-through for semantic-only XSD content."""

    namespace: str = Field(default="http://www.omg.org/spec/BPMN/20100524/MODEL", min_length=1, max_length=500)
    local_name: XmlLocalName
    attributes: list[BpmnXmlAttributeSpec] = Field(default_factory=list, max_length=50)
    text: str | None = Field(default=None, max_length=50_000)
    children: list["BpmnSemanticElementSpec"] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def attributes_are_unique(self):
        names = [(item.namespace, item.local_name) for item in self.attributes]
        if len(names) != len(set(names)):
            raise ValueError("Semantic element attributes must have unique qualified names")
        return self


class BpmnSemanticExtensionSpec(BpmnModel):
    key: SemanticKey
    anchor_key: SemanticKey
    element: BpmnSemanticElementSpec


class BpmnNativeAttributeBinding(BpmnModel):
    key: SemanticKey
    target_key: SemanticKey
    attributes: list[BpmnXmlAttributeSpec] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def attributes_are_unique(self):
        names = [(item.namespace, item.local_name) for item in self.attributes]
        if len(names) != len(set(names)):
            raise ValueError("Native attribute bindings must have unique qualified names")
        return self


BpmnXmlIdCategory = Literal[
    "activityIo", "category", "categoryValue", "collaboration",
    "conversation", "conversationCorrelation", "conversationLink",
    "correlation", "dataObject", "dataStore", "definitions", "diagram",
    "eventDefinition", "flow", "inputSet", "ioSpecification",
    "lane", "laneSet", "loop", "message", "node", "outputSet",
    "participant", "performer", "plane", "process", "resource",
]


class BpmnXmlIdBinding(BpmnModel):
    """Authoritative source XML identity for one canonical semantic/DI anchor."""

    category: BpmnXmlIdCategory
    key: str = Field(min_length=1, max_length=300, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    xml_id: XmlLocalName


BpmnNormativeProjectionKind = Literal[
    "definitions",
    "process",
    "collaboration",
    "participant",
    "pool",
    "lane_set",
    "lane",
    "node",
    "flow",
    "message",
    "correlation",
    "resource",
    "performer",
    "conversation",
    "conversation_link",
    "event_definition",
    "event_io_owner",
    "io_specification",
    "input_set",
    "output_set",
    "activity_io",
    "input_set_ref",
    "output_set_ref",
    "data_association_source_ref",
    "data_association_target_ref",
    "data_object",
    "data_store",
    "category",
    "category_value",
    "semantic_extension",
    "native_attribute_binding",
    "diagram",
    "plane",
    "shape",
    "bounds",
    "edge",
    "waypoint",
]


class BpmnNormativeProjectionBinding(BpmnModel):
    """Stable bridge from one native projection anchor to graph authority.

    ``native_key`` is the semantic/canvas key of the projected owner.  Bounds
    and waypoints therefore use their Shape/Edge owner key and a local
    ``ordinal`` rather than inventing XML identities for anonymous children.
    """

    native_kind: BpmnNormativeProjectionKind
    native_key: str = Field(
        min_length=1,
        max_length=300,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$",
    )
    occurrence_key: NormativeKey
    ordinal: int = Field(default=0, ge=0, le=100_000)


class BpmnNormativeProjectionSelection(BpmnModel):
    """The graph roots selected for the governed native/canvas projection."""

    process_occurrence_key: NormativeKey
    collaboration_occurrence_key: NormativeKey | None = None
    diagram_occurrence_key: NormativeKey
    plane_occurrence_key: NormativeKey
    primary_participant_occurrence_key: NormativeKey | None = None


class BpmnProcessDocument(BpmnModel):
    definitions_id: XmlLocalName | None = None
    collaboration_element_id: XmlLocalName | None = None
    collaboration_element_name: str | None = Field(default=None, min_length=1, max_length=200)
    definitions_target_namespace: str = Field(
        default="https://costruct.app/bpmn",
        min_length=1,
        max_length=1_024,
    )
    process: BpmnProcessSpec
    pools: list[BpmnPoolSpec] = Field(default_factory=list, max_length=30)
    lanes: list[BpmnLaneSpec] = Field(default_factory=list, max_length=100)
    nodes: list[BpmnNodeSpec] = Field(default_factory=list, max_length=2_000)
    flows: list[BpmnFlowSpec] = Field(default_factory=list, max_length=4_000)
    messages: list[BpmnMessageSpec] = Field(default_factory=list, max_length=250)
    correlations: list[BpmnCorrelationSpec] = Field(default_factory=list, max_length=250)
    resources: list[BpmnResourceSpec] = Field(default_factory=list, max_length=250)
    performers: list[BpmnPerformerSpec] = Field(default_factory=list, max_length=500)
    conversations: list[BpmnConversationSpec] = Field(default_factory=list, max_length=100)
    conversation_links: list[BpmnConversationLinkSpec] = Field(default_factory=list, max_length=300)
    semantic_extensions: list[BpmnSemanticExtensionSpec] = Field(default_factory=list, max_length=250)
    native_attribute_bindings: list[BpmnNativeAttributeBinding] = Field(default_factory=list, max_length=500)
    xml_id_bindings: list[BpmnXmlIdBinding] = Field(default_factory=list, max_length=12_000)
    diagram: BpmnDiagramSpec | None = None
    # Authoritative, lossless standard BPMN/XML occurrence graph. The typed
    # fields above are the native canvas/API projection and remain optional
    # compatibility for documents authored before normative v1.
    normative_document: BpmnNormativeDocumentV1 | None = None
    normative_projection_selection: BpmnNormativeProjectionSelection | None = None
    normative_projection_bindings: list[BpmnNormativeProjectionBinding] = Field(
        default_factory=list,
        max_length=10_000,
    )
    lane_inference: BpmnLaneInference = Field(default_factory=BpmnLaneInference)

    @model_validator(mode="after")
    def lane_participant_affiliations_reference_matching_participants(self):
        participants: dict[str, BpmnParticipantBindingV1 | None] = {
            self.process.key: self.process.participant_binding,
            **{pool.key: pool.participant_binding for pool in self.pools},
        }
        for lane in self.lanes:
            affiliation = (
                lane.actor_binding.participant_affiliation
                if lane.actor_binding is not None
                else None
            )
            if affiliation is None:
                continue
            if affiliation.participant_key not in participants:
                raise ValueError(
                    "A lane participant affiliation must reference an existing participant"
                )
            binding = participants[affiliation.participant_key]
            if binding is None:
                raise ValueError(
                    "A lane participant affiliation requires a typed participant binding"
                )
            # A platform boundary pool (Platform, MSP Provider or Client Cell) hosts people from
            # several platform parties, for example MSP Provider staff working inside a Client
            # Cell under a service mandate; nested party lanes show which party each role
            # belongs to. External participants still admit only their own family.
            if affiliation.participant_family != binding.participant_family and not (
                binding.participant_classification == PLATFORM_BOUNDARY
                and affiliation.participant_family in PLATFORM_PARTICIPANT_FAMILIES
            ):
                raise ValueError(
                    "A lane participant affiliation must match the participant family"
                )
        return self

    @model_validator(mode="after")
    def agent_activities_reference_matching_lanes_and_controls(self):
        nodes = {node.key: node for node in self.nodes}
        lanes = {lane.key: lane for lane in self.lanes}
        for node in self.nodes:
            binding = node.agent_binding
            if binding is None:
                continue
            if isinstance(binding, BpmnAgentActivityBindingV3):
                continue
            lane = lanes.get(node.lane_key or "")
            lane_actor = lane.actor_binding if lane is not None else None
            if isinstance(binding, BpmnAgentActivityBindingV1):
                if (
                    lane_actor is None
                    or lane_actor.actor_kind != "agent"
                    or lane_actor.non_human_actor is None
                    or lane_actor.non_human_actor.actor_key
                    != binding.agent_definition.agent_key
                ):
                    raise ValueError(
                        "A version 1 agent activity must be in a typed lane for the same agent"
                    )
            else:
                view = self.process.view_binding
                if view is None:
                    raise ValueError("A version 2 agent activity requires a process view binding")
                in_accountable_human_lane = (
                    lane_actor is not None
                    and lane_actor.actor_kind == "human"
                    and lane_actor.primary_business_role is not None
                    and lane_actor.primary_business_role.role_key
                    == binding.accountable_business_role.role_key
                    and lane_actor.primary_business_role.role_version
                    == binding.accountable_business_role.role_version
                )
                in_matching_agent_lane = (
                    view.view_kind in {"business_responsibility", "execution_detail"}
                    and lane_actor is not None
                    and lane_actor.actor_kind == "agent"
                    and lane_actor.primary_business_role is not None
                    and lane_actor.non_human_actor is not None
                    and lane_actor.non_human_actor.actor_key
                    in {
                        binding.agent_capability.capability_key,
                        binding.agent_release.agent_key if binding.agent_release else "",
                    }
                )
                if not (in_accountable_human_lane or in_matching_agent_lane):
                    raise ValueError(
                        "An AI activity must be in its accountable human lane or a matching typed agent lane"
                    )
                if (
                    binding.participation_mode == "agentic_subprocess"
                    and view.view_kind != "execution_detail"
                ):
                    raise ValueError("An agentic subprocess requires an execution-detail process view")
            review = nodes.get(binding.human_review_activity_id)
            takeover = nodes.get(binding.manual_takeover_activity_id)
            failure = nodes.get(binding.failure_boundary_event_id)
            if review is None or takeover is None or failure is None:
                raise ValueError(
                    "An agent activity review, takeover and failure reference must exist"
                )
            human_task_types = {"userTask", "manualTask"}
            if (
                review.node_type != "bpmnTask"
                or review.task_type not in human_task_types
                or takeover.node_type != "bpmnTask"
                or takeover.task_type not in human_task_types
            ):
                raise ValueError(
                    "Agent review and manual takeover references must identify human tasks"
                )
            if (
                failure.node_type != "bpmnBoundaryEvent"
                or failure.attached_to_key != node.key
            ):
                raise ValueError(
                    "An agent failure reference must identify a boundary event attached to that activity"
                )
            if isinstance(binding, BpmnAgentActivityBindingV2):
                for control in (review, takeover):
                    control_lane = lanes.get(control.lane_key or "")
                    control_actor = (
                        control_lane.actor_binding if control_lane is not None else None
                    )
                    if (
                        control_actor is None
                        or control_actor.actor_kind != "human"
                        or control_actor.primary_business_role is None
                    ):
                        raise ValueError(
                            "Agent review and manual takeover must remain in typed human lanes"
                        )
                takeover_lane = lanes.get(takeover.lane_key or "")
                takeover_actor = (
                    takeover_lane.actor_binding if takeover_lane is not None else None
                )
                if (
                        takeover_actor is None
                        or takeover_actor.primary_business_role is None
                        or takeover_actor.primary_business_role.role_key
                        != binding.accountable_business_role.role_key
                        or takeover_actor.primary_business_role.role_version
                        != binding.accountable_business_role.role_version
                ):
                    raise ValueError(
                        "Agent manual takeover must remain with the accountable human role"
                    )
            if binding.mapping_state == "verified":
                execution = node.execution_binding
                if execution is None or execution.mapping_state != "verified":
                    raise ValueError(
                        "A verified agent activity requires a verified activity execution binding"
                    )
                if execution.registered_action.action_key not in binding.permitted_action_keys:
                    raise ValueError(
                        "The activity execution action must be permitted by the agent binding"
                    )
        return self

    @model_validator(mode="after")
    def primary_xml_identities_are_distinct(self):
        projection_identities = [
            (binding.native_kind, binding.native_key, binding.ordinal)
            for binding in self.normative_projection_bindings
        ]
        if len(projection_identities) != len(set(projection_identities)):
            raise ValueError(
                "Normative projection bindings must have unique native anchors"
            )
        if self.normative_document is None:
            if (
                self.normative_projection_selection is not None
                or self.normative_projection_bindings
            ):
                raise ValueError(
                    "Normative projection metadata requires normative graph authority"
                )
        else:
            if self.normative_projection_selection is None:
                raise ValueError(
                    "Normative graph authority requires an explicit projection selection"
                )
            occurrence_keys = {
                occurrence.key for occurrence in self.normative_document.occurrences
            }
            selection_keys = {
                self.normative_projection_selection.process_occurrence_key,
                self.normative_projection_selection.diagram_occurrence_key,
                self.normative_projection_selection.plane_occurrence_key,
            }
            if self.normative_projection_selection.collaboration_occurrence_key:
                selection_keys.add(
                    self.normative_projection_selection.collaboration_occurrence_key
                )
            if self.normative_projection_selection.primary_participant_occurrence_key:
                selection_keys.add(
                    self.normative_projection_selection.primary_participant_occurrence_key
                )
            if not selection_keys.issubset(occurrence_keys):
                raise ValueError(
                    "Normative projection selection targets a missing occurrence"
                )
            by_occurrence_key = {
                occurrence.key: occurrence
                for occurrence in self.normative_document.occurrences
            }
            selection = self.normative_projection_selection
            process_occurrence = by_occurrence_key[selection.process_occurrence_key]
            diagram_occurrence = by_occurrence_key[selection.diagram_occurrence_key]
            plane_occurrence = by_occurrence_key[selection.plane_occurrence_key]
            if process_occurrence.name.clark_name != (
                "{http://www.omg.org/spec/BPMN/20100524/MODEL}process"
            ):
                raise ValueError("Selected normative Process has the wrong element kind")
            if diagram_occurrence.name.clark_name != (
                "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNDiagram"
            ):
                raise ValueError("Selected normative Diagram has the wrong element kind")
            if (
                plane_occurrence.name.clark_name
                != "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNPlane"
                or plane_occurrence.parent_key != diagram_occurrence.key
            ):
                raise ValueError(
                    "Selected normative Plane must be owned by the selected Diagram"
                )
            semantic_plane_target = process_occurrence.key
            if selection.collaboration_occurrence_key is not None:
                collaboration_occurrence = by_occurrence_key[
                    selection.collaboration_occurrence_key
                ]
                if (
                    collaboration_occurrence.name.clark_name
                    != "{http://www.omg.org/spec/BPMN/20100524/MODEL}collaboration"
                    or collaboration_occurrence.parent_key
                    != self.normative_document.definitions_key
                ):
                    raise ValueError(
                        "Selected Collaboration must be a direct semantic root"
                    )
                semantic_plane_target = collaboration_occurrence.key
                if selection.primary_participant_occurrence_key is not None:
                    participant_occurrence = by_occurrence_key[
                        selection.primary_participant_occurrence_key
                    ]
                    if (
                        participant_occurrence.name.clark_name
                        != "{http://www.omg.org/spec/BPMN/20100524/MODEL}participant"
                        or participant_occurrence.parent_key
                        != collaboration_occurrence.key
                    ):
                        raise ValueError(
                            "Selected primary Participant must belong to the selected Collaboration"
                        )
                    process_refs = [
                        attribute.value.resolved_occurrence_keys
                        for attribute in participant_occurrence.attributes
                        if attribute.name.local_name == "processRef"
                    ]
                    if process_refs != [[process_occurrence.key]]:
                        raise ValueError(
                            "Selected primary Participant must reference the selected Process"
                        )
            elif selection.primary_participant_occurrence_key is not None:
                raise ValueError(
                    "A primary Participant selection requires a Collaboration"
                )
            plane_targets = [
                attribute.value.resolved_occurrence_keys
                for attribute in plane_occurrence.attributes
                if attribute.name.local_name == "bpmnElement"
            ]
            if plane_targets != [[semantic_plane_target]]:
                raise ValueError(
                    "Selected Plane must reference the selected Process or Collaboration"
                )
            if any(
                binding.occurrence_key not in occurrence_keys
                for binding in self.normative_projection_bindings
            ):
                raise ValueError(
                    "Normative projection binding targets a missing occurrence"
                )
        binding_identities = [
            (binding.category, binding.key)
            for binding in self.xml_id_bindings
        ]
        if len(binding_identities) != len(set(binding_identities)):
            raise ValueError("XML ID bindings must have unique (category, key) anchors")
        identities = [
            identity
            for identity in (
                self.definitions_id,
                self.process.process_element_id,
                self.process.primary_participant_id,
                self.collaboration_element_id,
                self.diagram.diagram_element_id if self.diagram else None,
                self.diagram.plane_element_id if self.diagram else None,
            )
            if identity is not None
        ]
        identities.extend(binding.xml_id for binding in self.xml_id_bindings)
        if self.diagram is not None:
            identities.extend(binding.xml_id for binding in self.diagram.xml_id_bindings)
        if len(identities) != len(set(identities)):
            raise ValueError(
                "Canonical semantic and DI XML IDs must be globally distinct"
            )
        pool_keys = {item.key for item in self.pools}
        lane_keys = {item.key for item in self.lanes}
        node_keys = {item.key for item in self.nodes}
        flow_keys = {item.key for item in self.flows}
        message_keys = {item.key for item in self.messages}
        correlation_keys = {item.key for item in self.correlations}
        resource_keys = {item.key for item in self.resources}
        performer_keys = {item.key for item in self.performers}
        conversation_keys = {item.key for item in self.conversations}
        conversation_link_keys = {item.key for item in self.conversation_links}
        semantic_keys = {
            self.process.key, *pool_keys, *lane_keys, *node_keys, *flow_keys,
            *message_keys, *correlation_keys, *resource_keys, *performer_keys,
            *conversation_keys, *conversation_link_keys,
        }
        structural_keys = {
            f"{self.process.key}:process",
            *[f"{item.key}:process" for item in self.pools],
            *lane_keys,
            *[item.key for item in self.nodes if item.node_type == "bpmnSubProcess"],
        }
        activity_keys = {
            item.key for item in self.nodes
            if item.node_type in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}
        }
        projection_keys_by_kind: dict[str, set[str]] = {}
        for binding in self.normative_projection_bindings:
            projection_keys_by_kind.setdefault(binding.native_kind, set()).add(
                binding.native_key
            )
        allowed_by_category: dict[str, set[str]] = {
            "definitions": {self.process.key},
            "collaboration": {self.process.key},
            "diagram": {self.process.key},
            "plane": {self.process.key},
            "process": {self.process.key, *pool_keys},
            "participant": {self.process.key, *pool_keys},
            "laneSet": structural_keys,
            "lane": lane_keys,
            "node": node_keys,
            "flow": flow_keys,
            "message": message_keys,
            "correlation": correlation_keys,
            "resource": resource_keys,
            "performer": performer_keys,
            "conversation": conversation_keys,
            "conversationLink": conversation_link_keys,
            "loop": activity_keys,
            "ioSpecification": {
                self.process.key, *pool_keys, *activity_keys,
                *projection_keys_by_kind.get("io_specification", set()),
            },
            "inputSet": {
                self.process.key, *pool_keys, *activity_keys,
                *projection_keys_by_kind.get("input_set", set()),
            },
            "outputSet": {
                self.process.key, *pool_keys, *activity_keys,
                *projection_keys_by_kind.get("output_set", set()),
            },
            "activityIo": {
                item.activity_item_key
                for item in self.flows
                if item.activity_item_key is not None
            } | projection_keys_by_kind.get("activity_io", set()),
            "dataObject": {
                item.key for item in self.nodes if item.node_type == "bpmnDataObject"
            },
            "dataStore": {
                item.key for item in self.nodes if item.node_type == "bpmnDataStore"
            },
            "category": {
                item.key for item in self.nodes if item.node_type == "bpmnGroup"
            },
            "categoryValue": {
                item.key for item in self.nodes if item.node_type == "bpmnGroup"
            },
        }
        for binding in self.xml_id_bindings:
            allowed = allowed_by_category.get(binding.category)
            prefix_bound = binding.category in {
                "eventDefinition", "conversationCorrelation",
            } and any(binding.key.startswith(f"{key}:") for key in semantic_keys)
            if (allowed is None or binding.key not in allowed) and not prefix_bound:
                raise ValueError(
                    f"XML ID binding {binding.category}:{binding.key} has no canonical target anchor"
                )
        return self

    @field_validator("definitions_target_namespace")
    @classmethod
    def target_namespace_is_an_xml_uri(cls, value: str) -> str:
        if any(character.isspace() or ord(character) < 0x20 for character in value):
            raise ValueError("definitions_target_namespace must not contain whitespace or control characters")
        return value


class BpmnProcessCreate(BpmnModel):
    board_id: UUID
    expected_board_revision: int = Field(ge=0)
    document: BpmnProcessDocument


class BpmnProcessNamePatch(BpmnModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    primary_participant_name: str | None = Field(default=None, min_length=1, max_length=200)
    minimum_width: float | None = Field(default=None, ge=360, le=100_000)
    minimum_height: float | None = Field(default=None, ge=240, le=100_000)


class BpmnRemovalSpec(BpmnModel):
    pool_keys: list[SemanticKey] = Field(default_factory=list, max_length=30)
    lane_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    node_keys: list[SemanticKey] = Field(default_factory=list, max_length=250)
    flow_keys: list[SemanticKey] = Field(default_factory=list, max_length=500)
    message_keys: list[SemanticKey] = Field(default_factory=list, max_length=250)
    correlation_keys: list[SemanticKey] = Field(default_factory=list, max_length=250)
    resource_keys: list[SemanticKey] = Field(default_factory=list, max_length=250)
    performer_keys: list[SemanticKey] = Field(default_factory=list, max_length=500)
    conversation_keys: list[SemanticKey] = Field(default_factory=list, max_length=100)
    conversation_link_keys: list[SemanticKey] = Field(default_factory=list, max_length=300)
    semantic_extension_keys: list[SemanticKey] = Field(default_factory=list, max_length=250)
    native_attribute_binding_keys: list[SemanticKey] = Field(default_factory=list, max_length=500)
    cascade: bool = False

    @field_validator(
        "pool_keys", "lane_keys", "node_keys", "flow_keys", "message_keys",
        "correlation_keys", "resource_keys", "performer_keys", "conversation_keys", "conversation_link_keys",
        "semantic_extension_keys", "native_attribute_binding_keys",
    )
    @classmethod
    def keys_are_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Removal keys must be unique")
        return value


class BpmnProcessPatch(BpmnModel):
    board_id: UUID
    process_id: UUID
    expected_board_revision: int
    process: BpmnProcessNamePatch = Field(default_factory=BpmnProcessNamePatch)
    lane_inference: BpmnLaneInference | None = None
    upsert_pools: list[BpmnPoolSpec] = Field(default_factory=list, max_length=30)
    upsert_lanes: list[BpmnLaneSpec] = Field(default_factory=list, max_length=100)
    upsert_nodes: list[BpmnNodeSpec] = Field(default_factory=list, max_length=2_000)
    upsert_flows: list[BpmnFlowSpec] = Field(default_factory=list, max_length=4_000)
    upsert_messages: list[BpmnMessageSpec] = Field(default_factory=list, max_length=250)
    upsert_correlations: list[BpmnCorrelationSpec] = Field(default_factory=list, max_length=250)
    upsert_resources: list[BpmnResourceSpec] = Field(default_factory=list, max_length=250)
    upsert_performers: list[BpmnPerformerSpec] = Field(default_factory=list, max_length=500)
    upsert_conversations: list[BpmnConversationSpec] = Field(default_factory=list, max_length=100)
    upsert_conversation_links: list[BpmnConversationLinkSpec] = Field(default_factory=list, max_length=300)
    upsert_semantic_extensions: list[BpmnSemanticExtensionSpec] = Field(default_factory=list, max_length=250)
    upsert_native_attribute_bindings: list[BpmnNativeAttributeBinding] = Field(default_factory=list, max_length=500)
    remove: BpmnRemovalSpec = Field(default_factory=BpmnRemovalSpec)


class BpmnValidationFinding(BpmnModel):
    code: str = Field(min_length=1, max_length=100)
    severity: BpmnValidationSeverity
    message: str = Field(min_length=1, max_length=1_000)
    element_refs: list[str] = Field(default_factory=list, max_length=30)
    suggested_fix: str = Field(default="", max_length=1_000)
    data: dict[str, Any] = Field(default_factory=dict)


class BpmnValidationReport(BpmnModel):
    standard: Literal["BPMN 2.0.2"] = "BPMN 2.0.2"
    profile: str = "costruct-bpmn-2.0.2-process-modeling-target-v1"
    validation_scope: Literal["operational_authoring_profile"] = "operational_authoring_profile"
    validator_version: str = "1.0.0"
    supported_element_matrix_version: str = "1.0.0"
    phase: BpmnValidationPhase
    valid: bool
    error_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    findings: list[BpmnValidationFinding] = Field(default_factory=list)
    validated_version_ref: str | None = Field(default=None, max_length=200)
    process_modeling_conformance_ready: bool = False
    conformance_gap_codes: list[str] = Field(default_factory=list)


class BpmnGoalCompletionGateResult(BpmnModel):
    allowed: bool
    project_id: UUID
    current_version_id: UUID | None = None
    definition_ids: list[UUID] = Field(default_factory=list)
    blocker_codes: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    formal_conformance_claimed: Literal[False] = False


class BpmnXmlValidationResult(BpmnModel):
    report: BpmnValidationReport
    parsed_element_count: int = Field(ge=0)
    xsd_validation_performed: bool = False
    xsd_validator: str | None = Field(default=None, max_length=200)
    normative_schema_url: str


class BpmnMutationResult(BpmnModel):
    operation: Literal["create", "patch"]
    board_id: UUID
    process_id: UUID
    board_revision: int
    definition_id: UUID
    definition_revision: int = Field(ge=1)
    semantic_sha256: str = Field(min_length=64, max_length=64)
    created_node_ids: list[UUID] = Field(default_factory=list)
    updated_node_ids: list[UUID] = Field(default_factory=list)
    deleted_node_ids: list[UUID] = Field(default_factory=list)
    created_edge_ids: list[UUID] = Field(default_factory=list)
    updated_edge_ids: list[UUID] = Field(default_factory=list)
    deleted_edge_ids: list[UUID] = Field(default_factory=list)
    inferred_lane_keys: list[str] = Field(default_factory=list)
    pre_validation: BpmnValidationReport
    post_validation: BpmnValidationReport
    xml_validation: BpmnValidationReport
    document: BpmnProcessDocument
    placement: dict[str, Any] | None = None


class BpmnDomainError(ValueError):
    code: str
    report: BpmnValidationReport | None

    def __init__(self, code: str, message: str, *, report: BpmnValidationReport | None = None):
        super().__init__(message)
        self.code = code
        self.report = report
