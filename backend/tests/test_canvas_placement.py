from __future__ import annotations

import pytest

from app.canvas_placement import (
    CanvasPlacementError,
    CanvasPlacementPolicy,
    CanvasRect,
    board_occupancy_rects,
    resolve_canvas_placement,
)
from app.database import SessionLocal
from app.domain_specialists.registry import apply_specialist_operation
from app.mcp_content import apply_content_mutation
from app.models import Board, CanvasNode, ModelObject, Organization, Project, User


def test_exact_policy_preserves_requested_anchor_even_when_occupied() -> None:
    result = resolve_canvas_placement(
        CanvasRect(80, 80, 100, 100),
        [CanvasRect(80, 80, 100, 100)],
        policy=CanvasPlacementPolicy.EXACT,
        requested_anchor=(80, 80),
    )

    assert result.resolved_bounds == CanvasRect(80, 80, 100, 100)
    assert result.moved is False


def test_empty_board_centres_artifact_on_camera_focus() -> None:
    result = resolve_canvas_placement(
        CanvasRect(80, 80, 200, 100),
        [],
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        camera_focus=(500, -200),
    )

    assert result.resolved_bounds == CanvasRect(400, -250, 200, 100)
    assert result.dx == 320
    assert result.dy == -330


def test_equal_distance_collision_prefers_right_with_clearance() -> None:
    result = resolve_canvas_placement(
        CanvasRect(0, 0, 100, 100),
        [CanvasRect(0, 0, 100, 100)],
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        requested_anchor=(0, 0),
    )

    assert result.resolved_bounds == CanvasRect(180, 0, 100, 100)
    assert result.as_dict()["clearance"] == 80


def test_dense_search_is_deterministic_and_avoids_every_obstacle() -> None:
    obstacles = [
        CanvasRect(x * 180, y * 180, 100, 100)
        for x in range(-3, 4)
        for y in range(-3, 4)
    ]

    first = resolve_canvas_placement(
        CanvasRect(0, 0, 100, 100),
        obstacles,
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        requested_anchor=(0, 0),
    )
    second = resolve_canvas_placement(
        CanvasRect(0, 0, 100, 100),
        obstacles,
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        requested_anchor=(0, 0),
    )

    assert first.resolved_bounds == second.resolved_bounds
    assert all(not first.resolved_bounds.overlaps(item.expanded(80)) for item in obstacles)


def test_large_board_search_stays_bounded() -> None:
    obstacles = [
        CanvasRect(x * 220, y * 180, 120, 80)
        for x in range(100)
        for y in range(100)
    ]

    result = resolve_canvas_placement(
        CanvasRect(0, 0, 160, 100),
        obstacles,
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        requested_anchor=(11_000, 9_000),
        max_candidates=512,
    )

    assert all(not result.resolved_bounds.overlaps(item.expanded(80)) for item in obstacles)


def test_negative_coordinate_anchor_is_supported() -> None:
    result = resolve_canvas_placement(
        CanvasRect(0, 0, 120, 80),
        [CanvasRect(-500, -500, 120, 80)],
        policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        requested_anchor=(-500, -500),
    )

    assert result.resolved_bounds.x == -500
    assert result.resolved_bounds.y == -340


def test_coordinate_exhaustion_fails_instead_of_overlapping() -> None:
    with pytest.raises(CanvasPlacementError) as error:
        resolve_canvas_placement(
            CanvasRect(0, 0, 90, 90),
            [CanvasRect(-100, -100, 200, 200)],
            policy=CanvasPlacementPolicy.AVOID_OVERLAP,
            requested_anchor=(-45, -45),
            coordinate_limit=100,
            max_candidates=8,
        )

    assert error.value.code == "canvas_no_free_placement"


@pytest.mark.asyncio
async def test_timeline_occupancy_includes_attached_table_height() -> None:
    async with SessionLocal() as session:
        user = User(email="placement@example.com", password_hash="unused", display_name="Placement")
        organization = Organization(name="Placement Org")
        session.add_all([user, organization])
        await session.flush()
        project = Project(name="Placement Project", owner_id=user.id, organization_id=organization.id)
        session.add(project)
        await session.flush()
        board = Board(project_id=project.id, name="Board", camera={}, layers=[], revision=0)
        session.add(board)
        await session.flush()
        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_timeline",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Plan",
                "height": 320,
                "lanes": [{"key": "work", "label": "Work"}],
                "activities": [
                    {"key": "one", "title": "One", "lane_key": "work", "start_date": "2026-01-01", "finish_date": "2026-01-02"},
                    {"key": "two", "title": "Two", "lane_key": "work", "start_date": "2026-01-03", "finish_date": "2026-01-04"},
                ],
            },
        )

        rects = await board_occupancy_rects(session, board.id)

        assert len(rects) == 1
        assert rects[0].height == 320 + 118 + 2 * 32 + 2
        await session.rollback()


@pytest.mark.asyncio
async def test_legacy_ai_node_and_object_placement_use_shared_policy() -> None:
    async with SessionLocal() as session:
        user = User(email="legacy-placement@example.com", password_hash="unused", display_name="Placement")
        organization = Organization(name="Legacy Placement Org")
        session.add_all([user, organization])
        await session.flush()
        project = Project(name="Legacy Placement", owner_id=user.id, organization_id=organization.id)
        session.add(project)
        await session.flush()
        board = Board(project_id=project.id, name="Board", camera={}, layers=[], revision=0)
        session.add(board)
        await session.flush()
        obstacle = CanvasNode(
            board_id=board.id,
            node_type="container",
            x=0,
            y=0,
            width=500,
            height=500,
            style={},
            label={"text": "Existing"},
            payload={},
            sort_order=0,
        )
        item = ModelObject(project_id=project.id, object_type="item", name="Reusable", metadata_values={})
        session.add_all([obstacle, item])
        await session.flush()

        exact = await apply_content_mutation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_canvas_node",
            payload={"board_id": str(board.id), "node_type": "container", "label": "Exact", "x": 0, "y": 0},
        )
        avoided = await apply_content_mutation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_canvas_node",
            payload={"board_id": str(board.id), "node_type": "container", "label": "Avoided", "x": 0, "y": 0},
            placement_policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        )
        placed = await apply_content_mutation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="place_model_object",
            payload={"board_id": str(board.id), "model_object_id": str(item.id), "x": 0, "y": 0},
            placement_policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        )

        assert exact["placement"]["moved"] is False
        assert exact["node"]["x"] == 0
        assert avoided["placement"]["moved"] is True
        assert placed["placement"]["moved"] is True
        await session.rollback()
