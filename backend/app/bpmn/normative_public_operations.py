from __future__ import annotations

"""Pure public-authoring authority for normative BPMN operations.

Placement tokens are capabilities to *describe* one exact, server-resolved
schema placement.  They do not grant project access and they are not consumed.
The persistence layer must still authenticate the caller and perform its board,
definition, and graph compare-and-swap checks before using these helpers.
"""

from collections.abc import Sequence
from dataclasses import dataclass
import json
from math import sqrt
from typing import NoReturn
from uuid import UUID

from pydantic import ValidationError

from .normative_authoring_contract import (
    BpmnNormativePlacementResolveRequestV1,
    BpmnNormativePlacementTemplateV1,
    BpmnPlacementTokenClaimsV1,
    BpmnPublicInsertOccurrenceV1,
    BpmnPublicDetachBoundaryEventV1,
    BpmnPublicMoveDiShapeV1,
    BpmnPublicTranslateDiAggregateV1,
    BpmnPublicNormativeOperationV1,
    BpmnPublicRemoveOccurrenceV1,
    BpmnPublicRemoveElementV1,
    BpmnPublicRewireFlowV1,
    BpmnPublicSetDiEdgeRouteV1,
    BpmnPublicSetExternalQNameReferenceV1,
    BpmnPublicUpsertOccurrenceV1,
    MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES,
    MAX_NORMATIVE_PUBLIC_BATCH_BYTES,
    issue_placement_token,
    placement_sha256,
    placement_token_sha256,
    verify_placement_token,
)
from .normative_document import (
    BpmnCompositorBindingV1,
    BpmnExpandedNameV1,
    BpmnNormativeDocumentV1,
    BpmnNormativeExternalTargetV1,
    MAX_NORMATIVE_DEPTH,
    MAX_NORMATIVE_OCCURRENCES,
)
from .schemas import BpmnDiagramShapeSpec, BpmnProcessDocument
from .normative_operations import (
    BpmnOrderedTextSegmentV1,
    BpmnInsertOccurrenceV1,
    BpmnNormativeGraphOperationError,
    BpmnNormativeGraphOperationV1,
    BpmnNormativeOperationBatchV1,
    BpmnRemoveAttributeV1,
    BpmnRemoveOccurrenceV1,
    BpmnSchemaPlacementV1,
    BpmnSetAttributeV1,
    BpmnSetExternalQNameReferenceV1,
    BpmnSetLocalReferenceV1,
    BpmnSetOrderedContentV1,
    BpmnTranslateDiSubtreeV1,
    BpmnValueSlotV1,
    BpmnUpsertOccurrenceV1,
    MAX_NORMATIVE_BATCH_ENCODED_BYTES,
    MAX_NORMATIVE_BATCH_OPERATIONS,
    MAX_NORMATIVE_PUBLIC_OPERATIONS,
    MAX_NORMATIVE_BATCH_REFERENCE_TARGETS,
    MAX_NORMATIVE_BATCH_TEXT_SEGMENTS,
    MAX_NORMATIVE_BATCH_VALUE_BYTES,
    MAX_NORMATIVE_BATCH_WORK_ITEMS,
    normative_authoring_graph_sha256,
    resolve_normative_external_qname_targets,
    resolve_normative_schema_placement,
)
from .xsd_registry import BPMN_MODEL_NS


