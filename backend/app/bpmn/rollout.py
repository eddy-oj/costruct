from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..canvas_placement import CanvasPlacementPolicy
from ..models import BpmnDefinition, Board, CanvasNode, Project
from .agent_classification import classification_only_semantic_document
from .layout import BpmnFlowGeometry, BpmnLayoutResult, BpmnNodeGeometry, layout_document
from .schemas import (
    BpmnDomainError,
    BpmnFlowSpec,
    BpmnLaneSpec,
    BpmnNodeSpec,
    BpmnPoint,
    BpmnProcessCreate,
    BpmnProcessDocument,
    BpmnProcessSpec,
)
from .normative_codec import (
    normative_graph_equivalent,
    normative_import_catalog,
    parse_bpmn_normative_document,
)
from .service import (
    _canonical_validation_evidence,
    _load_canvas_state,
    _post_report,
    apply_bpmn_operation,
    bpmn_canvas_validation_evidence,
)
from .validator import validate_document
from .xml_codec import BpmnXmlCodecError, parse_bpmn_document, serialize_bpmn_document
from .xml_validation import validate_bpmn_xml


_PORTS = {"top", "right", "bottom", "left"}
_ANCHOR_OFFSETS = {0.25, 0.5, 0.75}
_SEMANTIC_UNSAFE = re.compile(r"[^A-Za-z0-9_.:-]+")


def _legacy_anchor_offset(endpoint: Any) -> float:
    value = endpoint.get("offset", 0.5) if isinstance(endpoint, dict) else 0.5
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.5
    normalized = float(value)
    return normalized if normalized in _ANCHOR_OFFSETS else 0.5


class _LegacyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class LegacyBpmnNode(_LegacyModel):
    key: str = Field(min_length=1, max_length=200)
    node_type: Literal[
        "bpmnStartEvent",
        "bpmnTask",
        "bpmnIntermediateEvent",
        "bpmnEndEvent",
        "bpmnGateway",
        "bpmnDataObject",
        "bpmnAnnotation",
    ]
    label: str = Field(min_length=1, max_length=200)
    x: float = Field(default=0, ge=-100_000, le=100_000)
    y: float = Field(default=0, ge=-100_000, le=100_000)


class LegacyBpmnEdge(_LegacyModel):
    source_key: str = Field(min_length=1, max_length=200)
    target_key: str = Field(min_length=1, max_length=200)
    label: str = Field(default="", max_length=500)


class LegacyBpmnProcessCreate(_LegacyModel):
    """The one-release compatibility shape used by ``create_bpmn_process``."""

    board_id: UUID
    expected_board_revision: int | None = Field(default=None, ge=0)
    name: str = Field(min_length=1, max_length=200)
    primary_participant_name: str = Field(min_length=1, max_length=200)
    nodes: list[LegacyBpmnNode] = Field(min_length=2, max_length=50)
    edges: list[LegacyBpmnEdge] = Field(default_factory=list, max_length=80)
    x: float = Field(default=120, ge=-10_000_000, le=10_000_000)
    y: float = Field(default=120, ge=-10_000_000, le=10_000_000)
    width: float = Field(default=900, ge=360, le=100_000)
    height: float = Field(default=480, ge=240, le=100_000)

    @model_validator(mode="after")
    def validate_legacy_graph(self):
        keys = [node.key for node in self.nodes]
        if len(keys) != len(set(keys)):
            raise ValueError("Legacy BPMN node keys must be unique")
        known = set(keys)
        for edge in self.edges:
            if edge.source_key not in known or edge.target_key not in known:
                raise ValueError("Legacy BPMN edge endpoints must reference process nodes")
            if edge.source_key == edge.target_key:
                raise ValueError("Legacy BPMN edges must connect distinct nodes")
        return self


class BpmnBackfillItem(_LegacyModel):
    process_id: UUID
    board_id: UUID
    project_id: UUID
    status: Literal["created", "already_canonical", "repair_required"]
    definition_id: UUID | None = None
    repair_codes: list[str] = Field(default_factory=list)


class BpmnBackfillResult(_LegacyModel):
    scanned: int = Field(ge=0)
    created: int = Field(ge=0)
    already_canonical: int = Field(ge=0)
    ready: int = Field(ge=0)
    repair_required: int = Field(ge=0)
    items: list[BpmnBackfillItem] = Field(default_factory=list)


