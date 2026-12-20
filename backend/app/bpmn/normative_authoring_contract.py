from __future__ import annotations

"""Public, bounded contracts for normative BPMN occurrence authoring."""

import base64
import hashlib
import hmac
import json
from typing import Annotated, Any, Literal, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .normative_document import (
    BpmnExpandedNameV1,
    BpmnNormativeOccurrenceV1,
    NormativeKey,
)
from .normative_operations import (
    MAX_NORMATIVE_PUBLIC_OPERATIONS,
    BpmnOrderedTextSegmentV1,
    BpmnSchemaPlacementV1,
    BpmnSetAttributeV1,
    BpmnSetLocalReferenceV1,
    BpmnSetOrderedContentV1,
    BpmnRemoveAttributeV1,
    BpmnValueSlotV1,
)
from .schemas import (
    BpmnAgentActivityBinding,
    BpmnLaneActorBindingV1,
    BpmnNormativeProjectionSelection,
    BpmnProcessCatalogueBindingV1,
    BpmnProcessViewBindingV1,
)
from .schemas import BpmnAnchorOffset, BpmnPoint, BpmnPort, SemanticKey


MAX_NORMATIVE_AUTHORITY_PAGE_SIZE = 256
MAX_NORMATIVE_AUTHORITY_PAGE_BYTES = 4_000_000
MAX_NORMATIVE_OCCURRENCE_DETAIL_BYTES = 4_000_000
MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES = 4_096
MAX_NORMATIVE_PUBLIC_BATCH_BYTES = 4_000_000
MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES = 2_048


class _PublicModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        str_strip_whitespace=False,
    )


class BpmnNormativeOccurrenceSummaryV1(_PublicModel):
    key: NormativeKey
    parent_key: NormativeKey | None = None
    sibling_index: int = Field(ge=0)
    depth: int = Field(ge=0)
    name: BpmnExpandedNameV1
    declared_type: BpmnExpandedNameV1 | None = None
    effective_type: BpmnExpandedNameV1 | None = None
    # XML Schema ID has no small lexical limit.  The page-wide serialized byte
    # budget, not a lossy display truncation, bounds this exact authority read.
    xml_id: str | None = None
    preferred_prefix: str = Field(default="", max_length=512)
    domain: Literal["semantic", "bpmndi", "di", "dc", "foreign"]
    child_count: int = Field(ge=0)
    attribute_count: int = Field(ge=0)
    text_kind: str | None = Field(default=None, max_length=32)


class BpmnNormativeAuthorityPageV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-authority-page.v1"] = (
        "costruct.bpmn.normative-authority-page.v1"
    )
    project_id: UUID
    definition_id: UUID
    definition_revision: int = Field(ge=0)
    board_id: UUID
    board_revision: int = Field(ge=0)
    process_id: UUID
    graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    semantic_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    diagram_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selection: BpmnNormativeProjectionSelection
    total_occurrences: int = Field(ge=1)
    cursor: str | None = Field(
        default=None,
        max_length=MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES,
    )
    next_cursor: str | None = Field(
        default=None,
        max_length=MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES,
    )
    occurrences: list[BpmnNormativeOccurrenceSummaryV1] = Field(
        max_length=MAX_NORMATIVE_AUTHORITY_PAGE_SIZE,
    )


class BpmnNormativeOccurrenceDetailV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-occurrence-detail.v1"] = (
        "costruct.bpmn.normative-occurrence-detail.v1"
    )
    project_id: UUID
    definition_id: UUID
    definition_revision: int = Field(ge=0)
    board_id: UUID
    board_revision: int = Field(ge=0)
    process_id: UUID
    graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    occurrence: BpmnNormativeOccurrenceV1


class BpmnNormativePlacementResolveRequestV1(_PublicModel):
    board_id: UUID
    process_id: UUID
    expected_graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    occurrence_key: NormativeKey
    parent_occurrence_key: NormativeKey
    element_name: BpmnExpandedNameV1
    parent_placement_token: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    )


class BpmnNormativePlacementTemplateV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-placement-template.v1"] = (
        "costruct.bpmn.normative-placement-template.v1"
    )
    definition_id: UUID
    definition_revision: int = Field(ge=0)
    board_id: UUID
    board_revision: int = Field(ge=0)
    process_id: UUID
    graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    occurrence_key: NormativeKey
    parent_occurrence_key: NormativeKey
    placement: BpmnSchemaPlacementV1
    placement_token: str = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    )