class BpmnNormativePublicOperationError(ValueError):
    """Stable, code-bearing rejection from a pure public-authoring helper."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        operation_index: int | None = None,
        occurrence_key: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.operation_index = operation_index
        self.occurrence_key = occurrence_key

    def to_dict(self) -> dict[str, object]:
        detail: dict[str, object] = {
            "code": self.code,
            "message": str(self),
        }
        if self.operation_index is not None:
            detail["operation_index"] = self.operation_index
        if self.occurrence_key is not None:
            detail["occurrence_key"] = self.occurrence_key
        return detail


@dataclass(slots=True)
class _AuthorityNode:
    key: str
    parent_key: str | None
    child_keys: list[str]
    depth: int
    name: BpmnExpandedNameV1
    declared_type: BpmnExpandedNameV1 | None
    effective_type: BpmnExpandedNameV1 | None
    compositor: BpmnCompositorBindingV1 | None
    # Set only for an occurrence introduced prospectively by an earlier public
    # structural operation.  Children must bind this exact token digest.
    prospective_token_sha256: str | None = None


class _AuthorityState:
    def __init__(self, document: BpmnNormativeDocumentV1) -> None:
        self.definitions_key = document.definitions_key
        self.by_key = {
            occurrence.key: _AuthorityNode(
                key=occurrence.key,
                parent_key=occurrence.parent_key,
                child_keys=list(occurrence.child_keys),
                depth=occurrence.depth,
                name=occurrence.name,
                declared_type=occurrence.declared_type,
                effective_type=occurrence.effective_type,
                compositor=occurrence.compositor,
            )
            for occurrence in document.occurrences
        }

    def require_parent(
        self,
        key: str,
        *,
        operation_index: int,
        token_claims: BpmnPlacementTokenClaimsV1,
    ) -> _AuthorityNode:
        parent = self.by_key.get(key)
        if parent is not None:
            return parent
        code = (
            "bpmn_placement_token_chain_invalid"
            if token_claims.parent_token_sha256 is not None
            else "parent_occurrence_not_found"
        )
        raise BpmnNormativePublicOperationError(
            code,
            f"Parent occurrence {key!r} has not been established by an earlier operation",
            operation_index=operation_index,
            occurrence_key=key,
        )

    def insert_or_upsert(
        self,
        operation: BpmnInsertOccurrenceV1 | BpmnUpsertOccurrenceV1,
        *,
        token_sha256: str,
        operation_index: int,
        upsert: bool,
    ) -> None:
        parent = self.by_key[operation.parent_key]
        existing = self.by_key.get(operation.occurrence_key)
        child_keys = list(parent.child_keys)
        if existing is not None and not upsert:
            raise BpmnNormativePublicOperationError(
                "occurrence_key_already_exists",
                f"Occurrence key {operation.occurrence_key!r} already exists",
                operation_index=operation_index,
                occurrence_key=operation.occurrence_key,
            )
        if existing is not None:
            if (
                existing.parent_key != parent.key
                or existing.name != operation.placement.element_name
                or existing.declared_type != operation.placement.declared_type
                or existing.compositor != operation.placement.binding
            ):
                raise BpmnNormativePublicOperationError(
                    "upsert_occurrence_identity_mismatch",
                    "An upsert may only reuse the same parent, concrete QName, "
                    "declared type, and exact particle",
                    operation_index=operation_index,
                    occurrence_key=existing.key,
                )
            if existing.key not in child_keys:  # pragma: no cover - document invariant
                raise BpmnNormativePublicOperationError(
                    "normative_authority_graph_invalid",
                    "The authoritative parent does not own its claimed child",
                    operation_index=operation_index,
                    occurrence_key=existing.key,
                )
            child_keys.remove(existing.key)
            if operation.sibling_index > len(child_keys):
                raise BpmnNormativePublicOperationError(
                    "sibling_index_out_of_range",
                    f"Sibling index {operation.sibling_index} exceeds {len(child_keys)}",
                    operation_index=operation_index,
                    occurrence_key=existing.key,
                )
            child_keys.insert(operation.sibling_index, existing.key)
            # Persisted occurrences remain persisted authority.  Only an
            # already-prospective upsert can be the parent of a chained token.
            if existing.prospective_token_sha256 is not None:
                existing.prospective_token_sha256 = token_sha256
        else:
            if len(self.by_key) >= MAX_NORMATIVE_OCCURRENCES:
                raise BpmnNormativePublicOperationError(
                    "normative_occurrence_limit_exceeded",
                    "The normative occurrence resource limit has been reached",
                    operation_index=operation_index,
                    occurrence_key=operation.occurrence_key,
                )
            if operation.sibling_index > len(child_keys):
                raise BpmnNormativePublicOperationError(
                    "sibling_index_out_of_range",
                    f"Sibling index {operation.sibling_index} exceeds {len(child_keys)}",
                    operation_index=operation_index,
                    occurrence_key=operation.occurrence_key,
                )
            depth = parent.depth + 1
            if depth > MAX_NORMATIVE_DEPTH:
                raise BpmnNormativePublicOperationError(
                    "normative_occurrence_depth_exceeded",
                    f"Occurrence depth {depth} exceeds {MAX_NORMATIVE_DEPTH}",
                    operation_index=operation_index,
                    occurrence_key=operation.occurrence_key,
                )
            child_keys.insert(operation.sibling_index, operation.occurrence_key)
            self.by_key[operation.occurrence_key] = _AuthorityNode(
                key=operation.occurrence_key,
                parent_key=parent.key,
                child_keys=[],
                depth=depth,
                name=operation.placement.element_name,
                declared_type=operation.placement.declared_type,
                effective_type=operation.placement.declared_type,
                compositor=operation.placement.binding,
                prospective_token_sha256=token_sha256,
            )
        parent.child_keys = child_keys

    def remove(
        self,
        operation: BpmnRemoveOccurrenceV1,
        *,
        operation_index: int,
    ) -> None:
        occurrence = self.by_key.get(operation.occurrence_key)
        parent = self.by_key.get(operation.parent_key)
        if occurrence is None:
            raise BpmnNormativePublicOperationError(
                "occurrence_not_found",
                f"Occurrence {operation.occurrence_key!r} does not exist",
                operation_index=operation_index,
                occurrence_key=operation.occurrence_key,
            )
        if parent is None:  # pragma: no cover - state transition invariant
            raise BpmnNormativePublicOperationError(
                "parent_occurrence_not_found",
                f"Parent occurrence {operation.parent_key!r} does not exist",
                operation_index=operation_index,
                occurrence_key=operation.parent_key,
            )
        if occurrence.key == self.definitions_key:
            raise BpmnNormativePublicOperationError(
                "definitions_occurrence_removed",
                "The definitions root cannot be removed",
                operation_index=operation_index,
                occurrence_key=occurrence.key,
            )
        if (
            occurrence.parent_key != parent.key
            or occurrence.name != operation.placement.element_name
            or occurrence.compositor != operation.placement.binding
        ):
            raise BpmnNormativePublicOperationError(
                "remove_occurrence_identity_mismatch",
                "Removal parent, concrete QName, and exact particle do not identify the target occurrence",
                operation_index=operation_index,
                occurrence_key=occurrence.key,
            )
        removed: set[str] = set()
        stack = [occurrence.key]
        while stack:
            key = stack.pop()
            if key in removed:  # pragma: no cover - document invariant
                continue
            removed.add(key)
            stack.extend(self.by_key[key].child_keys)
        for key in removed:
            self.by_key.pop(key, None)
        parent.child_keys = [
            key for key in parent.child_keys if key != occurrence.key
        ]


def _raise_graph_error(
    error: BpmnNormativeGraphOperationError,
    *,
    operation_index: int | None = None,
    occurrence_key: str | None = None,
) -> NoReturn:
    raise BpmnNormativePublicOperationError(
        error.code,
        str(error),
        operation_index=operation_index,
        occurrence_key=occurrence_key,
    ) from error


def _require_current_graph(
    document: BpmnNormativeDocumentV1,
    expected_graph_sha256: str,
    *,
    verified_graph_sha256: str | None = None,
) -> str:
    # Only the locked authoring transaction supplies this digest, after checking
    # the stored authority. Public/compiler callers still verify their input.
    current_graph_sha256 = verified_graph_sha256 or normative_authoring_graph_sha256(document)
    if expected_graph_sha256 != current_graph_sha256:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_graph_conflict",
            "The expected normative occurrence graph is no longer current",
        )
    return current_graph_sha256


def _verify_token_context(
    token: str,
    *,
    definition_id: UUID,
    definition_revision: int,
    board_id: UUID,
    process_id: UUID,
    graph_sha256: str,
    secret: str,
    operation_index: int | None = None,
) -> BpmnPlacementTokenClaimsV1:
    if len(token.encode("utf-8")) > MAX_NORMATIVE_PLACEMENT_TOKEN_BYTES:
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_invalid",
            "The BPMN placement token exceeds its resource boundary",
            operation_index=operation_index,
        )
    try:
        claims = verify_placement_token(token, secret=secret)
    except ValueError as error:
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_invalid",
            "The BPMN placement token is invalid",
            operation_index=operation_index,
        ) from error
    if (
        claims.definition_id != definition_id
        or claims.definition_revision != definition_revision
        or claims.board_id != board_id
        or claims.process_id != process_id
        or claims.graph_sha256 != graph_sha256
    ):
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_stale",
            "The BPMN placement token is not bound to the current definition projection",
            operation_index=operation_index,
            occurrence_key=claims.occurrence_key,
        )
    return claims


def _resolve_active_placement(
    *,
    parent_type: BpmnExpandedNameV1 | None,
    parent_key: str,
    element_name: BpmnExpandedNameV1,
    operation_index: int | None = None,
) -> BpmnSchemaPlacementV1:
    if parent_type is None:
        raise BpmnNormativePublicOperationError(
            "parent_type_unclassified",
            f"Parent occurrence {parent_key!r} has no pinned effective type",
            operation_index=operation_index,
            occurrence_key=parent_key,
        )
    try:
        placement = resolve_normative_schema_placement(
            parent_type=parent_type,
            element_name=element_name,
        )
    except BpmnNormativeGraphOperationError as error:
        _raise_graph_error(
            error,
            operation_index=operation_index,
            occurrence_key=parent_key,
        )
    if placement.binding.wildcard:
        raise BpmnNormativePublicOperationError(
            "wildcard_occurrence_authoring_not_supported",
            "Public occurrence authoring does not create opaque wildcard subtrees",
            operation_index=operation_index,
            occurrence_key=parent_key,
        )
    return placement


def resolve_public_normative_placement(
    document: BpmnNormativeDocumentV1,
    request: BpmnNormativePlacementResolveRequestV1,
    *,
    definition_id: UUID,
    definition_revision: int,
    board_id: UUID,
    board_revision: int,
    process_id: UUID,
    secret: str,
) -> BpmnNormativePlacementTemplateV1:
    """Resolve and sign one exact existing- or prospective-parent placement."""

    if request.board_id != board_id or request.process_id != process_id:
        raise BpmnNormativePublicOperationError(
            "bpmn_definition_canvas_mismatch",
            "The requested board and process do not own this definition projection",
        )
    graph_sha256 = _require_current_graph(document, request.expected_graph_sha256)
    by_key = {occurrence.key: occurrence for occurrence in document.occurrences}
    parent = by_key.get(request.parent_occurrence_key)
    parent_token_sha256: str | None = None
    if parent is not None:
        if request.parent_placement_token is not None:
            _verify_token_context(
                request.parent_placement_token,
                definition_id=definition_id,
                definition_revision=definition_revision,
                board_id=board_id,
                process_id=process_id,
                graph_sha256=graph_sha256,
                secret=secret,
            )
            raise BpmnNormativePublicOperationError(
                "bpmn_placement_token_chain_invalid",
                "An existing parent occurrence cannot be authorized by a prospective-parent token",
                occurrence_key=request.parent_occurrence_key,
            )
        parent_type = parent.effective_type
    else:
        if request.parent_placement_token is None:
            raise BpmnNormativePublicOperationError(
                "parent_occurrence_not_found",
                f"Parent occurrence {request.parent_occurrence_key!r} does not exist",
                occurrence_key=request.parent_occurrence_key,
            )
        parent_claims = _verify_token_context(
            request.parent_placement_token,
            definition_id=definition_id,
            definition_revision=definition_revision,
            board_id=board_id,
            process_id=process_id,
            graph_sha256=graph_sha256,
            secret=secret,
        )
        if (
            parent_claims.occurrence_key != request.parent_occurrence_key
            or parent_claims.occurrence_key == parent_claims.parent_occurrence_key
            or request.occurrence_key == request.parent_occurrence_key
            or parent_claims.parent_occurrence_key == request.occurrence_key
        ):
            raise BpmnNormativePublicOperationError(
                "bpmn_placement_token_chain_invalid",
                "The prospective-parent token does not establish the requested parent chain",
                occurrence_key=request.parent_occurrence_key,
            )
        parent_type = parent_claims.declared_type
        parent_token_sha256 = placement_token_sha256(
            request.parent_placement_token
        )

    placement = _resolve_active_placement(
        parent_type=parent_type,
        parent_key=request.parent_occurrence_key,
        element_name=request.element_name,
    )
    claims = BpmnPlacementTokenClaimsV1(
        definition_id=definition_id,
        definition_revision=definition_revision,
        board_id=board_id,
        process_id=process_id,
        graph_sha256=graph_sha256,
        occurrence_key=request.occurrence_key,
        parent_occurrence_key=request.parent_occurrence_key,
        element_name=request.element_name,
        declared_type=placement.declared_type,
        placement_sha256=placement_sha256(placement),
        parent_token_sha256=parent_token_sha256,
    )
    try:
        placement_token = issue_placement_token(claims, secret=secret)
    except ValueError as error:  # pragma: no cover - bounded claims invariant
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_invalid",
            "The server could not issue a bounded BPMN placement token",
        ) from error
    return BpmnNormativePlacementTemplateV1(
        definition_id=definition_id,
        definition_revision=definition_revision,
        board_id=board_id,
        board_revision=board_revision,
        process_id=process_id,
        graph_sha256=graph_sha256,
        occurrence_key=request.occurrence_key,
        parent_occurrence_key=request.parent_occurrence_key,
        placement=placement,
        placement_token=placement_token,
    )


def _public_batch_payload(
    operations: Sequence[BpmnPublicNormativeOperationV1],
    *,
    expected_graph_sha256: str,
) -> bytes:
    supported = (
        BpmnPublicInsertOccurrenceV1,
        BpmnPublicUpsertOccurrenceV1,
        BpmnPublicRemoveOccurrenceV1,
        BpmnPublicSetExternalQNameReferenceV1,
        BpmnSetAttributeV1,
        BpmnSetLocalReferenceV1,
        BpmnSetOrderedContentV1,
        BpmnRemoveAttributeV1,
    )
    payload_operations: list[dict[str, object]] = []
    for index, operation in enumerate(operations):
        if not isinstance(operation, supported):
            raise BpmnNormativePublicOperationError(
                "operation_type_unsupported",
                f"Unsupported public normative operation type {type(operation).__name__!r}",
                operation_index=index,
            )
        payload_operations.append(operation.model_dump(mode="json"))
    return json.dumps(
        {
            "expected_graph_sha256": expected_graph_sha256,
            "operations": payload_operations,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _verify_structural_token(
    state: _AuthorityState,
    operation: (
        BpmnPublicInsertOccurrenceV1
        | BpmnPublicUpsertOccurrenceV1
        | BpmnPublicRemoveOccurrenceV1
    ),
    *,
    definition_id: UUID,
    definition_revision: int,
    board_id: UUID,
    process_id: UUID,
    graph_sha256: str,
    secret: str,
    operation_index: int,
) -> BpmnSchemaPlacementV1:
    claims = _verify_token_context(
        operation.placement_token,
        definition_id=definition_id,
        definition_revision=definition_revision,
        board_id=board_id,
        process_id=process_id,
        graph_sha256=graph_sha256,
        secret=secret,
        operation_index=operation_index,
    )
    if (
        claims.occurrence_key != operation.occurrence_key
        or claims.parent_occurrence_key != operation.parent_key
    ):
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_mismatch",
            "The BPMN placement token does not identify this structural operation",
            operation_index=operation_index,
            occurrence_key=operation.occurrence_key,
        )
    parent = state.require_parent(
        operation.parent_key,
        operation_index=operation_index,
        token_claims=claims,
    )
    if parent.prospective_token_sha256 is None:
        if claims.parent_token_sha256 is not None:
            raise BpmnNormativePublicOperationError(
                "bpmn_placement_token_chain_invalid",
                "A persisted parent must not carry prospective-parent authority",
                operation_index=operation_index,
                occurrence_key=parent.key,
            )
    elif claims.parent_token_sha256 != parent.prospective_token_sha256:
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_token_chain_invalid",
            "The placement token is not chained to the exact earlier parent token",
            operation_index=operation_index,
            occurrence_key=parent.key,
        )
    active = _resolve_active_placement(
        parent_type=parent.effective_type,
        parent_key=parent.key,
        element_name=claims.element_name,
        operation_index=operation_index,
    )
    if (
        claims.declared_type != active.declared_type
        or claims.placement_sha256 != placement_sha256(active)
    ):
        raise BpmnNormativePublicOperationError(
            "bpmn_placement_authority_mismatch",
            "The signed placement no longer matches the exact active pinned-schema authority",
            operation_index=operation_index,
            occurrence_key=operation.occurrence_key,
        )
    return active


def _enforce_compiled_batch_caps(
    document: BpmnNormativeDocumentV1,
    batch: BpmnNormativeOperationBatchV1,
) -> None:
    encoded_bytes = len(batch.model_dump_json().encode("utf-8"))
    if encoded_bytes > MAX_NORMATIVE_BATCH_ENCODED_BYTES:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_encoded_bytes_exceeded",
            f"The compiled operation envelope exceeds {MAX_NORMATIVE_BATCH_ENCODED_BYTES} bytes",
        )
    reference_targets = sum(
        len(operation.target_occurrence_keys)
        if isinstance(operation, BpmnSetLocalReferenceV1)
        else len(operation.targets)
        if isinstance(operation, BpmnSetExternalQNameReferenceV1)
        else 0
        for operation in batch.operations
    )
    if reference_targets > MAX_NORMATIVE_BATCH_REFERENCE_TARGETS:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_reference_limit_exceeded",
            f"The compiled batch exceeds {MAX_NORMATIVE_BATCH_REFERENCE_TARGETS} reference targets",
        )
    text_segments = sum(
        len(operation.segments)
        for operation in batch.operations
        if isinstance(operation, BpmnSetOrderedContentV1)
    )
    if text_segments > MAX_NORMATIVE_BATCH_TEXT_SEGMENTS:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_text_segment_limit_exceeded",
            f"The compiled batch exceeds {MAX_NORMATIVE_BATCH_TEXT_SEGMENTS} text segments",
        )
    value_bytes = 0
    for operation in batch.operations:
        if isinstance(operation, BpmnSetAttributeV1):
            value_bytes += len(operation.lexical.encode("utf-8"))
        elif isinstance(operation, BpmnSetOrderedContentV1):
            value_bytes += sum(
                len(segment.text.encode("utf-8"))
                for segment in operation.segments
                if segment.text is not None
            )
        if value_bytes > MAX_NORMATIVE_BATCH_VALUE_BYTES:
            raise BpmnNormativePublicOperationError(
                "normative_operation_batch_value_bytes_exceeded",
                f"The compiled batch exceeds {MAX_NORMATIVE_BATCH_VALUE_BYTES} scalar bytes",
            )
    by_key = {occurrence.key: occurrence for occurrence in document.occurrences}
    descendant_sizes: dict[str, int] = {}

    def descendant_size(root_key: str) -> int:
        cached = descendant_sizes.get(root_key)
        if cached is not None:
            return cached
        root = by_key.get(root_key)
        if root is None:
            return 1
        seen: set[str] = set()
        stack = [root.key]
        while stack:
            key = stack.pop()
            if key in seen:
                continue
            seen.add(key)
            occurrence = by_key.get(key)
            if occurrence is not None:
                stack.extend(occurrence.child_keys)
        descendant_sizes[root_key] = len(seen)
        return len(seen)

    structural_touches = sum(
        descendant_size(operation.occurrence_key)
        if isinstance(operation, BpmnRemoveOccurrenceV1)
        else 1
        if isinstance(operation, (BpmnInsertOccurrenceV1, BpmnUpsertOccurrenceV1))
        else 0
        for operation in batch.operations
    )
    work_items = (
        len(batch.operations)
        + reference_targets
        + text_segments
        + structural_touches
    )
    if work_items > MAX_NORMATIVE_BATCH_WORK_ITEMS:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_work_limit_exceeded",
            f"The compiled batch exceeds {MAX_NORMATIVE_BATCH_WORK_ITEMS} work items",
        )


def _route_shape(
    document: BpmnProcessDocument,
    key: str,
    *,
    participant: bool = False,
) -> BpmnDiagramShapeSpec:
    diagram = document.diagram
    if diagram is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_di_projection_missing",
            "The governed BPMN projection has no diagram geometry",
        )
    preferred_kinds = (
        ("participant", "element", "canvas_root")
        if participant
        else ("element", "participant", "canvas_root")
    )
    for kind in preferred_kinds:
        match = next(
            (
                shape for shape in diagram.shapes
                if shape.key == key and shape.shape_kind == kind
            ),
            None,
        )
        if match is not None:
            return match
    node = next((item for item in document.nodes if item.key == key), None)
    if node is not None and node.io_owner_key:
        return _route_shape(document, node.io_owner_key)
    raise BpmnNormativePublicOperationError(
        "bpmn_di_edge_endpoint_shape_missing",
        f"BPMN DI endpoint {key!r} has no governed shape geometry",
    )


def _shape_anchor_point(
    shape: BpmnDiagramShapeSpec,
    side: str,
    offset: float,
    *,
    node_type: str | None = None,
) -> tuple[float, float]:
    radius_x = shape.width / 2
    radius_y = shape.height / 2
    centre_x = shape.x + radius_x
    centre_y = shape.y + radius_y
    event_types = {
        "bpmnStartEvent",
        "bpmnIntermediateEvent",
        "bpmnBoundaryEvent",
        "bpmnEndEvent",
    }
    if node_type in event_types:
        if side in {"top", "bottom"}:
            x = shape.x + shape.width * offset
            normalized_x = (x - centre_x) / radius_x
            y_distance = radius_y * sqrt(max(0.0, 1 - normalized_x * normalized_x))
            return x, centre_y + (y_distance if side == "bottom" else -y_distance)
        y = shape.y + shape.height * offset
        normalized_y = (y - centre_y) / radius_y
        x_distance = radius_x * sqrt(max(0.0, 1 - normalized_y * normalized_y))
        return centre_x + (x_distance if side == "right" else -x_distance), y
    if node_type == "bpmnGateway":
        # Each cardinal port owns one half-perimeter sector.  Mapping the
        # public .25/.5/.75 offsets into .375/.5/.625 on the corresponding
        # bounding-box axis keeps the midpoint at the cardinal vertex while
        # producing twelve distinct anchors around the diamond.
        axis_offset = 0.25 + 0.5 * offset
        if side in {"top", "bottom"}:
            x = shape.x + shape.width * axis_offset
            y_distance = radius_y * (
                1 - min(1.0, abs(x - centre_x) / radius_x)
            )
            return x, centre_y + (y_distance if side == "bottom" else -y_distance)
        y = shape.y + shape.height * axis_offset
        x_distance = radius_x * (
            1 - min(1.0, abs(y - centre_y) / radius_y)
        )
        return centre_x + (x_distance if side == "right" else -x_distance), y
    if side == "left":
        return shape.x, shape.y + shape.height * offset
    if side == "right":
        return shape.x + shape.width, shape.y + shape.height * offset
    if side == "top":
        return shape.x + shape.width * offset, shape.y
    return shape.x + shape.width * offset, shape.y + shape.height


def _boundary_activity_side(
    activity: BpmnDiagramShapeSpec,
    boundary: BpmnDiagramShapeSpec,
) -> str:
    """Return the Activity edge currently straddled by a boundary event."""

    centre_x = boundary.x + boundary.width / 2
    centre_y = boundary.y + boundary.height / 2
    distances = (
        ("top", abs(centre_y - activity.y)),
        ("right", abs(centre_x - (activity.x + activity.width))),
        ("bottom", abs(centre_y - (activity.y + activity.height))),
        ("left", abs(centre_x - activity.x)),
    )
    return min(distances, key=lambda item: item[1])[0]


def _outward_stub(
    point: tuple[float, float],
    side: str,
    *,
    distance: float = 24.0,
) -> tuple[float, float]:
    if side == "left":
        return point[0] - distance, point[1]
    if side == "right":
        return point[0] + distance, point[1]
    if side == "top":
        return point[0], point[1] - distance
    return point[0], point[1] + distance


def _boundary_safe_route_waypoints(
    source_point: tuple[float, float],
    source_side: str,
    target_point: tuple[float, float],
    target_side: str,
    *,
    boundary_is_source: bool,
    boundary_activity: BpmnDiagramShapeSpec | None = None,
    horizontal_clearance: tuple[float, float] | None = None,
) -> list[dict[str, float]]:
    """Create an orthogonal corridor that first clears the attached Activity."""

    source_stub = _outward_stub(source_point, source_side)
    target_stub = _outward_stub(target_point, target_side)
    if (
        boundary_is_source
        and boundary_activity is not None
        and source_side in {"top", "bottom"}
        and boundary_activity.x <= target_stub[0] <= boundary_activity.x + boundary_activity.width
        and (
            source_side == "top" and target_stub[1] > boundary_activity.y
            or source_side == "bottom"
            and target_stub[1] < boundary_activity.y + boundary_activity.height
        )
    ):
        activity_centre_x = boundary_activity.x + boundary_activity.width / 2
        if horizontal_clearance is not None:
            # Use the left outside corridor consistently. It stays clear of
            # the common left-to-right activity spine and of timeout targets'
            # right-side continuation routes.
            corridor_x = horizontal_clearance[0]
        else:
            corridor_x = (
                boundary_activity.x + boundary_activity.width + 24
                if target_stub[0] >= activity_centre_x
                else boundary_activity.x - 24
            )
        points = _without_redundant_collinear_points([
            source_point,
            source_stub,
            (corridor_x, source_stub[1]),
            (corridor_x, target_stub[1]),
            target_stub,
            target_point,
        ])
        return [{"x": x, "y": y} for x, y in points[1:-1]]
    if boundary_is_source:
        elbow = (
            (source_stub[0], target_stub[1])
            if source_side in {"left", "right"}
            else (target_stub[0], source_stub[1])
        )
    else:
        elbow = (
            (source_stub[0], target_stub[1])
            if target_side in {"top", "bottom"}
            else (target_stub[0], source_stub[1])
        )
    points = _without_redundant_collinear_points(
        [source_point, source_stub, elbow, target_stub, target_point]
    )
    return [{"x": x, "y": y} for x, y in points[1:-1]]


def _route_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return format(value, ".6f").rstrip("0").rstrip(".")


def _without_serialized_duplicate_points(
    points: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Drop points that become equal at canonical XML precision."""

    result: list[tuple[float, float]] = []
    previous: tuple[str, str] | None = None
    for point in points:
        serialized = (_route_number(point[0]), _route_number(point[1]))
        if serialized == previous:
            continue
        result.append(point)
        previous = serialized
    return result


