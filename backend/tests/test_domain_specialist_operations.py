from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.canvas_placement import CanvasPlacementPolicy, CanvasRect
from app.database import SessionLocal
from app.domain_specialists.operations import (
    DomainConflictError,
    DomainNotFoundError,
    DomainPermissionError,
)
from app.domain_specialists.registry import (
    SPECIALIST_OPERATION_HANDLERS,
    SPECIALIST_OPERATION_NAMES,
    apply_specialist_operation,
    specialist_operation_json_schema,
    validate_specialist_operation,
)
from app.models import (
    Board,
    BoardFolder,
    CanvasEdge,
    CanvasNode,
    ContentAccessPolicy,
    DbmlVersion,
    ModelObject,
    ModelObjectFolder,
    Organization,
    Project,
    ProjectMembership,
    ProjectDocument,
    Task,
    Timeline,
    TimelineDependency,
    TimelineLane,
    TimelinePlacement,
    TimelineTask,
    User,
)


@pytest.mark.asyncio
async def test_agent_can_create_nested_board_folders_and_assign_existing_boards() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        roadmap = Board(project_id=project.id, name="Delivery roadmap", camera={}, layers=[])
        architecture = Board(project_id=project.id, name="Platform architecture", camera={}, layers=[])
        session.add_all([roadmap, architecture])
        await session.flush()

        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="organize_board_folders",
            payload={
                "folders": [
                    {"key": "delivery", "name": "Delivery", "sort_order": 0},
                    {"key": "design", "name": "Design", "parent_key": "delivery", "sort_order": 1},
                ],
                "assignments": [
                    {"board_id": str(board.id), "folder_key": "delivery"},
                    {"board_id": str(roadmap.id), "folder_key": "delivery"},
                    {"board_id": str(architecture.id), "folder_key": "design"},
                ],
            },
        )

        folders = list(await session.scalars(select(BoardFolder).where(BoardFolder.project_id == project.id)))
        by_name = {folder.name: folder for folder in folders}
        assert by_name["Design"].parent_folder_id == by_name["Delivery"].id
        assert board.folder_id == by_name["Delivery"].id
        assert roadmap.folder_id == by_name["Delivery"].id
        assert architecture.folder_id == by_name["Design"].id
        assert result["operation"] == "organize_board_folders"
        await session.rollback()


@pytest.mark.asyncio
async def test_agent_can_create_nested_item_folders_and_assign_existing_items() -> None:
    async with SessionLocal() as session:
        user, project, _board = await seed_context(session)
        first = ModelObject(
            project_id=project.id, object_type="data_object", name="Supplier master", metadata_values={},
        )
        second = ModelObject(
            project_id=project.id, object_type="application", name="Supplier portal", metadata_values={},
        )
        existing = ModelObjectFolder(project_id=project.id, name="Reference data", sort_order=3)
        session.add_all([first, second, existing])
        await session.flush()

        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="organize_item_folders",
            payload={
                "folders": [
                    {
                        "key": "data", "name": "Reference data",
                        "existing_folder_id": str(existing.id), "sort_order": 0,
                    },
                    {"key": "supplier", "name": "Supplier", "parent_key": "data", "sort_order": 1},
                ],
                "assignments": [
                    {"item_id": str(first.id), "folder_key": "supplier"},
                    {"item_id": str(second.id), "folder_key": "supplier"},
                ],
            },
        )

        folders = list(await session.scalars(select(ModelObjectFolder).where(
            ModelObjectFolder.project_id == project.id,
        )))
        by_name = {folder.name: folder for folder in folders}
        assert by_name["Supplier"].parent_folder_id == existing.id
        assert first.folder_id == by_name["Supplier"].id
        assert second.folder_id == by_name["Supplier"].id
        assert result["operation"] == "organize_item_folders"
        await session.rollback()


def test_item_folder_specialist_rejects_cycles_and_more_than_500_assignments() -> None:
    cycle_issues = validate_specialist_operation(
        "organize_item_folders",
        {
            "folders": [
                {"key": "one", "name": "One", "parent_key": "two"},
                {"key": "two", "name": "Two", "parent_key": "one"},
            ],
            "assignments": [{"item_id": str(uuid4()), "folder_key": "one"}],
        },
    )
    assert any("acyclic" in issue.message for issue in cycle_issues)

    assignments = [
        {"item_id": str(uuid4()), "folder_key": "items"}
        for _ in range(501)
    ]
    assert validate_specialist_operation(
        "organize_item_folders",
        {
            "folders": [{"key": "items", "name": "Items"}],
            "assignments": assignments[:500],
        },
    ) == []

    boundary_issues = validate_specialist_operation(
        "organize_item_folders",
        {
            "folders": [{"key": "items", "name": "Items"}],
            "assignments": assignments,
        },
    )
    assert any(issue.path == "assignments" and "500" in issue.message for issue in boundary_issues)


@pytest.mark.asyncio
async def test_item_folder_specialist_rejects_invalid_and_restricted_items() -> None:
    async with SessionLocal() as session:
        owner, project, _board = await seed_context(session)
        item = ModelObject(
            project_id=project.id, object_type="application", name="Restricted app", metadata_values={},
        )
        editor = User(
            email=f"folder-editor-{uuid4()}@example.com",
            password_hash="not-used-in-this-test",
            display_name="Folder Editor",
            is_active=True,
        )
        session.add_all([item, editor])
        await session.flush()
        session.add_all([
            ProjectMembership(project_id=project.id, user_id=editor.id, role="editor"),
            ContentAccessPolicy(
                project_id=project.id,
                resource_type="model_object",
                resource_id=item.id,
                created_by_id=owner.id,
                updated_by_id=owner.id,
            ),
        ])
        await session.flush()

        with pytest.raises(DomainNotFoundError, match="outside this project"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=owner.id,
                operation="organize_item_folders",
                payload={
                    "folders": [{"key": "apps", "name": "Apps"}],
                    "assignments": [{"item_id": str(uuid4()), "folder_key": "apps"}],
                },
            )

        with pytest.raises(DomainPermissionError, match="unavailable or read-only"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=editor.id,
                operation="organize_item_folders",
                payload={
                    "folders": [{"key": "restricted", "name": "Restricted"}],
                    "assignments": [{"item_id": str(item.id), "folder_key": "restricted"}],
                },
            )
        await session.rollback()