class BpmnPublicInsertOccurrenceV1(_PublicModel):
    kind: Literal["insert_occurrence"] = "insert_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    sibling_index: int = Field(ge=0)
    placement_token: str = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    )
    preferred_prefix: str | None = Field(default=None, max_length=512)


class BpmnPublicUpsertOccurrenceV1(_PublicModel):
    kind: Literal["upsert_occurrence"] = "upsert_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    sibling_index: int = Field(ge=0)
    placement_token: str = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    )
    preferred_prefix: str | None = Field(default=None, max_length=512)


class BpmnPublicRemoveOccurrenceV1(_PublicModel):
    kind: Literal["remove_occurrence"] = "remove_occurrence"
    occurrence_key: NormativeKey
    parent_key: NormativeKey
    placement_token: str = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    )


class BpmnPublicSetExternalQNameReferenceV1(_PublicModel):
    """Public external-QName intent; exact receipt targets stay server-owned."""

    kind: Literal["set_external_qname_reference"] = (
        "set_external_qname_reference"
    )
    occurrence_key: NormativeKey
    slot: BpmnValueSlotV1
    name: BpmnExpandedNameV1


class BpmnPublicSetDiEdgeRouteV1(_PublicModel):
    """High-level, endpoint-stable route intent for one governed BPMN DI edge."""

    kind: Literal["set_di_edge_route"] = "set_di_edge_route"
    semantic_edge_key: SemanticKey
    source_side: BpmnPort
    source_offset: BpmnAnchorOffset = 0.5
    target_side: BpmnPort
    target_offset: BpmnAnchorOffset = 0.5
    waypoints: list[BpmnPoint] = Field(default_factory=list, max_length=20)


class BpmnPublicRewireFlowV1(_PublicModel):
    """Reattach one governed BPMN flow and update its DI route atomically."""

    kind: Literal["rewire_flow"] = "rewire_flow"
    semantic_edge_key: SemanticKey
    source_node_key: SemanticKey
    target_node_key: SemanticKey
    source_side: BpmnPort
    source_offset: BpmnAnchorOffset = 0.5
    target_side: BpmnPort
    target_offset: BpmnAnchorOffset = 0.5
    waypoints: list[BpmnPoint] = Field(default_factory=list, max_length=20)


class BpmnPublicCreateFlowV1(_PublicModel):
    """Create one governed BPMN flow and its DI edge atomically."""
    kind: Literal["create_flow"] = "create_flow"
    client_edge_id: UUID
    flow_kind: Literal["sequence", "message", "association"]
    source_node_key: SemanticKey
    target_node_key: SemanticKey
    source_side: BpmnPort
    source_offset: BpmnAnchorOffset = 0.5
    target_side: BpmnPort
    target_offset: BpmnAnchorOffset = 0.5
    waypoints: list[BpmnPoint] = Field(default_factory=list, max_length=20)
    label: str = Field(default="", max_length=2_000)


class BpmnPublicCreateNodeV1(_PublicModel):
    """Create a native BPMN shape; exact XML is built on explicit Validate."""
    kind: Literal["create_node"] = "create_node"
    payload: dict[str, Any] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)
    label_style: dict[str, Any] = Field(default_factory=dict)
    client_node_id: UUID
    node_type: Literal["bpmnTask", "bpmnGateway", "bpmnStartEvent", "bpmnIntermediateEvent", "bpmnEndEvent", "bpmnDataObject", "bpmnAnnotation", "bpmnGroup", "bpmnSubProcess", "bpmnLane"]
    name: str = Field(default="", max_length=300)
    subtype: str = Field(default="", max_length=40)
    parent_node_key: SemanticKey | None = None
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    width: float = Field(gt=0, le=10_000_000)
    height: float = Field(gt=0, le=10_000_000)


class BpmnPublicRestoreNodeV1(_PublicModel):
    """Restore the exact scoped node identified by signed deletion history."""
    kind: Literal["restore_node"] = "restore_node"
    client_node_id: UUID


class BpmnPublicRemoveElementV1(_PublicModel):
    """Remove one ordinary governed BPMN node or flow."""

    kind: Literal["remove_bpmn_element"] = "remove_bpmn_element"
    semantic_element_key: SemanticKey
    element_kind: Literal["node", "edge"]