def _expand_elbow_route(
    start: tuple[float, float],
    anchors: Sequence[tuple[float, float]],
    *,
    preserve_anchors: bool = False,
) -> list[tuple[float, float]]:
    """Expand free anchors while simplifying compiler-generated elbows only."""

    expanded: list[tuple[tuple[float, float], bool]] = [(start, True)]
    current = start
    for index, anchor in enumerate(anchors):
        if current[0] != anchor[0] and current[1] != anchor[1]:
            expanded.append(((anchor[0], current[1]), False))
        expanded.append((
            anchor,
            preserve_anchors or index == len(anchors) - 1,
        ))
        current = anchor

    simplified: list[tuple[tuple[float, float], bool]] = []
    for point, protected in expanded:
        if simplified and simplified[-1][0] == point:
            if protected and not simplified[-1][1]:
                simplified[-1] = (point, True)
            continue
        while len(simplified) >= 2:
            first, middle = simplified[-2][0], simplified[-1][0]
            if simplified[-1][1]:
                break
            forward_vertical = (
                first[0] == middle[0] == point[0]
                and (middle[1] - first[1]) * (point[1] - middle[1]) >= 0
            )
            forward_horizontal = (
                first[1] == middle[1] == point[1]
                and (middle[0] - first[0]) * (point[0] - middle[0]) >= 0
            )
            if not (forward_vertical or forward_horizontal):
                break
            simplified.pop()
        simplified.append((point, protected))
    return [point for point, _protected in simplified]


