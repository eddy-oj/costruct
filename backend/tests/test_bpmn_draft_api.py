"""Real HTTP draft editing keeps invalid intermediate modelling recoverable."""
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Board, BpmnDefinition, BpmnDraftEdit, CanvasNode, ProjectMembership
from app.security import create_access_token
from test_bpmn_draft_journal import prepared


def prefix(project, imported):
    return f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/drafts"


def title_request(status, *, name="Human title", request_id="human-http-title"):
    return {"base_id": status["base_id"], "board_id": status["board_id"], "process_id": status["process_id"],
        "client_request_id": request_id, "expected_board_revision": status["board_revision"],
        "operations": [{"kind": "edit_element", "semantic_node_key": "Activity", "node_type": "bpmnTask", "name": name, "subtype": "task"}]}


async def ready(client, auth, *, second_editor=False):
    project, board, imported, _base_id, actor = await prepared(client, auth, second_editor=second_editor)
    headers = {"Authorization": "Bearer "+create_access_token(actor)}
    url = prefix(project, imported)
    response = await client.post(url+"/prepare", headers=headers, json={"board_id": board["id"], "process_id": imported["process_id"]})
    assert response.status_code == 200, response.text
    return project, board, imported, actor, headers, url, response.json()


async def test_separate_editor_saves_reads_replays_and_validates_through_http(client, auth):
    project, board, imported, actor, headers, url, status = await ready(client, auth, second_editor=True)
    request = title_request(status)
    saved = await client.post(url+"/operations", headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assert receipt["requires_validation"] and receipt["pending_edit_count"] == 1
    assert receipt["operation"] == "draft_canvas_patch"
    assert receipt["changed_nodes"][0]["label"]["text"] == "Human title"
    replay = await client.post(url+"/operations", headers=headers, json=request)
    assert replay.status_code == 200 and replay.json() == receipt
    async with SessionLocal() as session:
        from app.models import ProjectAuditEvent
        assert await session.scalar(select(func.count()).select_from(ProjectAuditEvent).where(
            ProjectAuditEvent.project_id == UUID(project["id"]), ProjectAuditEvent.event_type == "bpmn.draft.saved")) == 1
    read = await client.get(url, headers=headers, params={"board_id": board["id"], "process_id": imported["process_id"]})
    assert read.status_code == 200 and read.json()["pending_edit_count"] == 1
    assert read.json()["pending_node_ids"] == receipt["changed_node_ids"]
    result = await client.post(url+"/validate", headers=headers, json={"base_id": status["base_id"], "board_id": board["id"],
        "process_id": imported["process_id"], "expected_board_revision": receipt["board_revision"]})
    assert result.status_code == 200, result.text
    assert result.json()["validated"] and not result.json()["requires_validation"]
    async with SessionLocal() as session:
        assert "Human title" in (await session.get(BpmnDefinition, UUID(imported["definition_id"]))).canonical_xml
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit).where(BpmnDraftEdit.pending.is_(True))) == 0


async def test_invalid_modelling_returns_an_assessment_and_keeps_the_saved_title(client, auth):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    saved = await client.post(url+"/operations", headers=headers, json=title_request(status, name=""))
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    validation = await client.post(url+"/validate", headers=headers, json={"base_id": status["base_id"], "board_id": board["id"],
        "process_id": imported["process_id"], "expected_board_revision": receipt["board_revision"]})
    assert validation.status_code == 200, validation.text
    assessment = validation.json()
    assert not assessment["validated"] and assessment["requires_validation"]
    assert assessment["validation"]["findings"][0]["code"] == "bpmn_element_name_required"
    assert assessment["validation"]["findings"][0]["data"]["node_ids"] == receipt["changed_node_ids"]
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, UUID(receipt["changed_node_ids"][0]))
        assert node.label["text"] == ""
        assert (await session.get(Board, UUID(board["id"]))).revision == receipt["board_revision"]
    retry = await client.post(url+"/operations", headers=headers, json=title_request(assessment, name="Fixed freely", request_id="fix-empty"))
    assert retry.status_code == 200, retry.text


async def test_stale_save_returns_a_conflict_without_reverting_the_first_edit(client, auth):
    _project, _board, _imported, _actor, headers, url, status = await ready(client, auth)
    first = await client.post(url+"/operations", headers=headers, json=title_request(status, name="First edit"))
    assert first.status_code == 200, first.text
    stale = await client.post(url+"/operations", headers=headers, json=title_request(status, name="Second edit", request_id="stale-second"))
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "stale_board_revision"
    async with SessionLocal() as session:
        assert (await session.get(CanvasNode, UUID(first.json()["changed_node_ids"][0]))).label["text"] == "First edit"


async def test_viewer_can_read_draft_status_but_cannot_change_it(client, auth):
    project, board, imported, actor, headers, url, status = await ready(client, auth, second_editor=True)
    saved = await client.post(url+"/operations", headers=headers, json=title_request(status))
    assert saved.status_code == 200, saved.text
    async with SessionLocal() as session:
        membership = await session.scalar(select(ProjectMembership).where(ProjectMembership.project_id == UUID(project["id"]), ProjectMembership.user_id == actor))
        membership.role = "viewer"
        await session.commit()
    read = await client.get(url, headers=headers, params={"board_id": board["id"], "process_id": imported["process_id"]})
    assert read.status_code == 200 and read.json()["requires_validation"]
    edit = await client.post(url+"/operations", headers=headers, json=title_request(read.json(), request_id="viewer-edit"))
    assert edit.status_code == 403, edit.text