async def seed_context(session):
    user = User(
        email=f"specialist-{uuid4()}@example.com",
        password_hash="not-used-in-this-test",
        display_name="Specialist Author",
        is_active=True,
    )
    organization = Organization(name="Specialist Org")
    session.add_all([user, organization])
    await session.flush()
    project = Project(
        name="Specialist Project",
        description="",
        owner_id=user.id,
        organization_id=organization.id,
    )
    session.add(project)
    await session.flush()
    board = Board(project_id=project.id, name="Specialist Board", camera={}, layers=[], revision=0)
    session.add(board)
    await session.flush()
    return user, project, board


@pytest.mark.parametrize("domain", ["org_chart", "dbml", "timeline", "generic_canvas"])
@pytest.mark.asyncio
async def test_ai_specialist_create_avoids_cross_domain_canvas_content(domain: str) -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        board.camera = {"focusX": 250, "focusY": 250}
        obstacle = CanvasNode(
            board_id=board.id,
            node_type="container",
            x=0,
            y=0,
            width=500,
            height=500,
            style={},
            label={"text": "Existing content"},
            payload={},
            sort_order=0,
        )
        session.add(obstacle)
        await session.flush()
        operation_and_payload = {
            "org_chart": ("create_org_chart", {
                "board_id": str(board.id), "base_revision": 0, "name": "Leadership",
                "roles": [{"key": "ceo", "name": "CEO"}],
            }),
            "dbml": ("create_dbml_database", {
                "board_id": str(board.id), "base_revision": 0, "name": "application",
                "tables": [{"name": "users", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]}],
            }),
            "timeline": ("create_timeline", {
                "board_id": str(board.id), "base_revision": 0, "name": "Release plan",
                "lanes": [{"key": "work", "label": "Work"}],
            }),
            "generic_canvas": ("create_generic_canvas", {
                "board_id": str(board.id), "base_revision": 0,
                "nodes": [{"key": "group", "node_type": "container", "label": "New group"}],
            }),
        }
        operation, payload = operation_and_payload[domain]

        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation=operation,
            payload=payload,
            placement_policy=CanvasPlacementPolicy.AVOID_OVERLAP,
        )

        placement = result["placement"]
        resolved = CanvasRect(**{
            "x": placement["resolvedBounds"]["x"],
            "y": placement["resolvedBounds"]["y"],
            "width": placement["resolvedBounds"]["width"],
            "height": placement["resolvedBounds"]["height"],
        })
        assert placement["policy"] == "avoid_overlap"
        assert placement["moved"] is True
        assert not resolved.overlaps(CanvasRect(0, 0, 500, 500).expanded(80))
        await session.rollback()


def test_specialist_registry_exposes_exact_handlers_and_strict_schemas() -> None:
    assert set(SPECIALIST_OPERATION_HANDLERS) == set(SPECIALIST_OPERATION_NAMES)
    assert "create_org_chart" in SPECIALIST_OPERATION_HANDLERS
    schema = specialist_operation_json_schema("create_dbml_database")
    assert schema["additionalProperties"] is False
    assert {"board_id", "base_revision", "name", "tables"}.issubset(schema["required"])
    guide_schema = specialist_operation_json_schema("create_board_guide")
    assert guide_schema["additionalProperties"] is False
    assert {
        "board_id", "expected_board_revision", "title", "summary",
    }.issubset(guide_schema["required"])
    for operation, required in {
        "delete_timeline": {
            "timeline_id", "board_id", "base_revision", "expected_revision",
            "confirmed_user_intent", "confirm_delete", "deletion_reason",
        },
        "delete_document": {
            "document_id", "expected_updated_at", "confirmed_user_intent",
            "confirm_delete", "deletion_reason",
        },
    }.items():
        delete_schema = specialist_operation_json_schema(operation)
        assert delete_schema["additionalProperties"] is False
        assert required.issubset(delete_schema["required"])


@pytest.mark.asyncio
async def test_agent_uses_dedicated_revision_checked_board_guide_operations() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_board_guide",
            payload={
                "board_id": str(board.id),
                "expected_board_revision": board.revision,
                "title": "Assistant choices",
                "summary": "Compare the manual and assisted paths.",
                "content": "## Manual path\n\nA person prepares the definition.",
                "references": [{"type": "board", "board_id": str(board.id)}],
            },
        )
        guide = await session.get(ProjectDocument, UUID(created["entity"]["id"]))
        assert guide is not None
        assert guide.document_kind == "board_guide"
        assert guide.revision == 1
        first_digest = guide.content_digest

        revised = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="revise_board_guide",
            payload={
                "guide_id": str(guide.id),
                "board_id": str(board.id),
                "expected_board_revision": board.revision,
                "expected_guide_revision": 1,
                "title": "Assistant choices",
                "summary": "Compare the complete manual and assisted paths.",
                "content": "## Assisted path\n\nAI proposes a cited draft for review.",
                "references": [{"type": "board", "board_id": str(board.id)}],
            },
        )
        assert revised["data"]["guide_revision"] == 2
        assert guide.revision == 2
        assert guide.content_digest != first_digest
        await session.rollback()


