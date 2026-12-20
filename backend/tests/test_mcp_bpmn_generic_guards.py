from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database import SessionLocal
from app.mcp_content import (
    apply_content_mutation,
    connect_nodes,
    promote_canvas_node_to_model_object,
    update_semantic_object,
)
from app.models import CanvasEdge, CanvasNode, ModelObject, Project


async def _project_board(client: AsyncClient, auth: dict[str, str]) -> tuple[UUID, UUID, UUID]:
    project_response = await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "MCP guard project", "description": ""},
    )
    assert project_response.status_code == 201, project_response.text
    project_id = UUID(project_response.json()["id"])
    board_response = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": str(project_id), "name": "Process board"},
    )
    assert board_response.status_code == 201, board_response.text
    async with SessionLocal() as session:
        owner_id = (await session.get(Project, project_id)).owner_id
    return project_id, UUID(board_response.json()["id"]), owner_id


async def test_generic_mcp_writes_cannot_modify_bpmn_entities(
    client: AsyncClient, auth: dict[str, str],
) -> None:
    project_id, board_id, user_id = await _project_board(client, auth)
    async with SessionLocal() as session:
        process_object = ModelObject(project_id=project_id, object_type="bpmnContainer", name="Process", metadata_values={})
        task_object = ModelObject(project_id=project_id, object_type="bpmnTask", name="Task", metadata_values={})
        session.add_all([process_object, task_object])
        await session.flush()
        process = CanvasNode(board_id=board_id, model_object_id=process_object.id,
                             node_type="bpmnContainer", label={"text": "Process"}, payload={})
        ordinary = CanvasNode(board_id=board_id, node_type="rect", label={"text": "Note"}, payload={})
        session.add_all([process, ordinary])
        await session.flush()
        task = CanvasNode(board_id=board_id, model_object_id=task_object.id,
                          node_type="bpmnTask", parent_node_id=process.id,
                          label={"text": "Task"}, payload={"bpmn_process_container_id": str(process.id)})
        nested_note = CanvasNode(board_id=board_id, node_type="rect",
                                 parent_node_id=process.id, label={"text": "Nested note"}, payload={})
        legacy_bpmn = CanvasNode(board_id=board_id, node_type="bpmnTask",
                                 parent_node_id=process.id, label={"text": "Legacy task"}, payload={})
        session.add_all([task, nested_note, legacy_bpmn])
        await session.commit()
        task_id, ordinary_id, task_object_id, nested_note_id, legacy_bpmn_id = (
            str(task.id), str(ordinary.id), str(task_object.id),
            str(nested_note.id), str(legacy_bpmn.id),
        )

    with pytest.raises(ValueError, match="specialist authoring API"):
        await update_semantic_object(
            project_id, user_id, uuid4(), model_object_id=task_object_id,
            name="Changed outside BPMN", metadata=None, idempotency_key="reject-bpmn-name",
        )
    for source_id in (task_id, nested_note_id):
        with pytest.raises(ValueError, match="BPMN graph API"):
            await connect_nodes(
                project_id, user_id, uuid4(), board_id=str(board_id),
                source_node_id=source_id, target_node_id=ordinary_id,
                label="invalid flow", directed=True, routing="smoothstep", style=None,
                idempotency_key=f"reject-bpmn-edge-{source_id}",
            )
    for node_id in (legacy_bpmn_id, nested_note_id):
        with pytest.raises(ValueError, match="BPMN graph API"):
            await promote_canvas_node_to_model_object(
                project_id, user_id, uuid4(), board_id=str(board_id),
                node_id=node_id, name="Wrong conversion", object_type="item",
                idempotency_key=f"reject-bpmn-promotion-{node_id}",
            )

    for operation, payload, message in (
        ("update_model_object", {"model_object_id": task_object_id, "name": "Changed outside BPMN"}, "specialist authoring API"),
        ("connect_nodes", {"board_id": str(board_id), "source_node_id": task_id,
                           "target_node_id": ordinary_id}, "BPMN graph API"),
        ("connect_model_objects", {"board_id": str(board_id), "source_node_id": task_id,
                                   "target_node_id": ordinary_id}, "BPMN graph API"),
    ):
        async with SessionLocal() as session:
            with pytest.raises(ValueError, match=message):
                await apply_content_mutation(
                    session, project_id=project_id, user_id=user_id,
                    operation=operation, payload=payload,
                )
            await session.rollback()

    async with SessionLocal() as session:
        assert (await session.get(ModelObject, UUID(task_object_id))).name == "Task"
        assert await session.scalar(select(func.count(CanvasEdge.id)).where(CanvasEdge.board_id == board_id)) == 0


async def test_atomic_mcp_mutations_still_support_generic_entities(
    client: AsyncClient, auth: dict[str, str],
) -> None:
    project_id, board_id, user_id = await _project_board(client, auth)
    async with SessionLocal() as session:
        first = ModelObject(project_id=project_id, object_type="system", name="First", metadata_values={})
        second = ModelObject(project_id=project_id, object_type="system", name="Second", metadata_values={})
        session.add_all([first, second])
        await session.flush()
        source = CanvasNode(board_id=board_id, model_object_id=first.id, node_type="icon",
                            label={"text": "First"}, payload={"modelObjectReference": True})
        target = CanvasNode(board_id=board_id, model_object_id=second.id, node_type="icon",
                            label={"text": "Second"}, payload={"modelObjectReference": True})
        session.add_all([source, target])
        await session.commit()
        first_id, source_id, target_id = first.id, source.id, target.id

    with pytest.raises(ValueError, match="BPMN connector fields"):
        await connect_nodes(
            project_id, user_id, uuid4(), board_id=str(board_id),
            source_node_id=str(source_id), target_node_id=str(target_id),
            label="invalid flow", directed=True, routing="smoothstep",
            style={"bpmnFlow": True}, idempotency_key="reject-fake-bpmn-flow",
        )

    for marker in ("bpmnFlow", "orgChartReporting", "hierarchyRelationship", "semanticRelationship"):
        async with SessionLocal() as session:
            with pytest.raises(ValueError):
                await apply_content_mutation(
                    session, project_id=project_id, user_id=user_id,
                    operation="connect_nodes",
                    payload={"board_id": str(board_id), "source_node_id": str(source_id),
                             "target_node_id": str(target_id), "style": {marker: True}},
                )
            await session.rollback()

    async with SessionLocal() as session:
        updated = await apply_content_mutation(
            session, project_id=project_id, user_id=user_id,
            operation="update_model_object",
            payload={"model_object_id": str(first_id), "name": "Renamed system"},
        )
        assert updated["modelObject"]["name"] == "Renamed system"
        connected = await apply_content_mutation(
            session, project_id=project_id, user_id=user_id,
            operation="connect_model_objects",
            payload={"board_id": str(board_id), "source_node_id": str(source_id),
                     "target_node_id": str(target_id)},
        )
        assert connected["edge"]["style"]["semanticRelationship"] is True
        await session.commit()

    async with SessionLocal() as session:
        assert (await session.get(ModelObject, first_id)).name == "Renamed system"
        assert await session.scalar(select(func.count(CanvasEdge.id)).where(CanvasEdge.board_id == board_id)) == 1