async def test_a_baseline_cannot_be_used_on_another_board(client, auth):
    _project, _board, _imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status)
    request["board_id"] = str(uuid4())
    response = await client.post(url+"/operations", headers=headers, json=request)
    assert response.status_code == 404, response.text


async def test_client_cannot_submit_raw_recovery_rows(client, auth):
    _project, _board, _imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status)
    request["after_rows"] = {"nodes": {"some-other-node": {"label": {"text": "Injected"}}}}
    response = await client.post(url+"/operations", headers=headers, json=request)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "bpmn_draft_request_invalid"


async def test_status_keeps_context_markers_for_more_than_the_last_edited_node(client, auth):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    first = await client.post(url+"/operations", headers=headers, json=title_request(status, name="First node"))
    assert first.status_code == 200, first.text
    second_request = title_request({**status, "board_revision": first.json()["board_revision"]}, request_id="other-node")
    second_request["operations"] = [{"kind": "edit_element", "semantic_node_key": "Start", "node_type": "bpmnStartEvent", "name": "Second node"}]
    second = await client.post(url+"/operations", headers=headers, json=second_request)
    assert second.status_code == 200, second.text
    read = await client.get(url, headers=headers, params={"board_id": board["id"], "process_id": imported["process_id"]})
    assert read.status_code == 200, read.text
    assert read.json()["pending_edit_count"] == 2
    assert set(read.json()["pending_node_ids"]) == set(first.json()["changed_node_ids"]+second.json()["changed_node_ids"])


async def test_a_plain_events_legacy_none_subtype_can_be_renamed_and_validated(client, auth):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status)
    request["operations"] = [{"kind": "edit_element", "semantic_node_key": "Start", "node_type": "bpmnStartEvent", "name": "A renamed start", "subtype": "none"}]
    saved = await client.post(url+"/operations", headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    validated = await client.post(url+"/validate", headers=headers, json={"base_id": status["base_id"], "board_id": board["id"],
        "process_id": imported["process_id"], "expected_board_revision": saved.json()["board_revision"]})
    assert validated.status_code == 200, validated.text
    assert validated.json()["validated"]


async def test_type_and_subtype_changes_save_through_http_after_an_existing_draft(client, auth):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth, second_editor=True)
    first = await client.post(url+'/operations', headers=headers, json=title_request(status, name=''))
    assert first.status_code == 200, first.text
    request = title_request({**status, 'board_revision': first.json()['board_revision']}, name='Decision', request_id='http-conversion')
    request['operations'][0].update(node_type='bpmnGateway', subtype='event_based')
    saved = await client.post(url+'/operations', headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assert receipt['changed_nodes'][0]['node_type'] == 'bpmnGateway'
    assert receipt['requires_validation'] and receipt['pending_edit_count'] == 2
    validation = await client.post(url+'/validate', headers=headers, json={'base_id': status['base_id'], 'board_id': board['id'],
        'process_id': imported['process_id'], 'expected_board_revision': receipt['board_revision']})
    assert validation.status_code == 200, validation.text
    assert validation.json()['validated']


async def test_invalid_type_configuration_returns_a_targeted_assessment_without_reverting(client, auth):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status, name='Unfinished gateway')
    request['operations'][0].update(node_type='bpmnGateway', subtype='not-configured-yet')
    saved = await client.post(url+'/operations', headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assessment = await client.post(url+'/validate', headers=headers, json={'base_id': status['base_id'], 'board_id': board['id'],
        'process_id': imported['process_id'], 'expected_board_revision': receipt['board_revision']})
    assert assessment.status_code == 200, assessment.text
    assert not assessment.json()['validated'] and assessment.json()['requires_validation']
    finding = assessment.json()['validation']['findings'][0]
    assert finding['code'] == 'bpmn_gateway_type_invalid' and finding['element_refs'] == ['Activity']
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, UUID(receipt['changed_node_ids'][0]))
        assert node.node_type == 'bpmnGateway' and node.payload['bpmn_gateway_type'] == 'not-configured-yet'
    fixed = title_request(assessment.json(), name='Configured gateway', request_id='fix-gateway-kind')
    fixed['operations'][0].update(node_type='bpmnGateway', subtype='exclusive')
    response = await client.post(url+'/operations', headers=headers, json=fixed)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize('node_type', ['bpmnDataObject', 'bpmnAnnotation'])
async def test_nonflow_conversion_keeps_connectors_and_becomes_an_optional_validation_warning(client, auth, node_type):
    _project, board, imported, _actor, headers, url, status = await ready(client, auth)
    request = title_request(status, name='Draft type change')
    request['operations'][0].update(node_type=node_type, subtype='')
    saved = await client.post(url+'/operations', headers=headers, json=request)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assert receipt['requires_validation'] and receipt['changed_nodes'][0]['node_type'] == node_type
    assert len(receipt['changed_edges']) == 2
    assessment = await client.post(url+'/validate', headers=headers, json={'base_id': status['base_id'], 'board_id': board['id'],
        'process_id': imported['process_id'], 'expected_board_revision': receipt['board_revision']})
    assert assessment.status_code == 200, assessment.text
    assert not assessment.json()['validated'] and assessment.json()['requires_validation']
    async with SessionLocal() as session:
        node = await session.get(CanvasNode, UUID(receipt['changed_node_ids'][0]))
        assert node.node_type == node_type
    fixed = title_request(assessment.json(), name='Work restored', request_id='restore-flow-type')
    repaired = await client.post(url+'/operations', headers=headers, json=fixed)
    assert repaired.status_code == 200, repaired.text