@pytest.mark.parametrize("operation", ["delete_timeline", "delete_document"])
def test_delete_registry_rejects_payload_without_explicit_user_intent_proof(operation: str) -> None:
    issues = validate_specialist_operation(operation, {})
    assert issues
    paths = {issue.path for issue in issues}
    assert {"confirmed_user_intent", "confirm_delete", "deletion_reason"}.issubset(paths)


@pytest.mark.parametrize(
    "operation,payload,expected",
    [
        ("patch_org_chart", {
            "chart_node_id": str(uuid4()), "base_revision": 0, "expected_revision": 0,
            "roles": [{"key": "same", "name": "One"}, {"key": "same", "name": "Two"}],
        }, "unique"),
        ("apply_dbml_schema_patch", {
            "database_node_id": str(uuid4()), "base_revision": 0, "expected_revision": 0,
            "tables": [
                {"name": "users", "columns": [{"name": "id"}]},
                {"name": "users", "columns": [{"name": "id"}]},
            ],
        }, "unique"),
        ("patch_timeline", {
            "timeline_id": str(uuid4()), "board_id": str(uuid4()),
            "base_revision": 0, "expected_revision": 0,
            "dependencies": [
                {"predecessor_key": "a", "successor_key": "b"},
                {"predecessor_key": "b", "successor_key": "a"},
            ],
        }, "acyclic"),
        ("patch_generic_canvas", {
            "board_id": str(uuid4()), "expected_revision": 0,
            "nodes": [{"key": "a"}],
            "edges": [{"key": "bad", "source_key": "a", "target_key": "missing"}],
        }, "missing node"),
    ],
)
def test_patch_validators_reject_self_contained_semantic_errors_before_apply(
    operation: str,
    payload: dict,
    expected: str,
) -> None:
    issues = validate_specialist_operation(operation, payload)
    assert issues
    assert expected in " ".join(issue.message for issue in issues)


@pytest.mark.asyncio
async def test_org_chart_operation_mutates_and_flushes_without_committing() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_org_chart",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Leadership",
                "roles": [
                    {"key": "ceo", "name": "Chief executive"},
                    {"key": "cto", "name": "Technology lead"},
                ],
                "reporting_lines": [{"manager_key": "ceo", "report_key": "cto"}],
            },
        )
        assert result["board_revision"] == 1
        nodes = list(await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board.id)))
        edges = list(await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == board.id)))
        root = next(node for node in nodes if node.payload.get("orgChart") is True)
        roles = [node for node in nodes if node.payload.get("orgChartRole") is True]
        assert len(roles) == 2
        assert len(edges) == 1
        assert all(node.payload["orgChartId"] == str(root.id) for node in roles)
        await session.rollback()

    async with SessionLocal() as check:
        assert int(await check.scalar(select(func.count(CanvasNode.id))) or 0) == 0


@pytest.mark.asyncio
async def test_dbml_operation_creates_canonical_graph_and_version() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_dbml_database",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "application",
                "tables": [
                    {"name": "users", "columns": [{"name": "id", "data_type": "uuid", "primary_key": True}]},
                    {"name": "posts", "columns": [{"name": "author_id", "data_type": "uuid"}]},
                ],
                "relationships": [{
                    "key": "post-author",
                    "from_table": "posts",
                    "from_columns": ["author_id"],
                    "to_table": "users",
                    "to_columns": ["id"],
                }],
            },
        )
        assert "Ref:" in result["data"]["canonical_dbml"]
        root = await session.scalar(select(CanvasNode).where(CanvasNode.node_type == "dbmlDatabase"))
        assert root is not None
        assert root.payload["dbmlTableCount"] == 2
        assert root.style["dbmlViewLayouts"] == {"version": 1, "views": {}}
        assert root.payload["dbmlVersions"][0]["sequence"] == 1
        version = await session.scalar(select(DbmlVersion))
        assert version is not None
        assert version.schema_snapshot["tables"][0]["qualifiedName"] == "public.posts"
        assert version.schema_snapshot["relationships"][0]["cardinality"] == "one_to_many"
        assert version.schema_snapshot["relationships"][0]["fromTable"] == "public.users"
        assert int(await session.scalar(select(func.count(DbmlVersion.id))) or 0) == 1
        await session.rollback()


@pytest.mark.asyncio
async def test_org_chart_patch_preserves_manual_connector_route() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_org_chart",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Leadership",
                "roles": [
                    {"key": "ceo", "name": "Chief executive"},
                    {"key": "cto", "name": "Technology lead"},
                ],
                "reporting_lines": [{"manager_key": "ceo", "report_key": "cto"}],
            },
        )
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        edge.source = {"port": "right", "offset": 0.25}
        edge.target = {"port": "left", "offset": 0.75}
        edge.waypoints = [{"x": 410.0, "y": 220.0}, {"x": 410.0, "y": 440.0}]
        edge.routing = "straight"
        edge.style = {**edge.style, "manualRoute": True}
        await session.flush()

        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="patch_org_chart",
            payload={
                "chart_node_id": created["entity"]["id"],
                "base_revision": 1,
                "expected_revision": 0,
                "name": "Leadership team",
            },
        )

        assert edge.source == {"port": "right", "offset": 0.25}
        assert edge.target == {"port": "left", "offset": 0.75}
        assert edge.waypoints == [{"x": 410.0, "y": 220.0}, {"x": 410.0, "y": 440.0}]
        assert edge.routing == "straight"
        assert edge.style["manualRoute"] is True
        assert edge.style["orgChartReporting"] is True
        await session.rollback()


