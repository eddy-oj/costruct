from __future__ import annotations

from uuid import UUID
from xml.etree import ElementTree

from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.models import BpmnDefinition, Board


def _bpmn_xml() -> str:
    return '''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI" targetNamespace="urn:api-import">
 <bpmn:process id="P" name="API imported process" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/><bpmn:task id="Task" name="Do work" completionQuantity="2"/><bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>
 </bpmn:process>
 <bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="P">
  <bpmndi:BPMNShape id="S1" bpmnElement="Start"><dc:Bounds x="100" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="S2" bpmnElement="Task"><dc:Bounds x="220" y="98" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="S3" bpmnElement="End"><dc:Bounds x="400" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="E1" bpmnElement="F1"><di:waypoint x="136" y="138"/><di:waypoint x="220" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="E2" bpmnElement="F2"><di:waypoint x="320" y="138"/><di:waypoint x="400" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>'''


def _anonymous_two_view_bpmn_xml() -> str:
    def diagram(offset: int) -> str:
        return f'''<bpmndi:BPMNDiagram><bpmndi:BPMNPlane bpmnElement="P">
  <bpmndi:BPMNShape bpmnElement="Start"><dc:Bounds x="{100 + offset}" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape bpmnElement="Task"><dc:Bounds x="{220 + offset}" y="98" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape bpmnElement="End"><dc:Bounds x="{400 + offset}" y="120" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge bpmnElement="F1"><di:waypoint x="{136 + offset}" y="138"/><di:waypoint x="{220 + offset}" y="138"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge bpmnElement="F2"><di:waypoint x="{320 + offset}" y="138"/><di:waypoint x="{400 + offset}" y="138"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>'''

    return f'''<?xml version="1.0"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
 xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI" targetNamespace="urn:anonymous-views">
 <bpmn:process id="P" name="Anonymous views" isExecutable="false">
  <bpmn:startEvent id="Start" name="Start"/><bpmn:task id="Task" name="Do work"/><bpmn:endEvent id="End" name="End"/>
  <bpmn:sequenceFlow id="F1" sourceRef="Start" targetRef="Task"/>
  <bpmn:sequenceFlow id="F2" sourceRef="Task" targetRef="End"/>
 </bpmn:process>
 {diagram(0)}
 {diagram(900)}
</bpmn:definitions>'''


async def _project_board(client, auth):
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Canonical BPMN API", "description": ""},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Import target"},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


async def test_canonical_bpmn_http_preview_commit_snapshot_and_versioned_export(client, auth):
    project, board = await _project_board(client, auth)
    preview = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/preview",
        headers=auth,
        json={"xml": _bpmn_xml()},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["supported_for_commit"] is True
    assert preview.json()["error_policy"] == "allow_errors"
    assert preview.json()["validation_report"]["xsd_validation"]["performed"] is True

    commit = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/commit",
        headers=auth,
        json={
            "xml": _bpmn_xml(),
            "destination": {
                "kind": "current_board",
                "board_id": board["id"],
                "expected_board_revision": 0,
                "anchor": {"x": 720, "y": 480, "layer_index": 3},
            },
            "target": {"kind": "new_process"},
        },
    )
    assert commit.status_code == 201, commit.text
    imported = commit.json()
    assert imported["board_id"] == board["id"]
    assert imported["error_policy"] == "allow_errors"
    assert imported["current_version_id"]
    assert imported["click_target"]["x"] == 720
    assert imported["click_target"]["y"] == 480

    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200, snapshot.text
    process_node = next(node for node in snapshot.json()["nodes"] if node["node_type"] == "bpmnContainer")
    assert process_node["payload"]["bpmn_participant_name"] is None
    assert process_node["label"]["fontSize"] == 50
    definition = next(
        item for item in snapshot.json()["bpmnDefinitions"]
        if item["id"] == imported["definition_id"]
    )
    assert definition["validatedVersionId"] == imported["current_version_id"]

    definitions = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions",
        headers=auth,
    )
    assert definitions.status_code == 200, definitions.text
    listed_definition = definitions.json()[0]
    assert listed_definition == {
        "id": imported["definition_id"],
        "project_id": project["id"],
        "process_model_object_id": definition["processModelObjectId"],
        "name": "API imported process",
        "standard_version": "2.0.2",
        "revision": definition["revision"],
        "validated_version_id": imported["current_version_id"],
        "updated_at": listed_definition["updated_at"],
    }
    assert "canonical_xml" not in listed_definition
    assert "semantic_document" not in listed_definition

    current = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/export",
        headers=auth,
    )
    assert current.status_code == 200, current.text
    assert current.headers["content-type"] == "application/xml; charset=utf-8"
    assert "attachment; filename=" in current.headers["content-disposition"]
    assert current.headers["etag"]
    assert 'completionQuantity="2"' in current.text

    historical = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/export",
        params={"version_id": imported["current_version_id"]},
        headers=auth,
    )
    assert historical.status_code == 200, historical.text
    assert historical.content == current.content