def _safe_semantic_key(raw: str, *, prefix: str, occupied: set[str]) -> str:
    candidate = _SEMANTIC_UNSAFE.sub("-", raw.strip()).strip("-_.:")[:100]
    if not candidate or not candidate[0].isalnum():
        candidate = f"{prefix}-{candidate}".strip("-")[:100]
    if not candidate:
        candidate = prefix
    base = candidate
    if candidate in occupied:
        digest = hashlib.sha256(raw.encode()).hexdigest()[:10]
        candidate = f"{base[:89]}-{digest}"
        counter = 2
        while candidate in occupied:
            suffix = f"-{counter}"
            candidate = f"{base[:100 - len(suffix)]}{suffix}"
            counter += 1
    occupied.add(candidate)
    return candidate


def _legacy_document(command: LegacyBpmnProcessCreate) -> BpmnProcessDocument:
    occupied: set[str] = set()
    process_key = _safe_semantic_key(command.name, prefix="legacy-process", occupied=occupied)
    lane_key = _safe_semantic_key("legacy-primary-lane", prefix="legacy-lane", occupied=occupied)
    key_map: dict[str, str] = {}
    for node in command.nodes:
        key_map[node.key] = _safe_semantic_key(node.key, prefix="legacy-node", occupied=occupied)

    rank_by_x = {
        value: rank
        for rank, value in enumerate(sorted({round(node.x, 6) for node in command.nodes}))
    }
    nodes: list[BpmnNodeSpec] = []
    for node in command.nodes:
        nodes.append(BpmnNodeSpec(
            key=key_map[node.key],
            node_type=node.node_type,
            name=node.label,
            lane_key=lane_key,
            task_type="task" if node.node_type == "bpmnTask" else None,
            gateway_type="exclusive" if node.node_type == "bpmnGateway" else None,
            rank=rank_by_x[round(node.x, 6)],
        ))
    flows = [
        BpmnFlowSpec(
            key=_safe_semantic_key(f"legacy-flow-{index + 1}", prefix="legacy-flow", occupied=occupied),
            source_key=key_map[edge.source_key],
            target_key=key_map[edge.target_key],
            name=edge.label,
            flow_kind="sequence",
        )
        for index, edge in enumerate(command.edges)
    ]
    return BpmnProcessDocument(
        process=BpmnProcessSpec(
            key=process_key,
            name=command.name,
            primary_participant_name=command.primary_participant_name,
            x=command.x,
            y=command.y,
            minimum_width=command.width,
            minimum_height=command.height,
        ),
        lanes=[BpmnLaneSpec(
            key=lane_key,
            name="Process",
            role="Process",
            order=0,
            inferred=True,
        )],
        nodes=nodes,
        flows=flows,
        lane_inference={"enabled": False},
    )


