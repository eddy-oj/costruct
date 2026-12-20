"""Audit BPMN boundary-event attachment geometry; optionally repair it safely.

Dry-run is the default. Repairs require ``--apply``, one project, an explicit
actor, and the confirmation environment value. Every repair is submitted via
the same governed ``move_di_shape`` service used by the canvas.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import defaultdict
from uuid import UUID, uuid4

from sqlalchemy import select

from app.bpmn.boundary_event_audit import audit_boundary_events
from app.bpmn.normative_authoring_contract import (
    BpmnNormativeMutationRequestV1,
    BpmnPublicMoveDiShapeV1,
)
from app.bpmn.normative_authoring_service import commit_normative_operations
from app.bpmn.normative_operations import (
    BpmnNormativeDocumentV1,
    normative_authoring_graph_sha256,
)
from app.database import SessionLocal
from app.models import Board, BpmnDefinition, CanvasNode


CONFIRMATION_ENV = "BPMN_BOUNDARY_REPAIR_CONFIRM"
CONFIRMATION_VALUE = "repair-boundary-event-geometry"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=UUID, default=None)
    parser.add_argument("--actor-user-id", type=UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--include-items", action="store_true", help="Include per-record findings in JSON output.")
    return parser.parse_args()


async def run(options: argparse.Namespace) -> int:
    if options.apply:
        if options.project_id is None or options.actor_user_id is None:
            raise RuntimeError("Applying repairs requires --project-id and --actor-user-id")
        if os.environ.get(CONFIRMATION_ENV) != CONFIRMATION_VALUE:
            raise RuntimeError(f"Applying repairs requires {CONFIRMATION_ENV}={CONFIRMATION_VALUE}")

    repaired = 0
    async with SessionLocal() as session:
        items, counts = await audit_boundary_events(session, project_id=options.project_id)
        if options.apply:
            repairable = [item for item in items if item.status == "invalid_geometry" and item.projected and item.definition_id and item.process_id and item.semantic_node_key]
            grouped = defaultdict(list)
            for item in repairable:
                grouped[(item.project_id, item.definition_id, item.board_id, item.process_id)].append(item)
            for (project_id, definition_id, board_id, process_id), group in grouped.items():
                board = await session.scalar(select(Board).where(Board.id == board_id))
                definition = await session.scalar(select(BpmnDefinition).where(BpmnDefinition.id == definition_id))
                nodes = list((await session.scalars(select(CanvasNode).where(CanvasNode.id.in_([item.node_id for item in group])))).all())
                node_by_id = {node.id: node for node in nodes}
                if board is None or definition is None:
                    continue
                graph_sha = normative_authoring_graph_sha256(BpmnNormativeDocumentV1.model_validate(
                    definition.semantic_document["normative_document"]
                ))
                request = BpmnNormativeMutationRequestV1(
                    board_id=board_id,
                    process_id=process_id,
                    client_request_id=f"boundary-audit-{uuid4()}",
                    expected_board_revision=board.revision,
                    expected_definition_revision=definition.revision,
                    expected_graph_sha256=graph_sha,
                    version_label="Repair boundary-event perimeter geometry",
                    operations=[BpmnPublicMoveDiShapeV1(
                        semantic_node_key=item.semantic_node_key,
                        x=item.projected.x,
                        y=item.projected.y,
                        width=node_by_id[item.node_id].width,
                        height=node_by_id[item.node_id].height,
                        target_lane_key=item.target_lane_key,
                    ) for item in group],
                )
                committed = await commit_normative_operations(
                    session,
                    project_id=project_id,
                    definition_id=definition_id,
                    user_id=options.actor_user_id,
                    request=request,
                )
                if not committed.idempotent_replay:
                    await session.commit()
                repaired += len(group)
        else:
            await session.rollback()

    payload: dict[str, object] = {"mode": "applied" if options.apply else "dry_run", "counts": counts, "repaired": repaired}
    if options.include_items:
        payload["items"] = [
            {
                "node_id": str(item.node_id), "board_id": str(item.board_id), "project_id": str(item.project_id),
                "status": item.status, "detail": item.detail,
                "projected": ({"x": item.projected.x, "y": item.projected.y, "side": item.projected.side} if item.projected else None),
            }
            for item in items
        ]
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0 if counts["missing_parent"] + counts["attachment_mismatch"] + counts["legacy_unmanaged"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(arguments())))