@pytest.mark.asyncio
async def test_dbml_patch_preserves_manual_connector_route() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_dbml_database",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "application",
                "tables": [
                    {"name": "users", "columns": [{"name": "id", "data_type": "uuid"}]},
                    {"name": "posts", "columns": [{"name": "author_id", "data_type": "uuid"}]},
                ],
                "relationships": [{
                    "key": "post-author",
                    "from_table": "posts",
                    "from_columns": ["author_id"],
                    "to_table": "users",
                    "to_columns": ["id"],
                }],
            },
        )
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        edge.source = {"port": "bottom", "offset": 0.25}
        edge.target = {"port": "top", "offset": 0.75}
        edge.waypoints = [{"x": 320.0, "y": 600.0}, {"x": 780.0, "y": 600.0}]
        edge.routing = "straight"
        edge.style = {**edge.style, "manualRoute": True}
        await session.flush()

        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="apply_dbml_schema_patch",
            payload={
                "database_node_id": created["entity"]["id"],
                "base_revision": 1,
                "expected_revision": 0,
                "description": "Documented schema",
            },
        )

        assert edge.source == {"port": "bottom", "offset": 0.25}
        assert edge.target == {"port": "top", "offset": 0.75}
        assert edge.waypoints == [{"x": 320.0, "y": 600.0}, {"x": 780.0, "y": 600.0}]
        assert edge.routing == "straight"
        assert edge.style["manualRoute"] is True
        assert edge.style["dbmlRelationship"] is True
        await session.rollback()


@pytest.mark.asyncio
async def test_dbml_patch_reconciles_duplicate_relationship_edges() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_dbml_database",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "application",
                "tables": [
                    {"name": "users", "columns": [{"name": "id", "data_type": "uuid"}]},
                    {"name": "posts", "columns": [{"name": "author_id", "data_type": "uuid"}]},
                ],
                "relationships": [{
                    "key": "post-author",
                    "from_table": "posts",
                    "from_columns": ["author_id"],
                    "to_table": "users",
                    "to_columns": ["id"],
                }],
            },
        )
        edge = await session.scalar(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
        ))
        assert edge is not None
        duplicate = CanvasEdge(
            board_id=edge.board_id,
            source_node_id=edge.source_node_id,
            target_node_id=edge.target_node_id,
            source=dict(edge.source),
            target=dict(edge.target),
            waypoints=list(edge.waypoints),
            routing=edge.routing,
            style=dict(edge.style),
            label=edge.label,
            directed=edge.directed,
            rewirable=edge.rewirable,
        )
        session.add(duplicate)
        await session.flush()

        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="apply_dbml_schema_patch",
            payload={
                "database_node_id": created["entity"]["id"],
                "base_revision": 1,
                "expected_revision": 0,
                "description": "Duplicate relationship repaired",
            },
        )

        live_edges = list(await session.scalars(select(CanvasEdge).where(
            CanvasEdge.board_id == board.id,
            CanvasEdge.deleted_at.is_(None),
            CanvasEdge.style["dbmlRelationship"].as_boolean() == True,  # noqa: E712
        )))
        assert len(live_edges) == 1
        await session.rollback()


@pytest.mark.asyncio
async def test_dbml_patch_keeps_new_and_existing_children_on_database_layer() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id,
            operation="create_dbml_database",
            payload={
                "board_id": str(board.id), "base_revision": 0, "name": "Client model",
                "tables": [{"name": "people", "columns": [{"name": "id", "data_type": "uuid"}]}],
            },
        )
        original = list((await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        ))).all())
        root = next(node for node in original if node.node_type == "dbmlDatabase")
        assert root.id == UUID(created["entity"]["id"])
        root.layer_index = 3
        await session.flush()

        await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id,
            operation="apply_dbml_schema_patch",
            payload={
                "database_node_id": str(root.id), "base_revision": 1,
                "expected_revision": 0,
                "tables": [
                    {"name": "people", "columns": [{"name": "id", "data_type": "uuid"}]},
                    {"name": "sessions", "columns": [{"name": "id", "data_type": "uuid"}]},
                ],
                "table_groups": [{"name": "Sign-in and access", "table_names": ["public.sessions"]}],
            },
        )
        nodes = list((await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        ))).all())
        assert {node.node_type for node in nodes} == {"dbmlDatabase", "dbmlTableGroup", "dbmlTable"}
        assert {node.layer_index for node in nodes} == {3}
        await session.rollback()


@pytest.mark.asyncio
async def test_dbml_patch_preserves_table_positions_when_groups_change() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id,
            operation="create_dbml_database",
            payload={
                "board_id": str(board.id), "base_revision": 0, "name": "Platform",
                "tables": [
                    {"name": "catalogues", "columns": [{"name": "id", "data_type": "uuid"}]},
                    {"name": "offerings", "columns": [{"name": "id", "data_type": "uuid"}]},
                    {"name": "legacy", "columns": [{"name": "id", "data_type": "uuid"}]},
                ],
                "table_groups": [
                    {"name": "Live catalogue", "table_names": ["public.legacy"]},
                    {"name": "Target catalogue", "table_names": ["public.catalogues", "public.offerings"]},
                ],
            },
        )
        root = await session.get(CanvasNode, UUID(created["entity"]["id"]))
        assert root is not None
        before = list((await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        ))).all())
        live_before = next(node for node in before if node.label.get("text") == "Live catalogue")
        catalogue_before = next(node for node in before if node.label.get("text") == "public.catalogues")
        # Reproduce an older save that updated the semantic parent without
        # moving the table out of the previous group's canvas bounds.
        catalogue_before.parent_node_id = live_before.id
        await session.flush()
        previous_position = (catalogue_before.x, catalogue_before.y)
        assert catalogue_before.parent_node_id == live_before.id
        assert not (
            live_before.x <= catalogue_before.x
            and live_before.y <= catalogue_before.y
            and catalogue_before.x + catalogue_before.width <= live_before.x + live_before.width
            and catalogue_before.y + catalogue_before.height <= live_before.y + live_before.height
        )

        await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id,
            operation="apply_dbml_schema_patch",
            payload={
                "database_node_id": str(root.id), "base_revision": 1, "expected_revision": 0,
                "table_groups": [
                    {"name": "Live catalogue", "table_names": ["public.catalogues", "public.legacy"]},
                    {"name": "Target catalogue", "table_names": ["public.offerings"]},
                ],
            },
        )
        after = list((await session.scalars(select(CanvasNode).where(
            CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
        ))).all())
        live_after = next(node for node in after if node.label.get("text") == "Live catalogue")
        catalogue_after = next(node for node in after if node.label.get("text") == "public.catalogues")
        assert catalogue_after.parent_node_id == live_after.id
        assert (catalogue_after.x, catalogue_after.y) == previous_position
        assert live_after.x <= catalogue_after.x
        assert live_after.y <= catalogue_after.y
        assert catalogue_after.x + catalogue_after.width <= live_after.x + live_after.width
        assert catalogue_after.y + catalogue_after.height <= live_after.y + live_after.height
        await session.rollback()