def _without_redundant_collinear_points(
    points: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    simplified: list[tuple[float, float]] = []
    for point in points:
        if simplified and simplified[-1] == point:
            continue
        while len(simplified) >= 2:
            first, middle = simplified[-2], simplified[-1]
            collinear_vertical = first[0] == middle[0] == point[0]
            collinear_horizontal = first[1] == middle[1] == point[1]
            if not (collinear_vertical or collinear_horizontal):
                break
            simplified.pop()
        simplified.append(point)
    return simplified


def compile_public_di_edge_route_operations(
    document: BpmnProcessDocument,
    operations: Sequence[BpmnPublicSetDiEdgeRouteV1],
    *,
    expected_graph_sha256: str,
    _verified_graph_sha256: str | None = None,
    preserve_straight_routes: frozenset[str] = frozenset(),
) -> BpmnNormativeOperationBatchV1:
    """Lower endpoint-stable route intents to exact DI waypoint graph edits."""

    normative = document.normative_document
    if normative is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_authority_missing",
            "A governed DI route mutation requires normative occurrence authority",
        )
    graph_sha256 = _require_current_graph(normative, expected_graph_sha256, verified_graph_sha256=_verified_graph_sha256)
    if not operations:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_empty",
            "A normative authoring batch must contain at least one operation",
        )
    occurrence_by_key = {item.key: item for item in normative.occurrences}
    next_occurrence_number = max(
        int(item.key.removeprefix("occ_")) for item in normative.occurrences
    ) + 1
    compiled: list[BpmnNormativeGraphOperationV1] = []
    attribute_x = BpmnExpandedNameV1(local_name="x")
    attribute_y = BpmnExpandedNameV1(local_name="y")
    node_types = {item.key: item.node_type for item in document.nodes}

    def allocate_key() -> str:
        nonlocal next_occurrence_number
        if next_occurrence_number > 99_999_999:
            raise BpmnNormativePublicOperationError(
                "normative_occurrence_limit_exceeded",
                "No bounded normative occurrence key remains for DI waypoints",
            )
        value = f"occ_{next_occurrence_number:08d}"
        next_occurrence_number += 1
        return value

    for operation_index, operation in enumerate(operations):
        flow = next(
            (item for item in document.flows if item.key == operation.semantic_edge_key),
            None,
        )
        link = next(
            (
                item for item in document.conversation_links
                if item.key == operation.semantic_edge_key
            ),
            None,
        )
        if flow is None and link is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_di_edge_not_found",
                f"Governed BPMN DI edge {operation.semantic_edge_key!r} was not found",
                operation_index=operation_index,
            )
        source_key = flow.source_key if flow is not None else link.participant_key
        target_key = flow.target_key if flow is not None else link.conversation_key
        source_shape = _route_shape(
            document,
            source_key,
            participant=link is not None,
        )
        target_shape = _route_shape(document, target_key)
        source_point = _shape_anchor_point(
            source_shape,
            operation.source_side,
            float(operation.source_offset),
            node_type=node_types.get(source_shape.key),
        )
        target_point = _shape_anchor_point(
            target_shape,
            operation.target_side,
            float(operation.target_offset),
            node_type=node_types.get(target_shape.key),
        )
        if source_point == target_point:
            # Touching shapes can make the requested source and target anchors
            # coincide. BPMN DI still requires a real, two-point edge, so move
            # the target contact a tiny deterministic distance along the same
            # boundary before constructing the orthogonal route.
            target_offset = float(operation.target_offset)
            adjusted_target_offset = (
                target_offset + 0.01
                if target_offset <= 0.98
                else target_offset - 0.01
            )
            target_point = _shape_anchor_point(
                target_shape,
                operation.target_side,
                adjusted_target_offset,
                node_type=node_types.get(target_shape.key),
            )
        if operation.semantic_edge_key in preserve_straight_routes:
            edge = next(item for item in document.diagram.edges if item.key == operation.semantic_edge_key)
            points = [source_point, *((point.x, point.y) for point in edge.waypoints), target_point]
        elif operation.waypoints:
            points = _expand_elbow_route(
                source_point,
                [
                    *((point.x, point.y) for point in operation.waypoints),
                    target_point,
                ],
                preserve_anchors=True,
            )
        elif (
            operation.source_side,
            operation.target_side,
        ) in {("top", "bottom"), ("bottom", "top")}:
            middle_y = (source_point[1] + target_point[1]) / 2
            points = _expand_elbow_route(source_point, [
                (source_point[0], middle_y),
                (target_point[0], middle_y),
                target_point,
            ])
        else:
            middle_x = (source_point[0] + target_point[0]) / 2
            points = _expand_elbow_route(source_point, [
                (middle_x, source_point[1]),
                (middle_x, target_point[1]),
                target_point,
            ])
        points = _without_serialized_duplicate_points(points)

        edge_bindings = [
            binding for binding in document.normative_projection_bindings
            if binding.native_kind == "edge"
            and binding.native_key == operation.semantic_edge_key
        ]
        waypoint_bindings = sorted(
            (
                binding for binding in document.normative_projection_bindings
                if binding.native_kind == "waypoint"
                and binding.native_key == operation.semantic_edge_key
            ),
            key=lambda binding: binding.ordinal,
        )
        if len(edge_bindings) != 1 or len(waypoint_bindings) < 2:
            raise BpmnNormativePublicOperationError(
                "bpmn_di_edge_binding_invalid",
                "The governed BPMN DI edge lacks exact edge/waypoint authority bindings",
                operation_index=operation_index,
            )
        if [item.ordinal for item in waypoint_bindings] != list(range(len(waypoint_bindings))):
            raise BpmnNormativePublicOperationError(
                "bpmn_di_edge_binding_invalid",
                "The governed BPMN DI waypoint authority is not contiguous",
                operation_index=operation_index,
            )
        edge_occurrence = occurrence_by_key.get(edge_bindings[0].occurrence_key)
        waypoint_occurrences = [
            occurrence_by_key.get(binding.occurrence_key)
            for binding in waypoint_bindings
        ]
        if edge_occurrence is None or any(item is None for item in waypoint_occurrences):
            raise BpmnNormativePublicOperationError(
                "bpmn_di_edge_binding_invalid",
                "The governed BPMN DI route bindings reference missing occurrences",
                operation_index=operation_index,
            )
        exact_waypoints = [item for item in waypoint_occurrences if item is not None]
        if any(
            item.parent_key != edge_occurrence.key or item.compositor is None
            for item in exact_waypoints
        ):
            raise BpmnNormativePublicOperationError(
                "bpmn_di_edge_binding_invalid",
                "The governed BPMN DI waypoints are not direct schema-bound edge children",
                operation_index=operation_index,
            )
        first_index = min(item.sibling_index for item in exact_waypoints)
        template = exact_waypoints[0]
        placement = BpmnSchemaPlacementV1(
            element_name=template.name,
            declared_type=template.declared_type,
            binding=template.compositor,
        )

        # Keep stable waypoint occurrence identities wherever the route arity
        # permits.  Besides producing a smaller, more auditable graph delta,
        # this keeps ordinary multi-edge reset/layout batches comfortably
        # inside the exact normative-operation cap.
        shared_count = min(len(exact_waypoints), len(points))
        for item, (x, y) in zip(
            exact_waypoints[:shared_count],
            points[:shared_count],
            strict=True,
        ):
            for name, value in ((attribute_x, x), (attribute_y, y)):
                lexical = _route_number(value)
                current = next(
                    (
                        attribute.value.lexical
                        for attribute in item.attributes
                        if attribute.name == name
                    ),
                    None,
                )
                if current != lexical:
                    compiled.append(BpmnSetAttributeV1(
                        occurrence_key=item.key,
                        name=name,
                        lexical=lexical,
                    ))

        for item in reversed(exact_waypoints[shared_count:]):
            compiled.append(BpmnRemoveOccurrenceV1(
                occurrence_key=item.key,
                parent_key=edge_occurrence.key,
                placement=BpmnSchemaPlacementV1(
                    element_name=item.name,
                    declared_type=item.declared_type,
                    binding=item.compositor,
                ),
            ))
        for ordinal, (x, y) in enumerate(
            points[shared_count:],
            start=shared_count,
        ):
            occurrence_key = allocate_key()
            compiled.extend((
                BpmnInsertOccurrenceV1(
                    occurrence_key=occurrence_key,
                    parent_key=edge_occurrence.key,
                    sibling_index=first_index + ordinal,
                    placement=placement,
                    preferred_prefix=template.preferred_prefix,
                ),
                BpmnSetAttributeV1(
                    occurrence_key=occurrence_key,
                    name=attribute_x,
                    lexical=_route_number(x),
                ),
                BpmnSetAttributeV1(
                    occurrence_key=occurrence_key,
                    name=attribute_y,
                    lexical=_route_number(y),
                ),
            ))

    try:
        batch = BpmnNormativeOperationBatchV1(
            expected_graph_sha256=graph_sha256,
            operations=compiled,
        )
    except (ValidationError, ValueError) as error:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_operation_limit_exceeded",
            "The compiled DI route edits exceed the normative operation boundary",
        ) from error
    _enforce_compiled_batch_caps(normative, batch)
    return batch