async def test_canonical_bpmn_http_selects_anonymous_view_by_graph_bound_token(client, auth):
    project, board = await _project_board(client, auth)
    xml = _anonymous_two_view_bpmn_xml()
    preview = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/preview",
        headers=auth,
        json={"xml": xml},
    )
    assert preview.status_code == 200, preview.text
    payload = preview.json()
    assert payload["supported_for_commit"] is True, payload["validation_report"]
    assert len(payload["available_views"]) == 2
    assert all(item["diagram_xml_id"] is None for item in payload["available_views"])
    assert all(item["diagram_name"] is None for item in payload["available_views"])
    assert all(item["process_name"] == "Anonymous views" for item in payload["available_views"])
    first_token, second_token = [
        item["view_token"] for item in payload["available_views"]
    ]
    assert first_token != second_token
    assert payload["selected_view"]["view_token"] == first_token

    stale = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/preview",
        headers=auth,
        json={"xml": xml, "selection": {"view_token": "bpmn-view-v1:" + "0" * 64}},
    )
    assert stale.status_code == 200, stale.text
    assert stale.json()["supported_for_commit"] is False
    assert "bpmn_import_not_lossless" in stale.json()["blocker_codes"]

    commit = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/commit",
        headers=auth,
        json={
            "xml": xml,
            "selection": {"view_token": second_token},
            "destination": {
                "kind": "current_board",
                "board_id": board["id"],
                "expected_board_revision": 0,
                "anchor": {"x": 720, "y": 480},
            },
            "target": {"kind": "new_process"},
        },
    )
    assert commit.status_code == 201, commit.text
    imported = commit.json()
    assert imported["selected_view"]["view_token"] == second_token

    exported = await client.get(
        f"/api/v1/projects/{project['id']}/bpmn/definitions/{imported['definition_id']}/export",
        headers=auth,
    )
    assert exported.status_code == 200, exported.text
    root = ElementTree.fromstring(exported.content)
    di_namespace = "http://www.omg.org/spec/BPMN/20100524/DI"
    dc_namespace = "http://www.omg.org/spec/DD/20100524/DC"
    diagrams = root.findall(f"{{{di_namespace}}}BPMNDiagram")
    assert len(diagrams) == 2
    for diagram in diagrams:
        plane = diagram.find(f"{{{di_namespace}}}BPMNPlane")
        assert plane is not None and "id" not in plane.attrib
        assert "id" not in diagram.attrib
        assert all(
            "id" not in item.attrib
            for item in list(plane)
            if item.tag in {
                f"{{{di_namespace}}}BPMNShape",
                f"{{{di_namespace}}}BPMNEdge",
            }
        )
    first_shape = diagrams[0].find(
        f"{{{di_namespace}}}BPMNPlane/{{{di_namespace}}}BPMNShape/{{{dc_namespace}}}Bounds"
    )
    second_shape = diagrams[1].find(
        f"{{{di_namespace}}}BPMNPlane/{{{di_namespace}}}BPMNShape/{{{dc_namespace}}}Bounds"
    )
    assert first_shape is not None and float(first_shape.attrib["x"]) == 100
    assert second_shape is not None and float(second_shape.attrib["x"]) == 744


async def test_canonical_bpmn_commit_returns_composite_preview_on_validation_failure(client, auth):
    project, board = await _project_board(client, auth)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/commit",
        headers=auth,
        json={
            "xml": "<not-bpmn/>",
            "destination": {
                "kind": "current_board",
                "board_id": board["id"],
                "expected_board_revision": 0,
            },
            "target": {"kind": "new_process"},
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "bpmn_import_validation_failed"
    assert detail["preview"]["supported_for_commit"] is False
    assert detail["preview"]["validation_report"]["source_xml"]["valid"] is False


async def test_canonical_bpmn_io_requires_project_access(client, auth):
    project, _board = await _project_board(client, auth)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/preview",
        json={"xml": _bpmn_xml()},
    )
    assert response.status_code == 401


async def test_canonical_bpmn_feature_flag_fails_closed_without_writes(client, auth, monkeypatch):
    project, board = await _project_board(client, auth)
    monkeypatch.setattr(settings, "ai_canonical_bpmn_enabled", False)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/bpmn/import/commit",
        headers=auth,
        json={
            "xml": _bpmn_xml(),
            "destination": {
                "kind": "current_board",
                "board_id": board["id"],
                "expected_board_revision": 0,
            },
            "target": {"kind": "new_process"},
        },
    )
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "canonical_bpmn_disabled"
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(BpmnDefinition.id))) == 0
        stored_board = await session.get(Board, UUID(board["id"]))
        assert stored_board is not None and stored_board.revision == 0