def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


@pytest.mark.asyncio
async def test_dbml_patch_places_new_tables_inside_their_group_without_ratcheting_frames() -> None:
    """Repeated schema patches keep a conceptual database compact.

    A table added to an existing group used to land below the whole database,
    stretching its group and the database frame, and every frame only ever grew.
    """
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        columns = [{"name": "id", "data_type": "uuid"}, *[
            {"name": f"field_{index}", "data_type": "text"} for index in range(12)
        ]]
        tables = [{"name": name, "columns": columns} for name in ("people", "roles", "invoices")]
        groups = [
            {"name": "People", "table_names": ["public.people", "public.roles"]},
            {"name": "Finance", "table_names": ["public.invoices"]},
        ]
        created = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id,
            operation="create_dbml_database",
            payload={"board_id": str(board.id), "base_revision": 0, "name": "Client Cell",
                     "tables": tables, "table_groups": groups},
        )
        root = await session.get(CanvasNode, UUID(created["entity"]["id"]))
        assert root is not None
        root.style = {**dict(root.style or {}), "dbmlViewType": "conceptual"}
        await session.flush()

        async def patch(next_tables: list[dict], next_groups: list[dict]) -> list[CanvasNode]:
            await session.refresh(board)
            await session.refresh(root)
            await apply_specialist_operation(
                session, project_id=project.id, user_id=user.id,
                operation="apply_dbml_schema_patch",
                payload={"database_node_id": str(root.id), "base_revision": board.revision,
                         "expected_revision": root.revision, "tables": next_tables, "table_groups": next_groups},
            )
            return list((await session.scalars(select(CanvasNode).where(
                CanvasNode.board_id == board.id, CanvasNode.deleted_at.is_(None),
            ))).all())

        def shown(node: CanvasNode) -> tuple[float, float, float, float]:
            return (node.x, node.y, node.width, 64.0 if node.node_type == "dbmlTable" else node.height)

        nodes = await patch(tables, groups)
        settled = {node.id: shown(node) for node in nodes}
        settled_height = next(node.height for node in nodes if node.node_type == "dbmlDatabase")
        settled_people = next(shown(node) for node in nodes if node.label.get("text") == "People")
        nodes = await patch(tables, groups)
        assert {node.id: shown(node) for node in nodes} == settled

        settled_finance = next(shown(node) for node in nodes if node.label.get("text") == "Finance")
        arrivals = ("identifiers", "addresses", "contacts", "documents", "consents", "notes", "aliases", "links")
        for name in arrivals:
            tables = [*tables, {"name": name, "columns": columns}]
            groups[0]["table_names"].append(f"public.{name}")
            nodes = await patch(tables, groups)

        by_label = {node.label.get("text"): node for node in nodes}
        database = next(node for node in nodes if node.node_type == "dbmlDatabase")
        frames = [node for node in nodes if node.node_type == "dbmlTableGroup"]
        people = by_label["People"]
        members = [node for node in nodes if node.parent_node_id == people.id]
        assert len(members) == 2 + len(arrivals)
        for table in members:
            left, top, width, height = shown(table)
            assert people.x < left and left + width < people.x + people.width
            assert people.y < top and top + height < people.y + people.height
        assert (people.x, people.y, people.width) == settled_people[:3]
        assert people.y + people.height == max(
            settled_people[1] + settled_people[3],
            max(shown(table)[1] + 64.0 for table in members) + 14.0,
        )
        assert people.y + people.height > settled_people[1] + settled_people[3]
        finance = by_label["Finance"]
        assert finance.y > settled_finance[1]
        assert next(node for node in nodes if node.parent_node_id == finance.id).y > finance.y
        assert not any(_rects_overlap(shown(a), shown(b)) for a in frames for b in frames if a is not b)
        content_bottom = max(node.y + node.height for node in frames)
        assert database.height == max(settled_height, content_bottom + 24.0 - database.y)
        await session.rollback()


@pytest.mark.asyncio
async def test_timeline_operation_persists_semantic_rows_and_keys() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_timeline",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Release plan",
                "range_start": "2026-01-01",
                "range_end": "2026-01-31",
                "lanes": [{"key": "delivery", "label": "Delivery"}],
                "activities": [
                    {
                        "key": "build", "title": "Build", "lane_key": "delivery",
                        "start_date": "2026-01-02", "finish_date": "2026-01-20",
                    },
                    {
                        "key": "ship", "title": "Ship", "lane_key": "delivery", "is_milestone": True,
                        "start_date": "2026-01-22", "finish_date": "2026-01-22",
                    },
                ],
                "dependencies": [{"predecessor_key": "build", "successor_key": "ship"}],
            },
        )
        timeline = await session.get(Timeline, UUID(result["entity"]["id"]))
        assert timeline is not None
        assert set(timeline.display_config["semanticKeys"]["activities"]) == {"build", "ship"}
        assert int(await session.scalar(select(func.count(TimelineLane.id))) or 0) == 1
        assert int(await session.scalar(select(func.count(Task.id))) or 0) == 2
        assert int(await session.scalar(select(func.count(TimelineTask.id))) or 0) == 2
        assert int(await session.scalar(select(func.count(TimelineDependency.id))) or 0) == 1
        await session.rollback()


