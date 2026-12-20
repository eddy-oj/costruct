from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from app.database import SessionLocal, engine
from app.models import Board, BpmnDefinition, CanvasEdge, CanvasNode, ModelObject
from app.routers.projects import normative_owned_model_object
from sqlalchemy import event
from test_api import create_project_board


@pytest.mark.parametrize("placement", ["unplaced", "deleted_board", "source_only"])
async def test_orphan_ownership_uses_bounded_queries(client, auth, placement):
    project, board = await create_project_board(client, auth)
    project_id = UUID(project["id"])
    board_id = UUID(board["id"])
    target_id, root_id, root_node_id = uuid4(), uuid4(), uuid4()
    async with SessionLocal() as session:
        session.add_all([
            ModelObject(id=target_id, project_id=project_id, object_type="bpmnTask", name="Disposable task"),
            ModelObject(id=root_id, project_id=project_id,
                        object_type="bpmnContainer", name="Protected process"),
        ])
        await session.flush()
        session.add(BpmnDefinition(
            project_id=project_id, process_model_object_id=root_id,
            semantic_document={"normative_document": {}}, canonical_xml="",
        ))
        session.add(CanvasNode(
            id=root_node_id, board_id=board_id, model_object_id=root_id, node_type="bpmnContainer",
        ))
        if placement == "source_only":
            session.add(CanvasNode(
                board_id=board_id, model_object_id=None, source_model_object_id=target_id,
                node_type="bpmnTask", parent_node_id=root_node_id,
            ))
        elif placement == "deleted_board":
            deleted_board = Board(
                project_id=project_id, name="Deleted fixture", deleted_at=datetime.now(UTC),
            )
            session.add(deleted_board)
            await session.flush()
            session.add(CanvasNode(
                board_id=deleted_board.id, model_object_id=target_id, node_type="bpmnTask",
            ))
        await session.commit()

    statements = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        async with SessionLocal() as session:
            assert await normative_owned_model_object(
                session, project_id=project_id, model_object_id=target_id,
            ) is False
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    # Unplaced identities do not scan all roots or load complete canvas graphs.
    assert len(statements) <= 3
    assert all("semantic_document" not in statement or "process_model_object_id =" in statement
               for statement in statements)


@pytest.mark.parametrize("kind", ["direct_deleted_root", "owned_child", "owned_edge"])
async def test_normative_owned_identity_still_rejects_generic_deletion(client, auth, kind):
    project, board = await create_project_board(client, auth)
    project_id, board_id = UUID(project["id"]), UUID(board["id"])
    root_id, root_node_id, child_id, child_node_id, edge_id = [uuid4() for _ in range(5)]
    async with SessionLocal() as session:
        session.add_all([
            ModelObject(id=root_id, project_id=project_id,
                        object_type="bpmnContainer", name="Protected process"),
            ModelObject(id=child_id, project_id=project_id, object_type="bpmnTask", name="Protected task"),
            ModelObject(id=edge_id, project_id=project_id, object_type="arrow", name="Protected flow"),
        ])
        await session.flush()
        session.add(BpmnDefinition(
            project_id=project_id, process_model_object_id=root_id,
            semantic_document={"normative_document": {}}, canonical_xml="",
        ))
        session.add(CanvasNode(
            id=root_node_id, board_id=board_id, model_object_id=root_id, node_type="bpmnContainer",
        ))
        await session.flush()
        session.add(CanvasNode(
            id=child_node_id, board_id=board_id, model_object_id=child_id,
            node_type="bpmnTask", parent_node_id=root_node_id,
        ))
        if kind == "owned_edge":
            await session.flush()
            session.add(CanvasEdge(
                board_id=board_id, model_object_id=edge_id, source_node_id=root_node_id,
                target_node_id=child_node_id,
            ))
        if kind == "direct_deleted_root":
            stored_board = await session.get(Board, board_id)
            stored_board.deleted_at = datetime.now(UTC)
        await session.commit()
    target = root_id if kind == "direct_deleted_root" else child_id if kind == "owned_child" else edge_id
    response = await client.delete(
        f"/api/v1/projects/{project_id}/model-objects/{target}", headers=auth,
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "normative_graph_patch_required"
    async with SessionLocal() as session:
        retained = await session.get(ModelObject, target)
        assert retained is not None and retained.deleted_at is None


async def test_item_folder_readback_matches_inherited_and_direct_permissions(client, auth):
    from app.content_access import effective_permission
    from app.mcp_folders import read_project_folders
    from app.models import ContentAccessGrant, ContentAccessPolicy, ModelObjectFolder, Project
    from test_api import enable_team_collaboration
    from test_content_access import register_member

    project, _board = await create_project_board(client, auth)
    await enable_team_collaboration(project)
    member, _member_auth = await register_member(
        client, auth, project["id"], email="folder-reader@example.com", role="editor",
    )
    project_id, member_id = UUID(project["id"]), UUID(member["id"])
    async with SessionLocal() as session:
        stored_project = await session.get(Project, project_id)
        folder = ModelObjectFolder(project_id=project_id, name="Restricted folder")
        session.add(folder)
        await session.flush()
        policy = ContentAccessPolicy(
            project_id=project_id, resource_type="model_object_folder", resource_id=folder.id,
            created_by_id=stored_project.owner_id, updated_by_id=stored_project.owner_id,
        )
        session.add(policy)
        await session.flush()
        session.add(ContentAccessGrant(policy_id=policy.id, user_id=member_id, permission="view"))
        items = [ModelObject(project_id=project_id, object_type="item",
                             name=f"Record {i}", folder_id=folder.id)
                 for i in range(150)]
        session.add_all(items)
        await session.flush()
        denied = ContentAccessPolicy(
            project_id=project_id, resource_type="model_object", resource_id=items[0].id,
            created_by_id=stored_project.owner_id, updated_by_id=stored_project.owner_id,
        )
        session.add(denied)
        await session.commit()
        expected = {str(item.id) for item in items if await effective_permission(
            session, project_id, member_id, "model_object", item.id,
        ) != "none"}
    statements = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        result = await read_project_folders(project_id, member_id, surface="items", limit=200)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert {row["id"] for row in result["assignments"]} == expected
    assert len(expected) == 149
    assert len(statements) < 30