def compile_public_flow_reconnection_operation(
    document: BpmnProcessDocument,
    operation: BpmnPublicRewireFlowV1,
    *,
    expected_graph_sha256: str,
) -> BpmnNormativeOperationBatchV1:
    """Lower one endpoint change and its DI route into one atomic graph batch."""

    normative = document.normative_document
    if normative is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_authority_missing",
            "A governed BPMN connector reattachment requires normative occurrence authority",
        )
    graph_sha256 = _require_current_graph(normative, expected_graph_sha256)
    flow = next(
        (item for item in document.flows if item.key == operation.semantic_edge_key),
        None,
    )
    if flow is None or flow.flow_kind not in {"sequence", "association"}:
        raise BpmnNormativePublicOperationError(
            "bpmn_flow_reconnection_unsupported",
            "Only governed sequence and association flows can be reattached",
        )
    if operation.source_node_key == operation.target_node_key:
        raise BpmnNormativePublicOperationError(
            "bpmn_flow_reconnection_invalid",
            "A BPMN connector must join two different flow nodes",
        )
    node_keys = {item.key for item in document.nodes}
    if operation.source_node_key not in node_keys or operation.target_node_key not in node_keys:
        raise BpmnNormativePublicOperationError(
            "bpmn_flow_reconnection_invalid",
            "Both BPMN connector endpoints must be flow nodes in this process",
        )

    bindings = document.normative_projection_bindings

    def unique_binding(kind: str, native_key: str):
        matches = [
            item for item in bindings
            if item.native_kind == kind and item.native_key == native_key
        ]
        if len(matches) != 1:
            raise BpmnNormativePublicOperationError(
                "bpmn_flow_reconnection_binding_invalid",
                f"Governed BPMN element {native_key!r} lacks one exact {kind} binding",
            )
        return matches[0]

    flow_binding = unique_binding("flow", flow.key)
    source_binding = unique_binding("node", operation.source_node_key)
    target_binding = unique_binding("node", operation.target_node_key)
    reference_operations: list[BpmnNormativeGraphOperationV1] = []
    for attribute_name, target_binding in (
        ("sourceRef", source_binding),
        ("targetRef", target_binding),
    ):
        reference_operations.append(BpmnSetLocalReferenceV1(
            occurrence_key=flow_binding.occurrence_key,
            slot=BpmnValueSlotV1(
                kind="attribute",
                attribute_name=BpmnExpandedNameV1(local_name=attribute_name),
            ),
            target_occurrence_keys=[target_binding.occurrence_key],
        ))

    rewired_flow = flow.model_copy(update={
        "source_key": operation.source_node_key,
        "target_key": operation.target_node_key,
    })
    routed_document = document.model_copy(update={
        "flows": [rewired_flow if item.key == flow.key else item for item in document.flows],
    })
    route_batch = compile_public_di_edge_route_operations(
        routed_document,
        [BpmnPublicSetDiEdgeRouteV1(
            semantic_edge_key=operation.semantic_edge_key,
            source_side=operation.source_side,
            source_offset=operation.source_offset,
            target_side=operation.target_side,
            target_offset=operation.target_offset,
            waypoints=operation.waypoints,
        )],
        expected_graph_sha256=graph_sha256,
    )
    try:
        batch = BpmnNormativeOperationBatchV1(
            expected_graph_sha256=graph_sha256,
            operations=[*reference_operations, *route_batch.operations],
        )
    except (ValidationError, ValueError) as error:  # pragma: no cover - typed boundary
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_invalid",
            "The compiled BPMN connector reattachment is invalid",
        ) from error
    _enforce_compiled_batch_caps(normative, batch)
    return batch


def compile_public_element_removal_operations(
    document: BpmnProcessDocument,
    operations: Sequence[BpmnPublicRemoveElementV1],
    *,
    expected_graph_sha256: str,
) -> BpmnNormativeOperationBatchV1:
    """Lower ordinary BPMN element deletion to exact semantic and DI edits."""

    normative = document.normative_document
    if normative is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_authority_missing",
            "Governed BPMN deletion requires normative occurrence authority",
        )
    graph_sha256 = _require_current_graph(normative, expected_graph_sha256)
    if not operations:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_empty",
            "A normative authoring batch must contain at least one operation",
        )

    occurrence_by_key = {item.key: item for item in normative.occurrences}
    bindings = document.normative_projection_bindings
    node_keys = {item.key for item in document.nodes}
    flow_keys = {item.key for item in document.flows}
    root_keys: set[str] = set()

    def unique_binding(kind: str, native_key: str, *, operation_index: int) -> str:
        matches = [
            item.occurrence_key for item in bindings
            if item.native_kind == kind and item.native_key == native_key
        ]
        if len(matches) != 1 or matches[0] not in occurrence_by_key:
            raise BpmnNormativePublicOperationError(
                "bpmn_element_removal_binding_invalid",
                f"Governed BPMN element {native_key!r} lacks one exact {kind} binding",
                operation_index=operation_index,
            )
        return matches[0]

    for operation_index, operation in enumerate(operations):
        semantic_kind, diagram_kind, available = (
            ("node", "shape", node_keys)
            if operation.element_kind == "node"
            else ("flow", "edge", flow_keys)
        )
        if operation.semantic_element_key not in available:
            raise BpmnNormativePublicOperationError(
                "bpmn_element_removal_not_found",
                f"Governed BPMN {operation.element_kind} {operation.semantic_element_key!r} was not found",
                operation_index=operation_index,
            )
        root_keys.add(unique_binding(
            semantic_kind,
            operation.semantic_element_key,
            operation_index=operation_index,
        ))
        root_keys.add(unique_binding(
            diagram_kind,
            operation.semantic_element_key,
            operation_index=operation_index,
        ))

    def subtree_keys(root_key: str) -> set[str]:
        found: set[str] = set()
        stack = [root_key]
        while stack:
            key = stack.pop()
            if key in found:
                continue
            occurrence = occurrence_by_key.get(key)
            if occurrence is None:
                raise BpmnNormativePublicOperationError(
                    "bpmn_element_removal_binding_invalid",
                    "A governed BPMN deletion binding references a missing occurrence",
                )
            found.add(key)
            stack.extend(occurrence.child_keys)
        return found

    deleted_keys = set().union(*(subtree_keys(key) for key in root_keys))

    # A removed group's own stage value (categoryValue), and a category it
    # leaves empty, are removed with it. Values still used elsewhere remain.
    group_name = f"{{{BPMN_MODEL_NS}}}group"
    value_keys = {
        target
        for key in root_keys
        if occurrence_by_key[key].name.clark_name == group_name
        for attribute in occurrence_by_key[key].attributes
        if attribute.name.namespace == "" and attribute.name.local_name == "categoryValueRef"
        for target in attribute.value.resolved_occurrence_keys
        if target in occurrence_by_key
    }

    def referenced_outside(target: str) -> bool:
        return any(
            (occurrence.text is not None and target in occurrence.text.resolved_occurrence_keys)
            or any(target in attribute.value.resolved_occurrence_keys for attribute in occurrence.attributes)
            for occurrence in normative.occurrences
            if occurrence.key not in deleted_keys
        )

    orphaned_values = {key for key in value_keys if not referenced_outside(key)}
    value_name = f"{{{BPMN_MODEL_NS}}}categoryValue"
    for category_key in {occurrence_by_key[key].parent_key for key in orphaned_values}:
        category = occurrence_by_key.get(category_key) if category_key else None
        values = [
            child for child in (category.child_keys if category else [])
            if occurrence_by_key[child].name.clark_name == value_name
        ]
        if category is not None and values and set(values) <= orphaned_values:
            root_keys.add(category.key)
            orphaned_values.difference_update(values)
    root_keys.update(orphaned_values)
    deleted_keys = set().union(*(subtree_keys(key) for key in root_keys))

    # Text-valued references such as lane flowNodeRef elements cannot be left
    # empty. Remove those occurrence roots when all of their targets disappear.
    for occurrence in normative.occurrences:
        if occurrence.key in deleted_keys or occurrence.text is None:
            continue
        targets = occurrence.text.resolved_occurrence_keys
        if targets and any(key in deleted_keys for key in targets):
            retained = [key for key in targets if key not in deleted_keys]
            if not retained:
                root_keys.add(occurrence.key)
                deleted_keys.update(subtree_keys(occurrence.key))

    compiled: list[BpmnNormativeGraphOperationV1] = []
    for occurrence in normative.occurrences:
        if occurrence.key in deleted_keys:
            continue
        for attribute in occurrence.attributes:
            targets = attribute.value.resolved_occurrence_keys
            if not targets or not any(key in deleted_keys for key in targets):
                continue
            retained = [key for key in targets if key not in deleted_keys]
            if retained:
                compiled.append(BpmnSetLocalReferenceV1(
                    occurrence_key=occurrence.key,
                    slot=BpmnValueSlotV1(
                        kind="attribute",
                        attribute_name=attribute.name,
                        attribute_preferred_prefix=attribute.preferred_prefix,
                    ),
                    target_occurrence_keys=retained,
                ))
            else:
                compiled.append(BpmnRemoveAttributeV1(
                    occurrence_key=occurrence.key,
                    name=attribute.name,
                ))
        if occurrence.text is not None:
            targets = occurrence.text.resolved_occurrence_keys
            retained = [key for key in targets if key not in deleted_keys]
            if targets and len(retained) != len(targets) and retained:
                compiled.append(BpmnSetLocalReferenceV1(
                    occurrence_key=occurrence.key,
                    slot=BpmnValueSlotV1(kind="text"),
                    target_occurrence_keys=retained,
                ))

    roots = sorted(
        (occurrence_by_key[key] for key in root_keys),
        key=lambda item: (-item.depth, item.key),
    )
    for occurrence in roots:
        if occurrence.parent_key is None or occurrence.compositor is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_element_removal_binding_invalid",
                "A governed BPMN element deletion cannot remove the document root",
            )
        compiled.append(BpmnRemoveOccurrenceV1(
            occurrence_key=occurrence.key,
            parent_key=occurrence.parent_key,
            placement=BpmnSchemaPlacementV1(
                element_name=occurrence.name,
                declared_type=occurrence.declared_type,
                binding=occurrence.compositor,
            ),
        ))

    try:
        batch = BpmnNormativeOperationBatchV1(
            expected_graph_sha256=graph_sha256,
            operations=compiled,
        )
    except (ValidationError, ValueError) as error:  # pragma: no cover - typed boundary
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_invalid",
            "The compiled BPMN element deletion is invalid",
        ) from error
    _enforce_compiled_batch_caps(normative, batch)
    return batch