@pytest.mark.asyncio
async def test_document_and_generic_operations_enforce_context_and_revision() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        document_result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_document",
            payload={"project_id": str(project.id), "title": "Runbook", "content": "Safe\r\ncontent"},
        )
        document = await session.get(ProjectDocument, UUID(document_result["entity"]["id"]))
        assert document is not None and document.content == "Safe\ncontent"

        generic_result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_generic_canvas",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "nodes": [
                    {"key": "one", "label": "One"},
                    {"key": "two", "label": "Two"},
                ],
                "edges": [{"key": "link", "source_key": "one", "target_key": "two"}],
            },
        )
        assert generic_result["board_revision"] == 1
        with pytest.raises(DomainConflictError, match="stale board revision"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="create_generic_canvas",
                payload={
                    "board_id": str(board.id),
                    "base_revision": 0,
                    "nodes": [{"key": "stale", "label": "Stale"}],
                },
            )
        await session.rollback()


@pytest.mark.asyncio
async def test_specialist_operations_reject_non_editor_creator() -> None:
    async with SessionLocal() as session:
        _owner, project, _board = await seed_context(session)
        outsider = User(
            email=f"outsider-{uuid4()}@example.com",
            password_hash="not-used-in-this-test",
            display_name="Outsider",
            is_active=True,
        )
        session.add(outsider)
        await session.flush()
        with pytest.raises(DomainPermissionError, match="editor or administrator"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=outsider.id,
                operation="create_document",
                payload={"project_id": str(project.id), "title": "Forbidden"},
            )
        await session.rollback()


@pytest.mark.asyncio
async def test_failed_sibling_can_be_rolled_back_by_outer_transaction() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_org_chart",
            payload={
                "board_id": str(board.id), "base_revision": 0, "name": "Transient",
                "roles": [{"key": "lead", "name": "Lead"}],
            },
        )
        with pytest.raises(DomainConflictError):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="create_generic_canvas",
                payload={
                    "board_id": str(board.id), "base_revision": 0,
                    "nodes": [{"key": "stale", "label": "Stale"}],
                },
            )
        await session.rollback()

    async with SessionLocal() as check:
        assert int(await check.scalar(select(func.count(CanvasNode.id))) or 0) == 0


@pytest.mark.asyncio
async def test_all_specialist_patch_entrypoints_update_existing_state() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        org = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="create_org_chart",
            payload={
                "board_id": str(board.id), "base_revision": 0, "name": "Old team",
                "roles": [{"key": "lead", "name": "Lead"}],
            },
        )
        org_updated = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="patch_org_chart",
            payload={
                "chart_node_id": org["entity"]["id"], "base_revision": 1,
                "expected_revision": 0, "name": "New team",
            },
        )
        assert "New team" in org_updated["summary"]

        dbml = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="create_dbml_database",
            payload={
                "board_id": str(board.id), "base_revision": 2, "name": "app",
                "tables": [{"name": "users", "columns": [{"name": "id", "data_type": "uuid"}]}],
            },
        )
        dbml_updated = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="apply_dbml_schema_patch",
            payload={
                "database_node_id": dbml["entity"]["id"], "base_revision": 3,
                "expected_revision": 0, "description": "Updated schema",
            },
        )
        assert "Updated schema" in dbml_updated["data"]["canonical_dbml"]
        assert int(await session.scalar(select(func.count(DbmlVersion.id))) or 0) == 2

        timeline = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="create_timeline",
            payload={
                "board_id": str(board.id), "base_revision": 4, "name": "Old plan",
                "lanes": [{"key": "lane", "label": "Lane"}],
            },
        )
        timeline_updated = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="patch_timeline",
            payload={
                "timeline_id": timeline["entity"]["id"], "board_id": str(board.id),
                "base_revision": 5, "expected_revision": 0, "name": "New plan",
            },
        )
        assert "New plan" in timeline_updated["summary"]

        generic = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="create_generic_canvas",
            payload={
                "board_id": str(board.id), "base_revision": 6,
                "nodes": [{"key": "one", "label": "One"}, {"key": "two", "label": "Two"}],
                "edges": [{"key": "link", "source_key": "one", "target_key": "two"}],
            },
        )
        assert generic["board_revision"] == 7
        generic_updated = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="patch_generic_canvas",
            payload={"board_id": str(board.id), "expected_revision": 7, "edges": []},
        )
        assert generic_updated["board_revision"] == 8

        document = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="create_document",
            payload={"project_id": str(project.id), "title": "Guide", "content": "First"},
        )
        updated_document = await apply_specialist_operation(
            session, project_id=project.id, user_id=user.id, operation="patch_document",
            payload={"document_id": document["entity"]["id"], "content": "Second", "content_mode": "append"},
        )
        assert "First\\n\\nSecond" in updated_document["data"]["semantic"]
        await session.rollback()


