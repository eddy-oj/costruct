"""Native route publication uses the real journal, validator and version chain."""

import asyncio
import hashlib
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from app.database import SessionLocal
from app.mcp_native_bpmn_routes import NativeBpmnRouteEdit, set_native_bpmn_edge_route
from app.mcp_process_sources import read_project_version_bpmn
from app.models import (
    Board,
    BpmnDefinition,
    BpmnDraftBase,
    BpmnDraftEdit,
    IdempotencyRecord,
    ProjectVersion,
    User,
)
from fastapi import HTTPException
from mcp import ClientSession
from pydantic import ValidationError
from sqlalchemy import func, select
from test_bpmn_draft_journal import prepared
from test_mcp_bpmn import create_token, mcp_session
from test_mcp_bpmn import stop_sse_shutdown_watcher as stop_sse_shutdown_watcher


async def fixture(client, auth, *, xml=None, second_editor=False):
    project, board, imported, base_id, actor = await prepared(
        client, auth, xml=xml, second_editor=second_editor)
    async with SessionLocal() as session:
        definition = await session.get(BpmnDefinition, UUID(imported["definition_id"]))
        edit = {
            "board_id": board["id"], "definition_id": imported["definition_id"],
            "expected_board_revision": imported["board_revision"],
            "expected_definition_revision": definition.revision,
            "expected_source_digest": "sha256:" + hashlib.sha256(
                definition.canonical_xml.encode()).hexdigest(),
            "route": {"kind": "set_di_edge_route", "semantic_edge_key": "Flow_1",
                      "source_side": "right", "target_side": "left",
                      "waypoints": [{"x": 170, "y": 138}, {"x": 170, "y": 125},
                                    {"x": 195, "y": 125}, {"x": 195, "y": 138}]},
        }
    return project, board, imported, base_id, actor, edit


async def snapshot(board, definition):
    async with SessionLocal() as session:
        row = await session.get(BpmnDefinition, UUID(definition))
        return {
            "xml": row.canonical_xml, "semantic": deepcopy(row.semantic_document),
            "report": deepcopy(row.validation_report), "definition_revision": row.revision,
            "version": row.validated_version_id,
            "board_revision": (await session.get(Board, UUID(board))).revision,
            "counts": [await session.scalar(select(func.count()).select_from(model))
                       for model in (ProjectVersion, BpmnDraftBase, BpmnDraftEdit, IdempotencyRecord)],
        }


async def call(project, actor, edit, *, key="native-route-1", token_id=None):
    return await set_native_bpmn_edge_route(
        UUID(project["id"]), actor, token_id or UUID(int=999),
        payload=edit, idempotency_key=key,
    )


async def test_route_publishes_a_complete_exact_native_source_and_replays(client, auth):
    project, board, imported, _, actor, edit = await fixture(client, auth)
    before = await snapshot(board["id"], imported["definition_id"])
    result = await call(project, actor, edit)
    assert result["definitionId"] == imported["definition_id"]
    assert result["processId"] == imported["process_id"]
    assert result["source"]["source_revalidated"] is True
    assert result["source"]["source_digest"] != edit["expected_source_digest"]
    source = await read_project_version_bpmn(UUID(project["id"]), actor,
        result["projectVersionId"], board["id"], imported["definition_id"])
    assert source["source_digest"] == result["source"]["source_digest"]
    after = await snapshot(board["id"], imported["definition_id"])
    assert after["definition_revision"] == before["definition_revision"] + 1
    assert after["version"] != before["version"]
    assert after["report"]["di_validation"]["passed"] is True
    assert after["report"]["xsd_validation"]["performed"] is True
    assert await call(project, actor, edit) == result
    assert await snapshot(board["id"], imported["definition_id"]) == after
    # Replay does not bypass current native edit authority.
    async with SessionLocal() as session:
        user = await session.get(User, actor)
        user.is_active = False
        await session.commit()
    with pytest.raises(HTTPException):
        await call(project, actor, edit)