class BpmnPublicMoveDiShapeV1(_PublicModel):
    """Move/resize one governed BPMN shape and optionally change its lane."""

    kind: Literal["move_di_shape"] = "move_di_shape"
    edge_routes: list[BpmnPublicSetDiEdgeRouteV1] = Field(default_factory=list, max_length=1000)
    semantic_node_key: SemanticKey
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    width: float = Field(gt=0, le=10_000_000)
    height: float = Field(gt=0, le=10_000_000)
    target_lane_key: SemanticKey | None = None


class BpmnPublicTranslateDiAggregateV1(_PublicModel):
    """Translate a process, or a contained pool/lane/subprocess through native drafts."""

    kind: Literal["translate_di_aggregate"] = "translate_di_aggregate"
    semantic_root_key: SemanticKey
    dx: float = Field(ge=-10_000_000, le=10_000_000)
    dy: float = Field(ge=-10_000_000, le=10_000_000)


class BpmnPublicDetachBoundaryEventV1(_PublicModel):
    """Convert one attached boundary event into an intermediate catch event."""

    kind: Literal["detach_boundary_event"] = "detach_boundary_event"
    semantic_node_key: SemanticKey
    target_lane_key: SemanticKey | None = None
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    width: float = Field(gt=0, le=10_000_000)
    height: float = Field(gt=0, le=10_000_000)


class BpmnPublicRestoreDefinitionVersionV1(_PublicModel):
    """Restore only this definition from one of its immutable project versions."""
    kind: Literal["restore_definition_version"] = "restore_definition_version"
    version_id: UUID


class BpmnPublicCreatePoolFromLanesV1(_PublicModel):
    kind: Literal["create_pool_from_lanes"] = "create_pool_from_lanes"
    name: str = Field(min_length=1, max_length=200)
    pool_key: SemanticKey
    semantic_lane_keys: list[SemanticKey] = Field(default_factory=list, max_length=1000)
    shapes: list[BpmnPublicMoveDiShapeV1] = Field(min_length=1, max_length=1000)


class BpmnPublicEditFlowLabelV1(_PublicModel):
    """Edit a connector label through its canonical semantic identity."""
    kind: Literal["edit_flow_label"] = "edit_flow_label"
    semantic_edge_key: SemanticKey
    name: str = Field(max_length=500)


class BpmnPublicEditElementV1(_PublicModel):
    """Edit one projected BPMN element without exposing occurrence identities."""

    kind: Literal["edit_element"] = "edit_element"
    semantic_node_key: SemanticKey
    node_type: Literal[
        "bpmnContainer", "bpmnPool", "bpmnLane", "bpmnTask",
        "bpmnSubProcess", "bpmnCallActivity",
        "bpmnStartEvent", "bpmnIntermediateEvent", "bpmnEndEvent",
        "bpmnBoundaryEvent", "bpmnGateway", "bpmnDataObject", "bpmnAnnotation",
        "bpmnGroup",
    ]
    name: str = Field(max_length=300)
    subtype: str = Field(default="", max_length=40)
    @field_validator("subtype", mode="before")
    @classmethod
    def normalize_plain_event_subtype(cls, value, info):
        # Existing native rows call a plain event "none"; the public editor
        # represents it as an empty event-definition choice.
        if value == "none" and str(info.data.get("node_type", "")).endswith("Event"):
            return ""
        return value

    primary_participant_name: str | None = Field(default=None, max_length=200)
    actor_binding: BpmnLaneActorBindingV1 | None = None
    actor_binding_source_revision_id: UUID | None = None
    @model_validator(mode="after")
    def selected_actor_revision_has_binding(self):
        if self.actor_binding_source_revision_id is not None and self.actor_binding is None:
            raise ValueError("A selected actor revision requires the actor assignment being edited")
        return self

    agent_binding: BpmnAgentActivityBinding | None = None
    catalogue_binding: BpmnProcessCatalogueBindingV1 | None = None
    view_binding: BpmnProcessViewBindingV1 | None = None


class BpmnPublicDeleteLanesV1(_PublicModel):
    """Delete lanes and their contained BPMN elements as one safe cascade."""

    kind: Literal["delete_lanes"] = "delete_lanes"
    semantic_lane_keys: list[SemanticKey] = Field(min_length=1, max_length=1_000)


class BpmnPublicDeletePoolV1(_PublicModel):
    """Delete one participant pool, optionally retaining its contents."""

    kind: Literal["delete_pool"] = "delete_pool"
    semantic_pool_key: SemanticKey
    keep_contents: bool = False