@pytest.mark.asyncio
async def test_delete_timeline_soft_deletes_graph_and_removes_owned_schedule_rows() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_timeline",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "name": "Disposable plan",
                "lanes": [{"key": "lane", "label": "Lane"}],
                "activities": [{
                    "key": "task",
                    "title": "Reusable task",
                    "lane_key": "lane",
                    "start_date": "2026-01-01",
                    "finish_date": "2026-01-02",
                }],
            },
        )
        timeline_id = UUID(created["entity"]["id"])
        timeline = await session.get(Timeline, timeline_id)
        root = await session.get(CanvasNode, UUID(created["data"]["canvas_node_id"]))
        assert timeline is not None and root is not None
        other = CanvasNode(board_id=board.id, node_type="rect", label={"text": "Other"})
        session.add(other)
        await session.flush()
        connected = CanvasEdge(
            board_id=board.id,
            source_node_id=root.id,
            target_node_id=other.id,
            label="Connected",
        )
        reference_board = Board(
            project_id=project.id,
            name="Reference board",
            camera={},
            layers=[],
            revision=0,
        )
        session.add(reference_board)
        await session.flush()
        reference_root = CanvasNode(
            board_id=reference_board.id,
            model_object_id=timeline.model_object_id,
            node_type="timeline",
            label={"text": timeline.name},
            payload={"timelineId": str(timeline.id), "displayMode": "both"},
        )
        reference_other = CanvasNode(
            board_id=reference_board.id,
            node_type="rect",
            label={"text": "Reference other"},
        )
        session.add_all([connected, reference_root, reference_other])
        await session.flush()
        reference_edge = CanvasEdge(
            board_id=reference_board.id,
            source_node_id=reference_root.id,
            target_node_id=reference_other.id,
            label="Reference connected",
        )
        reference_placement = TimelinePlacement(
            board_id=reference_board.id,
            timeline_id=timeline.id,
            canvas_node_id=reference_root.id,
        )
        session.add_all([reference_edge, reference_placement])
        await session.flush()

        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="delete_timeline",
            payload={
                "timeline_id": str(timeline.id),
                "board_id": str(board.id),
                "base_revision": 1,
                "expected_revision": 0,
                "confirmed_user_intent": "delete_timeline",
                "confirm_delete": True,
                "deletion_reason": "The user explicitly requested removal of this obsolete plan.",
            },
        )

        assert result["operation"] == "delete"
        assert result["board_revision"] == 2
        assert result["data"]["deleted_placement_count"] == 2
        assert len(result["data"]["affected_boards"]) == 2
        assert timeline.deleted_at is not None
        assert root.deleted_at is not None
        assert connected.deleted_at is not None
        assert reference_root.deleted_at is not None
        assert reference_edge.deleted_at is not None
        assert reference_board.revision == 1
        timeline_object = await session.get(ModelObject, timeline.model_object_id)
        assert timeline_object is not None and timeline_object.deleted_at is not None
        assert int(await session.scalar(select(func.count(TimelinePlacement.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(TimelineLane.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(TimelineTask.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(TimelineDependency.id))) or 0) == 0
        assert int(await session.scalar(select(func.count(Task.id))) or 0) == 1
        await session.rollback()


@pytest.mark.asyncio
async def test_delete_document_requires_exact_revision_and_soft_deletes_only_document() -> None:
    async with SessionLocal() as session:
        user, project, _board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_document",
            payload={"project_id": str(project.id), "title": "Old guide", "content": "obsolete"},
        )
        document = await session.get(ProjectDocument, UUID(created["entity"]["id"]))
        assert document is not None
        with pytest.raises(DomainConflictError, match="expected_updated_at"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="delete_document",
                payload={
                    "document_id": str(document.id),
                    "expected_updated_at": "2000-01-01T00:00:00Z",
                    "confirmed_user_intent": "delete_document",
                    "confirm_delete": True,
                    "deletion_reason": "The user explicitly requested deletion of this old guide.",
                },
            )
        assert document.deleted_at is None

        result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="delete_document",
            payload={
                "document_id": str(document.id),
                "expected_updated_at": document.updated_at.isoformat(),
                "confirmed_user_intent": "delete_document",
                "confirm_delete": True,
                "deletion_reason": "The user explicitly requested deletion of this old guide.",
            },
        )
        assert result["operation"] == "delete"
        assert document.deleted_at is not None
        await session.rollback()


@pytest.mark.asyncio
async def test_delete_rolls_back_when_a_later_sibling_fails() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        document_result = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_document",
            payload={"project_id": str(project.id), "title": "Keep after rollback"},
        )
        await session.commit()
        document = await session.get(ProjectDocument, UUID(document_result["entity"]["id"]))
        assert document is not None
        await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="delete_document",
            payload={
                "document_id": str(document.id),
                "expected_updated_at": document.updated_at.isoformat(),
                "confirmed_user_intent": "delete_document",
                "confirm_delete": True,
                "deletion_reason": "Requested deletion that must roll back with its sibling.",
            },
        )
        with pytest.raises(DomainConflictError, match="stale board revision"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="create_generic_canvas",
                payload={
                    "board_id": str(board.id),
                    "base_revision": 99,
                    "nodes": [{"key": "failure", "label": "Failure"}],
                },
            )
        await session.rollback()

    async with SessionLocal() as check:
        restored = await check.get(ProjectDocument, UUID(document_result["entity"]["id"]))
        assert restored is not None and restored.deleted_at is None


@pytest.mark.asyncio
async def test_delete_operations_do_not_cross_project_ownership_boundaries() -> None:
    async with SessionLocal() as session:
        user, project, _board = await seed_context(session)
        other_project = Project(
            name="Other deletion project",
            description="",
            owner_id=user.id,
            organization_id=project.organization_id,
        )
        session.add(other_project)
        await session.flush()
        other_board = Board(
            project_id=other_project.id,
            name="Other board",
            camera={},
            layers=[],
            revision=0,
        )
        other_document = ProjectDocument(
            project_id=other_project.id,
            title="Other document",
            content="",
            created_by_id=user.id,
            updated_by_id=user.id,
        )
        session.add_all([other_board, other_document])
        await session.flush()
        other_timeline = await apply_specialist_operation(
            session,
            project_id=other_project.id,
            user_id=user.id,
            operation="create_timeline",
            payload={
                "board_id": str(other_board.id),
                "base_revision": 0,
                "name": "Other timeline",
                "lanes": [{"key": "lane", "label": "Lane"}],
            },
        )

        with pytest.raises(DomainNotFoundError, match="board was not found"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="delete_timeline",
                payload={
                    "timeline_id": other_timeline["entity"]["id"],
                    "board_id": str(other_board.id),
                    "base_revision": 1,
                    "expected_revision": 0,
                    "confirmed_user_intent": "delete_timeline",
                    "confirm_delete": True,
                    "deletion_reason": "Explicitly requested deletion across the wrong project.",
                },
            )
        with pytest.raises(DomainNotFoundError, match="document was not found"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="delete_document",
                payload={
                    "document_id": str(other_document.id),
                    "expected_updated_at": other_document.updated_at.isoformat(),
                    "confirmed_user_intent": "delete_document",
                    "confirm_delete": True,
                    "deletion_reason": "Explicitly requested deletion across the wrong project.",
                },
            )
        assert other_document.deleted_at is None
        await session.rollback()