@pytest.mark.parametrize("field,value", [
    ("expected_board_revision", 999), ("expected_definition_revision", 999),
    ("expected_source_digest", "sha256:" + "0" * 64),
    ("board_id", str(UUID(int=9191))),
])
async def test_stale_or_wrong_source_rolls_back_every_record(client, auth, field, value):
    project, board, imported, _, actor, edit = await fixture(client, auth)
    before = await snapshot(board["id"], imported["definition_id"])
    edit[field] = value
    with pytest.raises((ValueError, HTTPException)):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before


async def test_saved_human_drafts_are_neither_consumed_nor_validated(client, auth):
    from app.bpmn.draft_service import save_draft_operations
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    from app.bpmn.schemas import BpmnDomainError
    project, board, imported, base_id, actor, edit = await fixture(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        await save_draft_operations(session, base=base, user_id=actor,
            client_request_id="unrelated-human-draft",
            expected_board_revision=edit["expected_board_revision"],
            operations=[BpmnPublicEditElementV1(kind="edit_element",
                semantic_node_key="Activity", node_type="bpmnTask", name="Human draft", subtype="task")])
        await session.commit()
    before = await snapshot(board["id"], imported["definition_id"])
    with pytest.raises(BpmnDomainError, match="awaiting validation"):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before
    async with SessionLocal() as session:
        assert (await session.scalar(select(BpmnDraftEdit))).pending is True


async def test_strict_source_rejection_rolls_back_journal_version_and_receipt(client, auth, monkeypatch):
    import app.mcp_native_bpmn_routes as routes
    project, board, imported, _, actor, edit = await fixture(client, auth)
    before = await snapshot(board["id"], imported["definition_id"])
    def reject(*args):
        raise ValueError("The native source has no complete saved validation evidence.")
    monkeypatch.setattr(routes, "version_process_source", reject)
    with pytest.raises(ValueError, match="no complete saved validation"):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before


@pytest.mark.parametrize("resource", ["board", "model_object"])
async def test_replay_rechecks_current_content_permission(client, auth, resource):
    project, board, imported, _, actor, edit = await fixture(client, auth, second_editor=True)
    result = await call(project, actor, edit)
    resource_id = board["id"] if resource == "board" else result["source"]["process_model_object_id"]
    if resource == "model_object":
        folder = await client.post(f"/api/v1/projects/{project['id']}/model-object-folders",
                                   headers=auth, json={"name": "Restricted native process"})
        assert folder.status_code == 201, folder.text
        filed = await client.patch(
            f"/api/v1/projects/{project['id']}/model-objects/{resource_id}",
            headers=auth, json={"folder_id": folder.json()["id"]},
        )
        assert filed.status_code == 200, filed.text
        resource, resource_id = "model_object_folder", folder.json()["id"]
    changed = await client.put(
        f"/api/v1/projects/{project['id']}/content-access/{resource}/{resource_id}",
        headers=auth, json={"mode": "restricted",
                            "grants": [{"user_id": str(actor), "permission": "view"}]},
    )
    assert changed.status_code == 200, changed.text
    before = await snapshot(board["id"], imported["definition_id"])
    with pytest.raises(HTTPException):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before


async def test_native_writer_and_mcp_serialize_without_consuming_each_others_work(client, auth):
    from app.bpmn.draft_service import save_draft_operations
    from app.bpmn.draft_write_retry import _begin_sqlite_write, draft_writer_queue
    from app.bpmn.normative_authoring_contract import BpmnPublicEditElementV1
    from app.bpmn.schemas import BpmnDomainError
    project, _board, imported, base_id, actor, edit = await fixture(client, auth)

    async def human_save():
        async with SessionLocal() as session, draft_writer_queue(session):
            await _begin_sqlite_write(session)
            base = await session.get(BpmnDraftBase, base_id)
            result = await save_draft_operations(session, base=base, user_id=actor,
                client_request_id="concurrent-human",
                expected_board_revision=edit["expected_board_revision"],
                operations=[BpmnPublicEditElementV1(semantic_node_key="Activity",
                    node_type="bpmnTask", name="Concurrent human draft", subtype="task")])
            await session.commit()
            return result

    results = await asyncio.gather(call(project, actor, edit), human_save(), return_exceptions=True)
    assert sum(isinstance(result, dict) for result in results) == 1
    failures = [result for result in results if isinstance(result, BaseException)]
    assert len(failures) == 1 and isinstance(failures[0], (ValueError, BpmnDomainError))
    async with SessionLocal() as session:
        pending = list(await session.scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.pending.is_(True))))
        if isinstance(results[1], dict):
            assert len(pending) == 1 and pending[0].client_request_id == "concurrent-human"
            assert (await session.get(BpmnDefinition, UUID(imported["definition_id"]))).revision == edit[
                "expected_definition_revision"]
        else:
            assert not pending