def compile_public_di_shape_operations(
    document: BpmnProcessDocument,
    operations: Sequence[BpmnPublicMoveDiShapeV1 | BpmnPublicDetachBoundaryEventV1],
    *,
    expected_graph_sha256: str,
    _verified_graph_sha256: str | None = None,
    automatic_route_keys: frozenset[str] = frozenset(),
) -> BpmnNormativeOperationBatchV1:
    """Lower governed shape moves and boundary detaches to exact graph edits."""

    normative = document.normative_document
    if normative is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_authority_missing",
            "A governed BPMN shape mutation requires normative occurrence authority",
        )
    graph_sha256 = _require_current_graph(normative, expected_graph_sha256, verified_graph_sha256=_verified_graph_sha256)
    if not operations:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_empty",
            "A normative authoring batch must contain at least one operation",
        )
    occurrence_by_key = {item.key: item for item in normative.occurrences}
    nodes_by_key = {item.key: item for item in document.nodes}
    lanes_by_key = {item.key: item for item in document.lanes}
    bindings = document.normative_projection_bindings
    compiled: list[BpmnNormativeGraphOperationV1] = []
    replaced_boundary_keys: set[str] = set()
    moved_geometry = {
        operation.semantic_node_key: operation
        for operation in operations
    }

    def unique_binding(kind: str, native_key: str, *, operation_index: int):
        matches = [
            item for item in bindings
            if item.native_kind == kind and item.native_key == native_key
        ]
        if len(matches) != 1:
            raise BpmnNormativePublicOperationError(
                f"bpmn_di_{kind}_binding_invalid",
                f"Governed BPMN element {native_key!r} does not have one exact {kind} binding",
                operation_index=operation_index,
            )
        return matches[0]

    def restore_content(occurrence, child_keys: list[str]) -> None:
        leading = (
            occurrence.text.lexical
            if occurrence.text is not None
            and occurrence.text.kind not in {"QName", "IDREF", "IDREFS"}
            else None
        )
        segments = [BpmnOrderedTextSegmentV1(text=leading)]
        segments.extend(
            BpmnOrderedTextSegmentV1(
                after_child_key=child_key,
                text=occurrence_by_key[child_key].tail,
            )
            for child_key in child_keys
        )
        if leading is not None or any(item.text is not None for item in segments[1:]):
            compiled.append(BpmnSetOrderedContentV1(
                occurrence_key=occurrence.key,
                segments=segments,
            ))
        if occurrence.text is not None and occurrence.text.kind in {"QName", "IDREF", "IDREFS"}:
            slot = BpmnValueSlotV1(kind="text")
            if occurrence.text.resolved_occurrence_keys:
                compiled.append(BpmnSetLocalReferenceV1(
                    occurrence_key=occurrence.key,
                    slot=slot,
                    target_occurrence_keys=list(occurrence.text.resolved_occurrence_keys),
                ))
            elif occurrence.text.external_targets:
                compiled.append(BpmnSetExternalQNameReferenceV1(
                    occurrence_key=occurrence.key,
                    slot=slot,
                    targets=list(occurrence.text.external_targets),
                ))

    def replace_boundary_event(semantic_key: str, *, operation_index: int) -> None:
        native = nodes_by_key.get(semantic_key)
        if native is None or native.node_type != "bpmnBoundaryEvent" or not native.attached_to_key:
            raise BpmnNormativePublicOperationError(
                "bpmn_boundary_event_not_attached",
                f"BPMN element {semantic_key!r} is not an attached boundary event",
                operation_index=operation_index,
            )
        binding = unique_binding("node", semantic_key, operation_index=operation_index)
        root = occurrence_by_key.get(binding.occurrence_key)
        if root is None or root.parent_key is None or root.compositor is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_boundary_event_binding_invalid",
                "The governed boundary event occurrence binding is incomplete",
                operation_index=operation_index,
            )
        parent = occurrence_by_key.get(root.parent_key)
        if parent is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_boundary_event_binding_invalid",
                "The governed boundary event parent occurrence is missing",
                operation_index=operation_index,
            )

        subtree: list[object] = []
        stack = [root.key]
        while stack:
            key = stack.pop()
            occurrence = occurrence_by_key[key]
            subtree.append(occurrence)
            stack.extend(reversed(occurrence.child_keys))

        compiled.append(BpmnRemoveOccurrenceV1(
            occurrence_key=root.key,
            parent_key=parent.key,
            placement=BpmnSchemaPlacementV1(
                element_name=root.name,
                declared_type=root.declared_type,
                binding=root.compositor,
            ),
        ))
        root_placement = _resolve_active_placement(
            parent_type=parent.effective_type,
            parent_key=parent.key,
            element_name=BpmnExpandedNameV1(
                namespace=BPMN_MODEL_NS,
                local_name="intermediateCatchEvent",
            ),
            operation_index=operation_index,
        )
        placements: dict[str, BpmnSchemaPlacementV1] = {root.key: root_placement}
        compiled.append(BpmnInsertOccurrenceV1(
            occurrence_key=root.key,
            parent_key=parent.key,
            sibling_index=root.sibling_index,
            placement=root_placement,
            preferred_prefix=root.preferred_prefix,
        ))
        for occurrence in subtree[1:]:
            assert occurrence.parent_key is not None
            parent_placement = placements[occurrence.parent_key]
            placement = _resolve_active_placement(
                parent_type=parent_placement.declared_type,
                parent_key=occurrence.parent_key,
                element_name=occurrence.name,
                operation_index=operation_index,
            )
            placements[occurrence.key] = placement
            compiled.append(BpmnInsertOccurrenceV1(
                occurrence_key=occurrence.key,
                parent_key=occurrence.parent_key,
                sibling_index=occurrence.sibling_index,
                placement=placement,
                preferred_prefix=occurrence.preferred_prefix,
            ))

        for occurrence in subtree:
            for attribute in occurrence.attributes:
                if occurrence.key == root.key and attribute.name.local_name in {
                    "attachedToRef", "cancelActivity",
                }:
                    continue
                slot = BpmnValueSlotV1(
                    kind="attribute",
                    attribute_name=attribute.name,
                    attribute_preferred_prefix=attribute.preferred_prefix,
                )
                if attribute.value.resolved_occurrence_keys:
                    compiled.append(BpmnSetLocalReferenceV1(
                        occurrence_key=occurrence.key,
                        slot=slot,
                        target_occurrence_keys=list(attribute.value.resolved_occurrence_keys),
                    ))
                elif attribute.value.external_targets:
                    compiled.append(BpmnSetExternalQNameReferenceV1(
                        occurrence_key=occurrence.key,
                        slot=slot,
                        targets=list(attribute.value.external_targets),
                    ))
                elif attribute.value.kind not in {"QName", "IDREF", "IDREFS"}:
                    compiled.append(BpmnSetAttributeV1(
                        occurrence_key=occurrence.key,
                        name=attribute.name,
                        lexical=attribute.value.lexical,
                        preferred_prefix=attribute.preferred_prefix,
                    ))
        for occurrence in reversed(subtree):
            restore_content(occurrence, list(occurrence.child_keys))
        restore_content(parent, list(parent.child_keys))
        replaced_boundary_keys.add(semantic_key)

    def update_lane_membership(
        semantic_key: str,
        target_lane_key: str | None,
        *,
        operation_index: int,
    ) -> None:
        if target_lane_key is not None and target_lane_key not in lanes_by_key:
            raise BpmnNormativePublicOperationError(
                "bpmn_target_lane_not_found",
                f"Governed BPMN lane {target_lane_key!r} was not found",
                operation_index=operation_index,
            )
        node_binding = unique_binding("node", semantic_key, operation_index=operation_index)
        node_occurrence = occurrence_by_key.get(node_binding.occurrence_key)
        if node_occurrence is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_node_binding_invalid",
                "The governed BPMN node occurrence is missing",
                operation_index=operation_index,
            )
        lane_occurrences = {
            lane.key: occurrence_by_key[unique_binding(
                "lane", lane.key, operation_index=operation_index,
            ).occurrence_key]
            for lane in document.lanes
        }
        existing_refs: list[tuple[object, object]] = []
        for lane_key, lane_occurrence in lane_occurrences.items():
            for child_key in lane_occurrence.child_keys:
                child = occurrence_by_key[child_key]
                if (
                    child.name.namespace == BPMN_MODEL_NS
                    and child.name.local_name == "flowNodeRef"
                    and child.text is not None
                    and node_occurrence.key in child.text.resolved_occurrence_keys
                ):
                    existing_refs.append((lane_key, child))
        if len(existing_refs) > 1:
            raise BpmnNormativePublicOperationError(
                "bpmn_lane_membership_ambiguous",
                f"Governed BPMN node {semantic_key!r} belongs to multiple lanes",
                operation_index=operation_index,
            )
        current_lane_key = existing_refs[0][0] if existing_refs else None
        if current_lane_key == target_lane_key:
            return
        reusable_key: str | None = None
        if existing_refs:
            old_lane_key, reference = existing_refs[0]
            old_lane = lane_occurrences[str(old_lane_key)]
            assert reference.compositor is not None
            compiled.append(BpmnRemoveOccurrenceV1(
                occurrence_key=reference.key,
                parent_key=old_lane.key,
                placement=BpmnSchemaPlacementV1(
                    element_name=reference.name,
                    declared_type=reference.declared_type,
                    binding=reference.compositor,
                ),
            ))
            reusable_key = reference.key
        if target_lane_key is None:
            return
        target_lane = lane_occurrences[target_lane_key]
        placement = _resolve_active_placement(
            parent_type=target_lane.effective_type,
            parent_key=target_lane.key,
            element_name=BpmnExpandedNameV1(
                namespace=BPMN_MODEL_NS,
                local_name="flowNodeRef",
            ),
            operation_index=operation_index,
        )
        if reusable_key is None:
            used = {
                int(item.key.removeprefix("occ_"))
                for item in normative.occurrences
                if item.key.startswith("occ_") and item.key.removeprefix("occ_").isdigit()
            }
            next_key = max(used, default=0) + 1
            while next_key in used:
                next_key += 1
            reusable_key = f"occ_{next_key:08d}"
        compiled.append(BpmnInsertOccurrenceV1(
            occurrence_key=reusable_key,
            parent_key=target_lane.key,
            sibling_index=len(target_lane.child_keys),
            placement=placement,
            preferred_prefix="bpmn",
        ))
        compiled.append(BpmnSetLocalReferenceV1(
            occurrence_key=reusable_key,
            slot=BpmnValueSlotV1(kind="text"),
            target_occurrence_keys=[node_occurrence.key],
        ))

    for operation_index, operation in enumerate(operations):
        semantic_key = operation.semantic_node_key
        if semantic_key not in nodes_by_key and not any(
            item.key == semantic_key for item in document.lanes
        ) and document.process.key != semantic_key and not any(
            item.key == semantic_key for item in document.pools
        ):
            raise BpmnNormativePublicOperationError(
                "bpmn_di_shape_not_found",
                f"Governed BPMN shape {semantic_key!r} was not found",
                operation_index=operation_index,
            )
        if isinstance(operation, BpmnPublicDetachBoundaryEventV1):
            if semantic_key in replaced_boundary_keys:
                raise BpmnNormativePublicOperationError(
                    "bpmn_boundary_event_detach_duplicate",
                    "A boundary event can only be detached once per batch",
                    operation_index=operation_index,
                )
            replace_boundary_event(semantic_key, operation_index=operation_index)
            update_lane_membership(
                semantic_key,
                operation.target_lane_key,
                operation_index=operation_index,
            )
        elif semantic_key in nodes_by_key:
            update_lane_membership(
                semantic_key,
                operation.target_lane_key,
                operation_index=operation_index,
            )

        if semantic_key == document.process.key and not any(
            binding.native_kind == "bounds" and binding.native_key == semantic_key
            for binding in document.normative_projection_bindings
        ):
            # A collaboration's canvas envelope has no BPMN DI identity. Its
            # bounds are derived from the participant/element shapes in this
            # same batch, so it must not invent an XML shape for the Process.
            continue
        bounds_binding = unique_binding("bounds", semantic_key, operation_index=operation_index)
        bounds = occurrence_by_key.get(bounds_binding.occurrence_key)
        if bounds is None:
            raise BpmnNormativePublicOperationError(
                "bpmn_di_bounds_binding_invalid",
                "The governed BPMN DI Bounds occurrence is missing",
                operation_index=operation_index,
            )
        old_coordinates = {attribute.name.local_name: attribute.value.lexical for attribute in bounds.attributes}
        dx = float(operation.x) - float(old_coordinates.get("x", operation.x))
        dy = float(operation.y) - float(old_coordinates.get("y", operation.y))
        # A label's DI bounds belong to the same shape and must travel with it.
        shape_occurrence = occurrence_by_key.get(bounds.parent_key)
        for child_key in shape_occurrence.child_keys if shape_occurrence else []:
            label_occurrence = occurrence_by_key[child_key]
            if label_occurrence.name.local_name != "BPMNLabel":
                continue
            for label_child_key in label_occurrence.child_keys:
                label_bounds = occurrence_by_key[label_child_key]
                if label_bounds.name.local_name != "Bounds":
                    continue
                for attribute in label_bounds.attributes:
                    delta = dx if attribute.name.local_name == "x" else dy if attribute.name.local_name == "y" else 0
                    if delta:
                        compiled.append(BpmnSetAttributeV1(occurrence_key=label_bounds.key, name=attribute.name, lexical=_route_number(float(attribute.value.lexical) + delta)))
        for name, value in (
            ("x", operation.x),
            ("y", operation.y),
            ("width", operation.width),
            ("height", operation.height),
        ):
            lexical = _route_number(float(value))
            current = next(
                (item.value.lexical for item in bounds.attributes if item.name.local_name == name),
                None,
            )
            if current != lexical:
                compiled.append(BpmnSetAttributeV1(
                    occurrence_key=bounds.key,
                    name=BpmnExpandedNameV1(local_name=name),
                    lexical=lexical,
                ))

    # Moving a connected shape also moves the exact edge endpoint anchored to
    # its border. Recompile each incident route against an in-memory geometry
    # projection so the normative DI remains valid and the drag is atomic.
    # Only geometry and detached node types are changed here. Keep the large,
    # read-only authority graph shared and copy the editable native pieces.
    updated_document = document.model_copy(update={
        "diagram": document.diagram.model_copy(update={
            "shapes": [shape.model_copy() if shape.key in moved_geometry else shape for shape in document.diagram.shapes],
        }) if document.diagram else None,
        "nodes": [node.model_copy() if node.key in replaced_boundary_keys else node for node in document.nodes],
    })
    if updated_document.diagram is not None:
        for shape in updated_document.diagram.shapes:
            operation = moved_geometry.get(shape.key)
            if operation is None:
                continue
            shape.x = float(operation.x)
            shape.y = float(operation.y)
            shape.width = float(operation.width)
            shape.height = float(operation.height)
    for node in updated_document.nodes:
        if node.key in replaced_boundary_keys:
            node.node_type = "bpmnIntermediateEvent"
            node.attached_to_key = None
            node.cancel_activity = True

    route_operations: list[BpmnPublicSetDiEdgeRouteV1] = []
    if updated_document.diagram is not None:
        flows_by_key = {item.key: item for item in updated_document.flows}
        links_by_key = {
            item.key: item for item in updated_document.conversation_links
        }
        updated_nodes_by_key = {
            item.key: item for item in updated_document.nodes
        }
        updated_node_types = {
            key: item.node_type for key, item in updated_nodes_by_key.items()
        }
        element_shapes = [
            shape for shape in updated_document.diagram.shapes
            if shape.shape_kind == "element"
        ]
        horizontal_clearance = (
            min(shape.x for shape in element_shapes) - 24,
            max(shape.x + shape.width for shape in element_shapes) + 24,
        ) if element_shapes else None
        moved_boundaries: dict[
            str,
            tuple[BpmnDiagramShapeSpec, BpmnDiagramShapeSpec, str],
        ] = {}
        for semantic_key in moved_geometry:
            node = updated_nodes_by_key.get(semantic_key)
            if (
                node is None
                or node.node_type != "bpmnBoundaryEvent"
                or not node.attached_to_key
            ):
                continue
            boundary_shape = _route_shape(updated_document, semantic_key)
            activity_shape = _route_shape(updated_document, node.attached_to_key)
            boundary_side = _boundary_activity_side(activity_shape, boundary_shape)
            moved_boundaries[semantic_key] = (
                boundary_shape,
                activity_shape,
                boundary_side,
            )
        for edge in updated_document.diagram.edges:
            flow = flows_by_key.get(edge.key)
            link = links_by_key.get(edge.key)
            if flow is not None:
                source_key, target_key = flow.source_key, flow.target_key
                participant_source = False
            elif link is not None:
                source_key, target_key = link.participant_key, link.conversation_key
                participant_source = True
            else:
                continue
            source_shape = _route_shape(
                updated_document,
                source_key,
                participant=participant_source,
            )
            target_shape = _route_shape(updated_document, target_key)
            moved_boundary_endpoint = (
                source_shape.key in moved_boundaries
                or target_shape.key in moved_boundaries
            )
            conflicting_boundary = next(
                (
                    boundary
                    for boundary in moved_boundaries.values()
                    if (
                        source_shape.key == boundary[1].key
                        and edge.source_port == boundary[2]
                    ) or (
                        target_shape.key == boundary[1].key
                        and edge.target_port == boundary[2]
                    )
                ),
                None,
            )
            if (
                source_shape.key not in moved_geometry
                and target_shape.key not in moved_geometry
                and conflicting_boundary is None
            ):
                continue
            source_side = edge.source_port
            source_offset = float(edge.source_offset)
            target_side = edge.target_port
            target_offset = float(edge.target_offset)
            if source_shape.key in moved_boundaries:
                source_side = moved_boundaries[source_shape.key][2]
                source_offset = 0.5
            if target_shape.key in moved_boundaries:
                target_side = moved_boundaries[target_shape.key][2]
                target_offset = 0.5
            if conflicting_boundary is not None:
                _boundary_shape, activity_shape, boundary_side = conflicting_boundary
                activity_centre_x = activity_shape.x + activity_shape.width / 2
                activity_centre_y = activity_shape.y + activity_shape.height / 2
                if source_shape.key == activity_shape.key and source_side == boundary_side:
                    if boundary_side in {"left", "right"}:
                        source_side = (
                            "bottom"
                            if target_shape.y + target_shape.height / 2 > activity_centre_y
                            else "top"
                        )
                    else:
                        source_side = (
                            "right"
                            if target_shape.x + target_shape.width / 2 > activity_centre_x
                            else "left"
                        )
                    source_offset = 0.5
                if target_shape.key == activity_shape.key and target_side == boundary_side:
                    if boundary_side in {"left", "right"}:
                        target_side = (
                            "bottom"
                            if source_shape.y + source_shape.height / 2 > activity_centre_y
                            else "top"
                        )
                    else:
                        target_side = (
                            "right"
                            if source_shape.x + source_shape.width / 2 > activity_centre_x
                            else "left"
                        )
                    target_offset = 0.5
            source_point = _shape_anchor_point(
                source_shape,
                source_side,
                source_offset,
                node_type=updated_node_types.get(source_shape.key),
            )
            target_point = _shape_anchor_point(
                target_shape,
                target_side,
                target_offset,
                node_type=updated_node_types.get(target_shape.key),
            )
            if moved_boundary_endpoint or conflicting_boundary is not None:
                # A boundary event may change Activity sides in one gesture.
                # Reusing its old authored corridor can cross the attached
                # Activity and make an otherwise valid perimeter move fail
                # canonical validation. Let the route compiler create a fresh
                # orthogonal corridor from the new endpoint geometry.
                route_waypoints = _boundary_safe_route_waypoints(
                    source_point,
                    source_side,
                    target_point,
                    target_side,
                    boundary_is_source=(
                        source_shape.key in moved_boundaries
                        or conflicting_boundary is not None
                        and source_shape.key == conflicting_boundary[1].key
                    ),
                    boundary_activity=(
                        moved_boundaries[source_shape.key][1]
                        if source_shape.key in moved_boundaries
                        else moved_boundaries[target_shape.key][1]
                        if target_shape.key in moved_boundaries
                        else None
                    ),
                    horizontal_clearance=horizontal_clearance,
                )
            elif edge.key in automatic_route_keys:
                # Generated bends are disposable. Reusing yesterday's bends
                # adds another elbow on every drag and eventually hits route
                # limits. Explicitly authored routes keep their corridor.
                route_waypoints = []
            else:
                original_source = _route_shape(document, source_key, participant=participant_source)
                original_target = _route_shape(document, target_key)
                source_delta = (source_shape.x - original_source.x, source_shape.y - original_source.y)
                target_delta = (target_shape.x - original_target.x, target_shape.y - original_target.y)
                waypoints = [(point.x, point.y) for point in edge.waypoints]
                if source_delta == target_delta:
                    waypoints = [(x + source_delta[0], y + source_delta[1]) for x, y in waypoints]
                route_points = _without_redundant_collinear_points(
                    _expand_elbow_route(
                        source_point,
                        [
                            *waypoints,
                            target_point,
                        ],
                        preserve_anchors=True,
                    )
                )
                route_waypoints = [
                    {"x": x, "y": y}
                    for x, y in route_points[1:-1][:20]
                ]
            route_operations.append(BpmnPublicSetDiEdgeRouteV1(
                kind="set_di_edge_route",
                semantic_edge_key=edge.key,
                source_side=source_side,
                source_offset=source_offset,
                target_side=target_side,
                target_offset=target_offset,
                # Preserve the authored corridor while dropping bends made
                # redundant by the new endpoint geometry.
                waypoints=route_waypoints,
            ))
    explicit_routes = {
        route.semantic_edge_key: route
        for operation in operations if isinstance(operation, BpmnPublicMoveDiShapeV1)
        for route in operation.edge_routes
    }
    if explicit_routes:
        route_operations = [route for route in route_operations if route.semantic_edge_key not in explicit_routes] + list(explicit_routes.values())
    if route_operations:
        route_batch = compile_public_di_edge_route_operations(
            updated_document,
            route_operations,
            expected_graph_sha256=graph_sha256,
            _verified_graph_sha256=graph_sha256,
            preserve_straight_routes=frozenset(
                edge.key for edge in updated_document.diagram.edges
                if edge.routing == "straight" and edge.key not in explicit_routes
            ),
        )
        compiled.extend(route_batch.operations)

    try:
        batch = BpmnNormativeOperationBatchV1(
            expected_graph_sha256=graph_sha256,
            operations=compiled,
        )
    except (ValidationError, ValueError) as error:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_invalid",
            "The compiled BPMN shape edits exceed the normative operation boundary",
        ) from error
    _enforce_compiled_batch_caps(normative, batch)
    return batch


