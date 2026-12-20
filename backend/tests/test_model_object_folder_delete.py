from __future__ import annotations

from uuid import UUID, uuid4

from app.database import SessionLocal
from app.models import Board, BpmnDefinition, CanvasEdge, CanvasNode, ModelObject, ModelObjectFolder
from sqlalchemy import select
from test_api import create_project_board


async def _folder(client, auth, project_id, name, parent_id=None) -> UUID:
    response = await client.post(
        f"/api/v1/projects/{project_id}/model-object-folders",
        headers=auth,
        json={"name": name, **({"parent_folder_id": str(parent_id)} if parent_id else {})},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def _governed_process(session, *, project_id, board_id, folder_id, name="Develop a module"):
    """A governed BPMN process on a board: frame, one task and one flow."""
    process_id, task_id, flow_id = uuid4(), uuid4(), uuid4()
    root_node_id, task_node_id = uuid4(), uuid4()
    session.add_all([
        ModelObject(id=process_id, project_id=project_id, object_type="bpmnContainer", name=name, folder_id=folder_id),
        ModelObject(id=task_id, project_id=project_id, object_type="bpmnTask", name=f"{name} task", folder_id=folder_id),
        ModelObject(id=flow_id, project_id=project_id, object_type="arrow", name=f"{name} flow", folder_id=folder_id),
    ])
    await session.flush()
    session.add(BpmnDefinition(
        project_id=project_id, process_model_object_id=process_id,
        semantic_document={"normative_document": {}}, canonical_xml="",
    ))
    session.add(CanvasNode(id=root_node_id, board_id=board_id, model_object_id=process_id, node_type="bpmnContainer"))
    await session.flush()
    session.add(CanvasNode(
        id=task_node_id, board_id=board_id, model_object_id=task_id,
        node_type="bpmnTask", parent_node_id=root_node_id,
    ))
    await session.flush()
    session.add(CanvasEdge(
        board_id=board_id, model_object_id=flow_id, source_node_id=root_node_id,
        target_node_id=task_node_id, style={"bpmnFlow": True},
    ))
    return process_id, task_id, flow_id


async def _unfiled_stage_box(session, *, project_id, board_id, process_id) -> UUID:
    """A process part that is not filed in any folder."""
    group_id = uuid4()
    session.add(ModelObject(id=group_id, project_id=project_id, object_type="bpmnGroup", name="Step 1"))
    await session.flush()
    root = await session.scalar(select(CanvasNode).where(
        CanvasNode.board_id == board_id, CanvasNode.model_object_id == process_id,
    ))
    session.add(CanvasNode(board_id=board_id, model_object_id=group_id, node_type="bpmnGroup", parent_node_id=root.id))
    return group_id


async def test_deleting_a_folder_shows_and_removes_its_bpmn_processes(client, auth):
    project, board = await create_project_board(client, auth)
    project_id, board_id = UUID(project["id"]), UUID(board["id"])
    development = await _folder(client, auth, project_id, "Development")
    components = await _folder(client, auth, project_id, "Process definitions", development)
    plain_id, linked_node_id = uuid4(), uuid4()
    async with SessionLocal() as session:
        process_id, task_id, flow_id = await _governed_process(
            session, project_id=project_id, board_id=board_id, folder_id=components,
        )
        stage_box_id = await _unfiled_stage_box(session, project_id=project_id, board_id=board_id, process_id=process_id)
        session.add(ModelObject(id=plain_id, project_id=project_id, object_type="item", name="Notes", folder_id=development))
        other_board = Board(project_id=project_id, name="Overview")
        session.add(other_board)
        await session.flush()
        session.add(CanvasNode(
            id=linked_node_id, board_id=other_board.id, source_model_object_id=task_id, node_type="rect",
        ))
        revision_before = (await session.get(Board, board_id)).revision
        await session.commit()

    folders = await client.get(f"/api/v1/projects/{project_id}/model-object-folders", headers=auth)
    counts = {item["name"]: item["item_count"] for item in folders.json()}
    # Counts match what Explorer lists; connector items are not listed there.
    assert counts == {"Development": 1, "Process definitions": 2}
    contents = await client.get(
        f"/api/v1/projects/{project_id}/model-objects", headers=auth, params={"folder_id": str(components)},
    )
    assert sorted(item["object_type"] for item in contents.json()) == ["bpmnContainer", "bpmnTask"]

    preview = await client.get(
        f"/api/v1/projects/{project_id}/model-object-folders/{development}/delete-preview", headers=auth,
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["item_count"] == 4
    assert body["nested_folder_count"] == 1
    assert {entry["object_type"]: entry["count"] for entry in body["items_by_type"]} == {
        "arrow": 1, "bpmnContainer": 1, "bpmnTask": 1, "item": 1,
    }
    assert body["bpmn_processes"] == [{
        "id": str(process_id), "name": "Develop a module", "boards": ["Plan"], "board_ids": [str(board_id)],
    }]
    assert body["boards_affected"] == ["Plan"]
    # Parts of the process filed elsewhere are listed because they go too.
    assert body["outside_item_count"] == 1
    assert body["outside_items_by_type"] == [{"object_type": "bpmnGroup", "count": 1}]
    assert body["blocked"] == []

    deleted = await client.delete(
        f"/api/v1/projects/{project_id}/model-object-folders/{development}",
        headers=auth, params={"recursive": "true"},
    )
    assert deleted.status_code == 204, deleted.text

    async with SessionLocal() as session:
        assert list(await session.scalars(select(ModelObjectFolder).where(ModelObjectFolder.project_id == project_id))) == []
        for item_id in (process_id, task_id, flow_id, plain_id, stage_box_id):
            assert (await session.get(ModelObject, item_id)).deleted_at is not None
        assert await session.scalar(select(BpmnDefinition).where(BpmnDefinition.process_model_object_id == process_id)) is None
        assert all(node.deleted_at is not None for node in await session.scalars(select(CanvasNode).where(CanvasNode.board_id == board_id)))
        assert all(edge.deleted_at is not None for edge in await session.scalars(select(CanvasEdge).where(CanvasEdge.board_id == board_id)))
        assert (await session.get(Board, board_id)).revision > revision_before
        linked = await session.get(CanvasNode, linked_node_id)
        assert linked.deleted_at is None and linked.source_model_object_id is None


async def test_folder_delete_refuses_parts_of_a_process_filed_elsewhere(client, auth):
    project, board = await create_project_board(client, auth)
    project_id, board_id = UUID(project["id"]), UUID(board["id"])
    kept = await _folder(client, auth, project_id, "Processes")
    loose = await _folder(client, auth, project_id, "Loose parts")
    async with SessionLocal() as session:
        process_id, task_id, _flow_id = await _governed_process(
            session, project_id=project_id, board_id=board_id, folder_id=kept,
        )
        (await session.get(ModelObject, task_id)).folder_id = loose
        await session.commit()

    preview = await client.get(
        f"/api/v1/projects/{project_id}/model-object-folders/{loose}/delete-preview", headers=auth,
    )
    assert preview.json()["blocked"] == [{
        "id": str(task_id), "name": "Develop a module task", "object_type": "bpmnTask", "process_name": "Develop a module",
    }]
    deleted = await client.delete(
        f"/api/v1/projects/{project_id}/model-object-folders/{loose}",
        headers=auth, params={"recursive": "true"},
    )
    assert deleted.status_code == 409, deleted.text
    assert deleted.json()["detail"]["code"] == "folder_contains_bpmn_elements_of_other_processes"
    async with SessionLocal() as session:
        assert (await session.get(ModelObject, task_id)).deleted_at is None
        assert (await session.get(ModelObject, process_id)).deleted_at is None
        assert await session.get(ModelObjectFolder, loose) is not None