async def apply_legacy_create_bpmn_process_adapter(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: Mapping[str, Any],
    expected_board_revision: int | None = None,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    """Adapt the retired canvas-only operation to the canonical v2 service.

    Callers composing multiple operations must pass the proposal snapshot's
    ``expected_board_revision``.  A direct one-off legacy call may omit it; the
    adapter captures the current revision and the canonical service then checks
    that revision while holding its board lock.
    """

    command = LegacyBpmnProcessCreate.model_validate(dict(payload))
    revision = expected_board_revision
    if revision is None:
        revision = command.expected_board_revision
    if revision is None:
        revision = await session.scalar(select(Board.revision).where(
            Board.id == command.board_id,
            Board.project_id == project_id,
            Board.deleted_at.is_(None),
        ))
        if revision is None:
            raise BpmnDomainError("board_not_found", "The BPMN board was not found in this project")
    canonical_command = BpmnProcessCreate(
        board_id=command.board_id,
        expected_board_revision=revision,
        document=_legacy_document(command),
    )
    result = await apply_bpmn_operation(
        session,
        project_id=project_id,
        user_id=user_id,
        operation="create_bpmn_process_v2",
        payload=canonical_command.model_dump(mode="json"),
        placement_policy=placement_policy,
    )
    result["legacy_adapter"] = {
        "operation": "create_bpmn_process",
        "translated_to": "create_bpmn_process_v2",
        "lane_policy": "single_inferred_process_lane",
        "sunset": "one_release",
    }
    return result


def _actual_canvas_layout(state) -> tuple[BpmnLayoutResult, list[str]]:
    """Build DI from persisted geometry without writing layout back to canvas."""

    document = state.document
    planned = layout_document(document)
    id_to_key = {node.id: key for key, node in state.nodes_by_key.items()}
    node_specs = {node.key: node for node in document.nodes}
    lane_specs = {lane.key: lane for lane in document.lanes}
    nodes: dict[str, BpmnNodeGeometry] = {}
    repair_codes: set[str] = set()
    for key, canvas in state.nodes_by_key.items():
        parent_key = id_to_key.get(canvas.parent_node_id)
        spec = node_specs.get(key)
        lane_key = spec.lane_key if spec else key if key in lane_specs else None
        pool_key = spec.pool_key if spec else lane_specs[key].pool_key if key in lane_specs else None
        nodes[key] = BpmnNodeGeometry(
            key=key,
            x=float(canvas.x),
            y=float(canvas.y),
            width=float(canvas.width),
            height=float(canvas.height),
            parent_key=parent_key,
            lane_key=lane_key,
            pool_key=pool_key,
        )

    flows: dict[str, BpmnFlowGeometry] = {}
    for flow in document.flows:
        edge = state.edges_by_key.get(flow.key)
        fallback = planned.flows[flow.key]
        if edge is None:
            flows[flow.key] = fallback
            repair_codes.add("persisted_flow_missing")
            continue
        source_port = str((edge.source or {}).get("port") or "")
        target_port = str((edge.target or {}).get("port") or "")
        if source_port not in _PORTS:
            source_port = fallback.source_port
        if target_port not in _PORTS:
            target_port = fallback.target_port
        points: list[BpmnPoint] = []
        for point in edge.waypoints if isinstance(edge.waypoints, list) else []:
            try:
                points.append(BpmnPoint.model_validate(point))
            except Exception:
                repair_codes.add("legacy_waypoint_invalid")
        flows[flow.key] = BpmnFlowGeometry(
            key=flow.key,
            source_port=source_port,
            target_port=target_port,
            source_offset=_legacy_anchor_offset(edge.source),
            target_offset=_legacy_anchor_offset(edge.target),
            waypoints=tuple(points),
            routing=str(edge.routing or "smoothstep"),
        )
    needs_collaboration = bool(
        document.pools
        or document.conversations
        or any(flow.flow_kind == "message" for flow in document.flows)
    )
    participants = {}
    if needs_collaboration:
        for key in {document.process.key, *[pool.key for pool in document.pools]}:
            participants[key] = nodes.get(key) or planned.participants[key]
    return BpmnLayoutResult(
        nodes=nodes,
        flows=flows,
        conversation_links={},
        participants=participants,
    ), sorted(repair_codes)


def _existing_definition_repair_codes(definition: BpmnDefinition) -> list[str]:
    codes: set[str] = set()
    rollout = (definition.validation_report or {}).get("rollout")
    if isinstance(rollout, dict):
        codes.update(str(code) for code in rollout.get("repair_codes", []) if code)
    try:
        semantic_document = BpmnProcessDocument.model_validate(
            classification_only_semantic_document(definition.semantic_document)
        )
    except Exception:
        semantic_document = None
        codes.add("invalid_persisted_bpmn_definition")
    if not definition.canonical_xml:
        codes.add("canonical_xml_missing")
    else:
        import_catalog = None
        try:
            if semantic_document is not None and semantic_document.normative_document is not None:
                normative = semantic_document.normative_document
                import_catalog = normative_import_catalog(normative)
                parsed_normative = parse_bpmn_normative_document(
                    definition.canonical_xml,
                    import_catalog=import_catalog,
                )
                if not normative_graph_equivalent(normative, parsed_normative):
                    codes.add("canonical_round_trip_failed")
            else:
                parse_bpmn_document(definition.canonical_xml)
        except (BpmnXmlCodecError, ValueError):
            codes.add("canonical_round_trip_failed")
        xml = validate_bpmn_xml(
            definition.canonical_xml,
            import_catalog=import_catalog,
            normative_authority=bool(
                semantic_document is not None
                and semantic_document.normative_document is not None
            ),
        )
        if not xml.report.valid:
            codes.update(item.code for item in xml.report.findings if item.severity == "error")
    for section in ("pre_validation", "post_validation", "xml_validation"):
        report = (definition.validation_report or {}).get(section)
        if isinstance(report, dict) and report.get("valid") is False:
            codes.update(
                str(item.get("code"))
                for item in report.get("findings", [])
                if isinstance(item, dict) and item.get("severity") == "error" and item.get("code")
            )
    return sorted(codes)


async def _persist_repair_placeholder(
    session: AsyncSession,
    *,
    root: CanvasNode,
    project_id: UUID,
    updated_by_id: UUID | None,
    repair_codes: list[str],
) -> BpmnDefinition | None:
    if root.model_object_id is None:
        return None
    definition = BpmnDefinition(
        project_id=project_id,
        process_model_object_id=root.model_object_id,
        standard_version="2.0.2",
        conformance_class="process_modeling",
        revision=1,
        semantic_document={},
        canonical_xml="",
        validation_report={
            "rollout": {
                "status": "repair_required",
                "canvas_preserved": True,
                "repair_codes": repair_codes,
            },
        },
        updated_by_id=updated_by_id,
    )
    session.add(definition)
    await session.flush()
    return definition


async def backfill_bpmn_definitions(
    session: AsyncSession,
    *,
    project_id: UUID | None = None,
    updated_by_id: UUID | None = None,
    include_deleted_boards: bool = False,
) -> BpmnBackfillResult:
    """Backfill legacy BPMN roots without changing their canvas.

    This function is deliberately session-scoped: it never commits.  Callers
    own the transaction and can inspect/rollback the returned work.  Re-running
    it is idempotent because ``BpmnDefinition.process_model_object_id`` is the
    durable uniqueness boundary.
    """

    # Backfill writes version-visible BpmnDefinition rows.  Acquire the same
    # deterministic Project -> Board -> projection order as every public
    # authoring path before touching canvas or definition rows.  The all-project
    # maintenance form locks projects in UUID order rather than interleaving
    # canvas locks from different projects.
    project_query = select(Project).where(Project.deleted_at.is_(None))
    if project_id is not None:
        project_query = project_query.where(Project.id == project_id)
    projects = list(await session.scalars(
        project_query.order_by(Project.id).with_for_update()
    ))
    project_ids = [item.id for item in projects]
    board_predicates = [Board.project_id.in_(project_ids)]
    if not include_deleted_boards:
        board_predicates.append(Board.deleted_at.is_(None))
    boards = list(await session.scalars(
        select(Board)
        .where(*board_predicates)
        .order_by(Board.project_id, Board.id)
        .with_for_update()
    )) if project_ids else []
    board_by_id = {item.id: item for item in boards}
    board_ids = list(board_by_id)
    roots = list(await session.scalars(
        select(CanvasNode)
        .where(
            CanvasNode.board_id.in_(board_ids),
            CanvasNode.node_type == "bpmnContainer",
            CanvasNode.deleted_at.is_(None),
        )
        .order_by(CanvasNode.board_id, CanvasNode.sort_order, CanvasNode.id)
        .with_for_update()
    )) if board_ids else []
    items: list[BpmnBackfillItem] = []
    created = 0
    already_canonical = 0
    ready = 0
    repair_required = 0

    for root in roots:
        board = board_by_id.get(root.board_id)
        if board is None:
            continue
        existing = None
        if root.model_object_id is not None:
            existing = await session.scalar(select(BpmnDefinition).where(
                BpmnDefinition.process_model_object_id == root.model_object_id,
            ).with_for_update())
        if existing is not None:
            repair_codes = _existing_definition_repair_codes(existing)
            if repair_codes:
                repair_required += 1
                status = "repair_required"
            else:
                already_canonical += 1
                ready += 1
                status = "already_canonical"
            items.append(BpmnBackfillItem(
                process_id=root.id,
                board_id=root.board_id,
                project_id=board.project_id,
                status=status,
                definition_id=existing.id,
                repair_codes=repair_codes,
            ))
            continue

        custom_repair_codes: set[str] = set()
        if root.model_object_id is None:
            custom_repair_codes.add("legacy_missing_process_model_object")
        try:
            state = await _load_canvas_state(
                session,
                board=board,
                process_id=root.id,
                include_deleted_model_objects=include_deleted_boards,
            )
            state.document.lane_inference.enabled = False
            conversation_canvas = {
                "bpmnConversation", "bpmnSubConversation", "bpmnCallConversation",
            }
            if any(node.node_type in conversation_canvas for node in state.nodes_by_key.values()):
                custom_repair_codes.add("legacy_conversation_semantics_missing")
            pre_report = validate_document(state.document)
            post_report = _post_report(state.document, state.process, state.nodes_by_key, state.edges_by_key)
            actual_layout, layout_repair_codes = _actual_canvas_layout(state)
            custom_repair_codes.update(layout_repair_codes)
            canonical = serialize_bpmn_document(state.document, actual_layout)
            xml_result = validate_bpmn_xml(canonical.xml)
            xml_report = xml_result.report
            validation_evidence = _canonical_validation_evidence(
                state.document, canonical, actual_layout, xml_result,
            )
            try:
                decoded = parse_bpmn_document(canonical.xml)
                if decoded.model_dump(mode="json") != canonical.document.model_dump(mode="json"):
                    custom_repair_codes.add("canonical_round_trip_mismatch")
            except BpmnXmlCodecError:
                custom_repair_codes.add("canonical_round_trip_failed")
            repair_codes = {
                *custom_repair_codes,
                *[item.code for item in pre_report.findings if item.severity == "error"],
                *[item.code for item in post_report.findings if item.severity == "error"],
                *[item.code for item in xml_report.findings if item.severity == "error"],
            }
            if root.model_object_id is None:
                definition = None
            else:
                definition = BpmnDefinition(
                    project_id=board.project_id,
                    process_model_object_id=root.model_object_id,
                    standard_version="2.0.2",
                    conformance_class="process_modeling",
                    revision=1,
                    semantic_document=canonical.semantic_document.model_dump(mode="json"),
                    canonical_xml=canonical.xml,
                    validation_report={
                        "pre_validation": pre_report.model_dump(mode="json"),
                        "post_validation": post_report.model_dump(mode="json"),
                        "xml_validation": xml_report.model_dump(mode="json"),
                        "semantic_sha256": canonical.semantic_sha256,
                        "xsd_validation": {
                            "performed": xml_result.xsd_validation_performed,
                            "validator": xml_result.xsd_validator,
                            "normative_schema_url": xml_result.normative_schema_url,
                        },
                        "canvas_state": bpmn_canvas_validation_evidence(
                            board=board,
                            process=state.process,
                            nodes_by_key=state.nodes_by_key,
                            edges_by_key=state.edges_by_key,
                            model_objects_by_id=state.model_objects_by_id,
                        ),
                        **validation_evidence,
                        "rollout": {
                            "status": "repair_required" if repair_codes else "ready",
                            "canvas_preserved": True,
                            "repair_codes": sorted(repair_codes),
                        },
                    },
                    updated_by_id=updated_by_id,
                )
                session.add(definition)
                await session.flush()
                created += 1
            if repair_codes:
                repair_required += 1
                status = "repair_required"
            else:
                ready += 1
                status = "created"
            items.append(BpmnBackfillItem(
                process_id=root.id,
                board_id=root.board_id,
                project_id=board.project_id,
                status=status,
                definition_id=definition.id if definition else None,
                repair_codes=sorted(repair_codes),
            ))
        except (BpmnDomainError, BpmnXmlCodecError, KeyError, TypeError, ValueError) as error:
            code = error.code if isinstance(error, BpmnDomainError) else "legacy_bpmn_backfill_failed"
            repair_codes = sorted({*custom_repair_codes, str(code)})
            definition = await _persist_repair_placeholder(
                session,
                root=root,
                project_id=board.project_id,
                updated_by_id=updated_by_id,
                repair_codes=repair_codes,
            )
            if definition is not None:
                created += 1
            repair_required += 1
            items.append(BpmnBackfillItem(
                process_id=root.id,
                board_id=root.board_id,
                project_id=board.project_id,
                status="repair_required",
                definition_id=definition.id if definition else None,
                repair_codes=repair_codes,
            ))

    await session.flush()
    return BpmnBackfillResult(
        scanned=len(roots),
        created=created,
        already_canonical=already_canonical,
        ready=ready,
        repair_required=repair_required,
        items=items,
    )