@pytest.mark.parametrize("extra", [{"process_id": str(uuid4())}, {"sql": "UPDATE"}])
async def test_route_edit_has_a_closed_input_contract(client, auth, extra):
    *_, edit = await fixture(client, auth)
    with pytest.raises(ValidationError):
        NativeBpmnRouteEdit.model_validate({**edit, **extra})


async def test_unknown_connector_cannot_publish_a_source(client, auth):
    from app.bpmn.schemas import BpmnDomainError
    project, board, imported, _, actor, edit = await fixture(client, auth)
    before = await snapshot(board["id"], imported["definition_id"])
    edit["route"]["semantic_edge_key"] = "AbsentFlow"
    with pytest.raises((ValueError, BpmnDomainError)):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before


async def test_crossing_warning_rolls_back_even_when_native_di_flag_passes(client, auth):
    from test_bpmn_normative_authoring_api import BASE_XML
    xml = BASE_XML.replace("</bpmn:process>", '''
      <bpmn:startEvent id="OtherStart" name="Other start"/>
      <bpmn:endEvent id="OtherEnd" name="Other end"/>
      <bpmn:sequenceFlow id="OtherFlow" sourceRef="OtherStart" targetRef="OtherEnd"/>
    </bpmn:process>''').replace("</bpmndi:BPMNPlane>", '''
      <bpmndi:BPMNShape id="OtherStartShape" bpmnElement="OtherStart">
        <dc:Bounds x="100" y="300" width="36" height="36"/></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="OtherEndShape" bpmnElement="OtherEnd">
        <dc:Bounds x="420" y="300" width="36" height="36"/></bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="OtherEdge" bpmnElement="OtherFlow">
        <di:waypoint x="136" y="318"/><di:waypoint x="420" y="318"/></bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>''')
    project, board, imported, _, actor, edit = await fixture(client, auth, xml=xml)
    before = await snapshot(board["id"], imported["definition_id"])
    edit["route"]["waypoints"] = [
        {"x": 170, "y": 138}, {"x": 170, "y": 350},
        {"x": 195, "y": 350}, {"x": 195, "y": 138},
    ]
    with pytest.raises(ValueError, match="di_edge_route_crossing"):
        await call(project, actor, edit)
    assert await snapshot(board["id"], imported["definition_id"]) == before


async def test_mcp_exposes_route_write_only_and_executes_real_native_publication(client, auth):
    project, _, _, _, _, edit = await fixture(client, auth)
    for access, capabilities in [("propose", ["bpmn.propose"]), ("write", ["bpmn.write"])]:
        token = await create_token(client, auth, project["id"],
                                   access_level=access, capabilities=capabilities)
        http_client, transport = await mcp_session(project["id"], token["raw_token"])
        async with http_client, transport as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert ("set_native_bpmn_edge_route" in names) == (access == "write")
                if access == "write":
                    result = await session.call_tool("set_native_bpmn_edge_route",
                        {"edit": edit, "idempotency_key": "mcp-route-http"})
                    assert not result.isError, result.content
                    assert result.structuredContent["source"]["source_revalidated"] is True