@pytest.mark.asyncio
async def test_generic_canvas_creates_assigns_and_authoritatively_unfiles_flat_folders() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        created = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="create_generic_canvas",
            payload={
                "board_id": str(board.id),
                "base_revision": 0,
                "folders": [{"key": "apps", "name": "Applications", "sort_order": 3}],
                "nodes": [
                    {"key": "visual", "node_type": "container", "label": "Visual grouping"},
                    {
                        "key": "portal",
                        "label": "Portal",
                        "parent_key": "visual",
                        "object_type": "application",
                        "object_name": "Portal",
                        "folder_key": "apps",
                    },
                ],
            },
        )
        folder_id = UUID(created["data"]["folders"][0]["id"])
        folder = await session.get(ModelObjectFolder, folder_id)
        portal_node = await session.scalar(select(CanvasNode).where(
            CanvasNode.board_id == board.id,
            CanvasNode.payload["specialistKey"].as_string() == "portal",
        ))
        assert folder is not None and folder.sort_order == 3
        assert portal_node is not None and portal_node.parent_node_id is not None
        portal_object = await session.get(ModelObject, portal_node.model_object_id)
        assert portal_object is not None and portal_object.folder_id == folder.id
        assert portal_node.payload["modelObjectFolderId"] == str(folder.id)

        updated = await apply_specialist_operation(
            session,
            project_id=project.id,
            user_id=user.id,
            operation="patch_generic_canvas",
            payload={
                "board_id": str(board.id),
                "expected_revision": 1,
                "folders": [],
                "nodes": [
                    {"key": "visual", "node_type": "container", "label": "Visual grouping"},
                    {
                        "key": "portal",
                        "label": "Portal",
                        "parent_key": "visual",
                        "model_object_id": str(portal_object.id),
                        "folder_key": None,
                    },
                ],
            },
        )
        assert updated["data"]["folders"] == []
        assert portal_object.folder_id is None
        assert "modelObjectFolderId" not in portal_node.payload
        assert await session.get(ModelObjectFolder, folder.id) is folder
        await session.rollback()


@pytest.mark.asyncio
async def test_generic_canvas_rejects_cross_project_folder_assignment_before_graph_mutation() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        other_project = Project(
            name="Other project",
            description="",
            owner_id=user.id,
            organization_id=project.organization_id,
        )
        session.add(other_project)
        await session.flush()
        foreign_folder = ModelObjectFolder(
            project_id=other_project.id,
            name="Foreign folder",
            sort_order=0,
        )
        session.add(foreign_folder)
        await session.flush()

        with pytest.raises(DomainPermissionError, match="operation project"):
            await apply_specialist_operation(
                session,
                project_id=project.id,
                user_id=user.id,
                operation="create_generic_canvas",
                payload={
                    "board_id": str(board.id),
                    "base_revision": 0,
                    "folders": [{
                        "key": "foreign",
                        "name": foreign_folder.name,
                        "existing_folder_id": str(foreign_folder.id),
                    }],
                    "nodes": [{
                        "key": "app",
                        "label": "App",
                        "object_type": "application",
                        "object_name": "App",
                        "folder_key": "foreign",
                    }],
                },
            )
        assert board.revision == 0
        assert int(await session.scalar(select(func.count(CanvasNode.id)).where(
            CanvasNode.board_id == board.id,
        )) or 0) == 0
        await session.rollback()


@pytest.mark.asyncio
async def test_generic_canvas_folder_and_assignment_roll_back_with_later_sibling_failure() -> None:
    async with SessionLocal() as session:
        user, project, board = await seed_context(session)
        user_id, project_id, board_id = user.id, project.id, board.id
        await session.commit()

        await apply_specialist_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation="create_generic_canvas",
            payload={
                "board_id": str(board_id),
                "base_revision": 0,
                "folders": [{"key": "new", "name": "New folder"}],
                "nodes": [{
                    "key": "app",
                    "label": "App",
                    "object_type": "application",
                    "object_name": "App",
                    "folder_key": "new",
                }],
            },
        )
        with pytest.raises(DomainConflictError, match="stale board revision"):
            await apply_specialist_operation(
                session,
                project_id=project_id,
                user_id=user_id,
                operation="create_generic_canvas",
                payload={
                    "board_id": str(board_id),
                    "base_revision": 0,
                    "nodes": [{"key": "stale", "label": "Stale sibling"}],
                },
            )
        await session.rollback()

    async with SessionLocal() as check:
        restored_board = await check.get(Board, board_id)
        assert restored_board is not None and restored_board.revision == 0
        assert int(await check.scalar(select(func.count(ModelObjectFolder.id)).where(
            ModelObjectFolder.project_id == project_id,
        )) or 0) == 0
        assert int(await check.scalar(select(func.count(ModelObject.id)).where(
            ModelObject.project_id == project_id,
        )) or 0) == 0
        assert int(await check.scalar(select(func.count(CanvasNode.id)).where(
            CanvasNode.board_id == board_id,
        )) or 0) == 0