def compile_public_di_aggregate_translation(
    document: BpmnProcessDocument,
    operation: BpmnPublicTranslateDiAggregateV1,
    *,
    expected_graph_sha256: str,
) -> BpmnNormativeOperationBatchV1:
    """Compile one uniform process move to one bounded diagram-subtree edit."""

    if operation.semantic_root_key != document.process.key:
        raise BpmnNormativePublicOperationError(
            "bpmn_di_aggregate_root_invalid",
            "The aggregate translation must target the canonical process root",
        )
    if operation.dx == 0 and operation.dy == 0:
        raise BpmnNormativePublicOperationError(
            "bpmn_di_aggregate_translation_empty",
            "The aggregate translation must move the process",
        )
    if document.diagram is None or not document.diagram.shapes:
        raise BpmnNormativePublicOperationError(
            "bpmn_di_aggregate_geometry_missing",
            "The canonical process has no diagram shapes to translate",
        )
    selection = document.normative_projection_selection
    if selection is None:
        raise BpmnNormativePublicOperationError(
            "bpmn_normative_projection_selection_missing",
            "The canonical process has no selected BPMN diagram",
        )
    for shape in document.diagram.shapes:
        x = float(shape.x) + float(operation.dx)
        y = float(shape.y) + float(operation.dy)
        if not -10_000_000 <= x <= 10_000_000 or not -10_000_000 <= y <= 10_000_000:
            raise BpmnNormativePublicOperationError(
                "bpmn_di_aggregate_coordinate_out_of_range",
                "The aggregate translation would exceed the supported canvas range",
            )
    return BpmnNormativeOperationBatchV1(
        expected_graph_sha256=expected_graph_sha256,
        operations=[BpmnTranslateDiSubtreeV1(
            diagram_occurrence_key=selection.diagram_occurrence_key,
            dx=float(operation.dx),
            dy=float(operation.dy),
        )],
    )