BpmnPublicNormativeOperationV1: TypeAlias = (
    BpmnPublicInsertOccurrenceV1
    | BpmnPublicUpsertOccurrenceV1
    | BpmnPublicRemoveOccurrenceV1
    | BpmnSetAttributeV1
    | BpmnRemoveAttributeV1
    | BpmnSetOrderedContentV1
    | BpmnSetLocalReferenceV1
    | BpmnPublicSetExternalQNameReferenceV1
    | BpmnPublicSetDiEdgeRouteV1
    | BpmnPublicCreateFlowV1
    | BpmnPublicCreateNodeV1
    | BpmnPublicRestoreNodeV1
    | BpmnPublicRewireFlowV1
    | BpmnPublicRemoveElementV1
    | BpmnPublicMoveDiShapeV1
    | BpmnPublicTranslateDiAggregateV1
    | BpmnPublicDetachBoundaryEventV1
    | BpmnPublicEditElementV1
    | BpmnPublicEditFlowLabelV1
    | BpmnPublicDeleteLanesV1
    | BpmnPublicDeletePoolV1
    | BpmnPublicCreatePoolFromLanesV1
    | BpmnPublicRestoreDefinitionVersionV1
)

BpmnPublicNormativeOperationPayloadV1: TypeAlias = Annotated[
    BpmnPublicNormativeOperationV1,
    Field(discriminator="kind"),
]


class BpmnNormativeMutationRequestV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-mutation-request.v1"] = (
        "costruct.bpmn.normative-mutation-request.v1"
    )
    board_id: UUID
    process_id: UUID
    client_request_id: str = Field(min_length=1, max_length=100)
    expected_board_revision: int = Field(ge=0)
    expected_definition_revision: int = Field(ge=0)
    expected_graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    version_label: str | None = Field(default=None, min_length=1, max_length=200)
    version_batch_key: str | None = Field(default=None, min_length=1, max_length=100)
    operations: list[BpmnPublicNormativeOperationPayloadV1] = Field(
        min_length=1,
        max_length=MAX_NORMATIVE_PUBLIC_OPERATIONS,
    )

    @field_validator("version_label", "version_batch_key", mode="before")
    @classmethod
    def normalize_version_label(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("version_label must not be blank")
        return normalized


class BpmnNormativeMutationResultV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-mutation-result.v1"] = (
        "costruct.bpmn.normative-mutation-result.v1"
    )
    operation: Literal["normative_graph_patch"] = "normative_graph_patch"
    project_id: UUID
    definition_id: UUID
    definition_revision: int = Field(ge=1)
    board_id: UUID
    board_revision: int = Field(ge=0)
    process_id: UUID
    base_graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    semantic_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    diagram_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    current_version_id: UUID
    canvas_changed: bool
    project_sequence: int | None = Field(default=None, ge=1)
    changed_nodes: list[dict[str, Any]] = Field(default_factory=list)
    changed_edges: list[dict[str, Any]] = Field(default_factory=list)


class BpmnPlacementTokenClaimsV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-placement-token.v1"] = (
        "costruct.bpmn.normative-placement-token.v1"
    )
    definition_id: UUID
    definition_revision: int = Field(ge=0)
    board_id: UUID
    process_id: UUID
    graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    occurrence_key: NormativeKey
    parent_occurrence_key: NormativeKey
    element_name: BpmnExpandedNameV1
    declared_type: BpmnExpandedNameV1 | None = None
    placement_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_token_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )


class BpmnAuthorityCursorClaimsV1(_PublicModel):
    format: Literal["costruct.bpmn.normative-authority-cursor.v1"] = (
        "costruct.bpmn.normative-authority-cursor.v1"
    )
    definition_id: UUID
    definition_revision: int = Field(ge=0)
    board_id: UUID
    board_revision: int = Field(ge=0)
    process_id: UUID
    graph_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=MAX_NORMATIVE_AUTHORITY_PAGE_SIZE)