def compile_public_normative_operations(
    document: BpmnNormativeDocumentV1,
    operations: Sequence[BpmnPublicNormativeOperationV1],
    *,
    definition_id: UUID,
    definition_revision: int,
    board_id: UUID,
    process_id: UUID,
    expected_graph_sha256: str,
    secret: str,
) -> BpmnNormativeOperationBatchV1:
    """Compile public intents to an exact, pure normative-operation batch.

    Structural placement tokens are verified and independently re-resolved in
    request order.  A child of a new parent is accepted only after that parent
    has been established and only when its token binds the exact parent-token
    digest.  External QName clients supply a name, never receipt metadata.
    """

    graph_sha256 = _require_current_graph(document, expected_graph_sha256)
    operations = tuple(operations)
    if not operations:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_empty",
            "A normative authoring batch must contain at least one operation",
        )
    if len(operations) > MAX_NORMATIVE_PUBLIC_OPERATIONS:
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_operation_limit_exceeded",
            f"The batch exceeds {MAX_NORMATIVE_PUBLIC_OPERATIONS} operations",
        )
    public_payload = _public_batch_payload(
        operations,
        expected_graph_sha256=graph_sha256,
    )
    if len(public_payload) > MAX_NORMATIVE_PUBLIC_BATCH_BYTES:
        raise BpmnNormativePublicOperationError(
            "normative_public_batch_encoded_bytes_exceeded",
            f"The public operation envelope exceeds {MAX_NORMATIVE_PUBLIC_BATCH_BYTES} bytes",
        )

    state = _AuthorityState(document)
    compiled: list[BpmnNormativeGraphOperationV1] = []
    external_targets_by_name: dict[
        str,
        tuple[BpmnNormativeExternalTargetV1, ...],
    ] = {}
    for index, operation in enumerate(operations):
        if isinstance(operation, BpmnPublicInsertOccurrenceV1):
            placement = _verify_structural_token(
                state,
                operation,
                definition_id=definition_id,
                definition_revision=definition_revision,
                board_id=board_id,
                process_id=process_id,
                graph_sha256=graph_sha256,
                secret=secret,
                operation_index=index,
            )
            try:
                internal = BpmnInsertOccurrenceV1(
                    occurrence_key=operation.occurrence_key,
                    parent_key=operation.parent_key,
                    sibling_index=operation.sibling_index,
                    placement=placement,
                    preferred_prefix=operation.preferred_prefix,
                )
            except (ValidationError, ValueError) as error:
                raise BpmnNormativePublicOperationError(
                    "operation_value_invalid",
                    str(error),
                    operation_index=index,
                    occurrence_key=operation.occurrence_key,
                ) from error
            state.insert_or_upsert(
                internal,
                token_sha256=placement_token_sha256(operation.placement_token),
                operation_index=index,
                upsert=False,
            )
            compiled.append(internal)
        elif isinstance(operation, BpmnPublicUpsertOccurrenceV1):
            placement = _verify_structural_token(
                state,
                operation,
                definition_id=definition_id,
                definition_revision=definition_revision,
                board_id=board_id,
                process_id=process_id,
                graph_sha256=graph_sha256,
                secret=secret,
                operation_index=index,
            )
            try:
                internal = BpmnUpsertOccurrenceV1(
                    occurrence_key=operation.occurrence_key,
                    parent_key=operation.parent_key,
                    sibling_index=operation.sibling_index,
                    placement=placement,
                    preferred_prefix=operation.preferred_prefix,
                )
            except (ValidationError, ValueError) as error:
                raise BpmnNormativePublicOperationError(
                    "operation_value_invalid",
                    str(error),
                    operation_index=index,
                    occurrence_key=operation.occurrence_key,
                ) from error
            state.insert_or_upsert(
                internal,
                token_sha256=placement_token_sha256(operation.placement_token),
                operation_index=index,
                upsert=True,
            )
            compiled.append(internal)
        elif isinstance(operation, BpmnPublicRemoveOccurrenceV1):
            placement = _verify_structural_token(
                state,
                operation,
                definition_id=definition_id,
                definition_revision=definition_revision,
                board_id=board_id,
                process_id=process_id,
                graph_sha256=graph_sha256,
                secret=secret,
                operation_index=index,
            )
            internal = BpmnRemoveOccurrenceV1(
                occurrence_key=operation.occurrence_key,
                parent_key=operation.parent_key,
                placement=placement,
            )
            state.remove(internal, operation_index=index)
            compiled.append(internal)
        elif isinstance(operation, BpmnPublicSetExternalQNameReferenceV1):
            target_key = operation.name.clark_name
            targets = external_targets_by_name.get(target_key)
            if targets is None:
                try:
                    targets = tuple(resolve_normative_external_qname_targets(
                        document,
                        name=operation.name,
                    ))
                except BpmnNormativeGraphOperationError as error:
                    _raise_graph_error(
                        error,
                        operation_index=index,
                        occurrence_key=operation.occurrence_key,
                    )
                except (ValidationError, ValueError) as error:
                    raise BpmnNormativePublicOperationError(
                        "external_qname_authority_invalid",
                        "The persisted external QName receipt authority is invalid",
                        operation_index=index,
                        occurrence_key=operation.occurrence_key,
                    ) from error
                external_targets_by_name[target_key] = targets
            try:
                internal_external = BpmnSetExternalQNameReferenceV1(
                    occurrence_key=operation.occurrence_key,
                    slot=operation.slot,
                    targets=list(targets),
                )
            except (ValidationError, ValueError) as error:
                raise BpmnNormativePublicOperationError(
                    "operation_value_invalid",
                    str(error),
                    operation_index=index,
                    occurrence_key=operation.occurrence_key,
                ) from error
            compiled.append(internal_external)
        elif isinstance(
            operation,
            (
                BpmnSetAttributeV1,
                BpmnRemoveAttributeV1,
                BpmnSetLocalReferenceV1,
                BpmnSetOrderedContentV1,
            ),
        ):
            # These models are already the exact pure-operation contracts.
            compiled.append(operation)
        else:  # pragma: no cover - guarded by _public_batch_payload
            raise BpmnNormativePublicOperationError(
                "operation_type_unsupported",
                f"Unsupported public normative operation type {type(operation).__name__!r}",
                operation_index=index,
            )

    try:
        batch = BpmnNormativeOperationBatchV1(
            expected_graph_sha256=graph_sha256,
            operations=compiled,
        )
    except (ValidationError, ValueError) as error:  # pragma: no cover - typed boundary
        raise BpmnNormativePublicOperationError(
            "normative_operation_batch_invalid",
            "The compiled normative operation batch is invalid",
        ) from error
    _enforce_compiled_batch_caps(document, batch)
    return batch


__all__ = (
    "BpmnNormativePublicOperationError",
    "compile_public_element_removal_operations",
    "compile_public_di_edge_route_operations",
    "compile_public_flow_reconnection_operation",
    "compile_public_di_aggregate_translation",
    "compile_public_di_shape_operations",
    "compile_public_normative_operations",
    "resolve_public_normative_placement",
)