def placement_sha256(placement: BpmnSchemaPlacementV1) -> str:
    return hashlib.sha256(json.dumps(
        placement.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()).hexdigest()


def placement_token_sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def derive_normative_signing_secret(root_secret: str, *, purpose: str) -> str:
    """Derive a domain-separated key without adding deployment configuration."""

    if purpose not in {"placement", "authority-cursor"}:
        raise ValueError("Unsupported normative signing-key purpose")
    return hmac.new(
        root_secret.encode(),
        f"costruct-bpmn-{purpose}-v1".encode(),
        hashlib.sha256,
    ).hexdigest()


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def issue_placement_token(
    claims: BpmnPlacementTokenClaimsV1,
    *,
    secret: str,
) -> str:
    payload = json.dumps(
        claims.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    encoded = _b64encode(payload)
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
    token = f"bpmn-placement-v1.{encoded}.{_b64encode(signature)}"
    if len(token.encode()) > MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES:
        raise ValueError("The signed placement token exceeds its resource boundary")
    return token


def verify_placement_token(
    token: str,
    *,
    secret: str,
) -> BpmnPlacementTokenClaimsV1:
    if len(token.encode()) > MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES:
        raise ValueError("The placement token exceeds its resource boundary")
    try:
        prefix, encoded, supplied_signature = token.split(".", 2)
        if prefix != "bpmn-placement-v1":
            raise ValueError("Unsupported placement-token format")
        expected = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(supplied_signature)):
            raise ValueError("Placement-token signature mismatch")
        payload = json.loads(_b64decode(encoded))
        return BpmnPlacementTokenClaimsV1.model_validate(payload)
    except (TypeError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        raise ValueError("Invalid BPMN placement token") from error


def issue_authority_cursor(
    claims: BpmnAuthorityCursorClaimsV1,
    *,
    secret: str,
) -> str:
    payload = json.dumps(
        claims.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    encoded = _b64encode(payload)
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
    token = f"bpmn-authority-cursor-v1.{encoded}.{_b64encode(signature)}"
    if len(token.encode()) > MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES:
        raise ValueError("The signed authority cursor exceeds its resource boundary")
    return token


def verify_authority_cursor(
    token: str,
    *,
    secret: str,
) -> BpmnAuthorityCursorClaimsV1:
    if len(token.encode()) > MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES:
        raise ValueError("The authority cursor exceeds its resource boundary")
    try:
        prefix, encoded, supplied_signature = token.split(".", 2)
        if prefix != "bpmn-authority-cursor-v1":
            raise ValueError("Unsupported authority-cursor format")
        expected = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(supplied_signature)):
            raise ValueError("Authority-cursor signature mismatch")
        payload = json.loads(_b64decode(encoded))
        return BpmnAuthorityCursorClaimsV1.model_validate(payload)
    except (TypeError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        raise ValueError("Invalid BPMN authority cursor") from error


__all__ = (
    "BpmnNormativeAuthorityPageV1",
    "BpmnNormativeMutationRequestV1",
    "BpmnNormativeMutationResultV1",
    "BpmnNormativeOccurrenceSummaryV1",
    "BpmnNormativeOccurrenceDetailV1",
    "BpmnNormativePlacementResolveRequestV1",
    "BpmnNormativePlacementTemplateV1",
    "BpmnAuthorityCursorClaimsV1",
    "BpmnPlacementTokenClaimsV1",
    "BpmnPublicInsertOccurrenceV1",
    "BpmnPublicNormativeOperationPayloadV1",
    "BpmnPublicNormativeOperationV1",
    "BpmnPublicRemoveOccurrenceV1",
    "BpmnPublicDetachBoundaryEventV1",
    "BpmnPublicMoveDiShapeV1",
    "BpmnPublicTranslateDiAggregateV1",
    "BpmnPublicSetDiEdgeRouteV1",
    "BpmnPublicCreateFlowV1",
    "BpmnPublicCreateNodeV1",
    "BpmnPublicRestoreNodeV1",
    "BpmnPublicRewireFlowV1",
    "BpmnPublicRemoveElementV1",
    "BpmnPublicSetExternalQNameReferenceV1",
    "BpmnPublicUpsertOccurrenceV1",
    "MAX_NORMATIVE_AUTHORITY_PAGE_SIZE",
    "MAX_NORMATIVE_AUTHORITY_PAGE_BYTES",
    "MAX_NORMATIVE_OCCURRENCE_DETAIL_BYTES",
    "MAX_NORMATIVE_AUTHORITY_CURSOR_BYTES",
    "MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES",
    "MAX_NORMATIVE_PUBLIC_BATCH_BYTES",
    "issue_placement_token",
    "issue_authority_cursor",
    "derive_normative_signing_secret",
    "placement_sha256",
    "placement_token_sha256",
    "verify_placement_token",
    "verify_authority_cursor",
)
