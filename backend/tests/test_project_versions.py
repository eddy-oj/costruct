from datetime import date, timedelta
from uuid import UUID, uuid4

from app import project_versions as project_versions_module
from app.database import SessionLocal, engine
from app.models import (
    BpmnDefinition,
    ModelObject,
    Organization,
    Project,
    ProjectChangeProposal,
    ProjectVersion,
    ProjectVersionArtifact,
    ProjectVersionBlob,
    ProjectVersionSubject,
    User,
)
from app.routers import project_versions as project_versions_router
from httpx import AsyncClient
import pytest
from sqlalchemy import delete, event, func, select


async def create_project_board(client: AsyncClient, auth: dict[str, str]) -> tuple[dict, dict]:
    project_response = await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Versioned project", "description": "Checkpoint tests"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Delivery canvas"},
    )
    assert board_response.status_code == 201, board_response.text
    return project, board_response.json()


def test_apply_diff_keeps_caller_owned_state_and_diff_unchanged():
    state = {
        "schema_version": 1,
        "sections": {"tasks": {"task-1": {"id": "task-1", "title": "Original"}}},
    }
    diff = {
        "schema_version": 1,
        "sections": {"tasks": {"added": {}, "removed": [], "updated": {
            "task-1": {"id": "task-1", "title": "Updated"},
        }}},
    }

    reconstructed = project_versions_module.apply_diff(state, diff)
    reconstructed["sections"]["tasks"]["task-1"]["title"] = "Changed again"

    assert state["sections"]["tasks"]["task-1"]["title"] == "Original"
    assert diff["sections"]["tasks"]["updated"]["task-1"]["title"] == "Updated"


def test_diff_preserves_a_new_empty_versioned_section():
    before = {"schema_version": 1, "sections": {"boards": {}}}
    after = {"schema_version": 1, "sections": {"boards": {}, "board_folders": {}}}

    diff = project_versions_module.diff_states(before, after)
    reconstructed = project_versions_module.apply_diff(before, diff)

    assert "board_folders" in diff["sections"]
    assert reconstructed == after


def test_sparse_state_overrides_reconstruct_without_a_full_project_diff():
    original = {
        "schema_version": 1,
        "sections": {
            "boards": {"board-1": {"id": "board-1", "name": "Before", "revision": 3}},
            "canvas_nodes": {"node-1": {"id": "node-1", "label": {"text": "Before"}}},
        },
    }
    overrides = {
        "boards": {"board-1": {"id": "board-1", "name": "After", "revision": 4}},
        "canvas_nodes": {
            "node-1": {"id": "node-1", "label": {"text": "After"}},
            "node-2": {"id": "node-2", "label": {"text": "New"}},
        },
        "canvas_edges": {"edge-removed": None},
    }

    sparse = project_versions_module._diff_from_state_overrides(overrides)
    reconstructed = project_versions_module.apply_diff(original, sparse)

    assert reconstructed["sections"]["boards"]["board-1"]["name"] == "After"
    assert reconstructed["sections"]["canvas_nodes"]["node-1"]["label"]["text"] == "After"
    assert reconstructed["sections"]["canvas_nodes"]["node-2"]["label"]["text"] == "New"
    assert sparse["sections"]["canvas_edges"]["removed"] == ["edge-removed"]


def test_restore_value_supports_compressed_bpmn_fields():
    semantic_document = {"process": {"name": "Order fulfilment"}}

    assert project_versions_module._restore_value(
        BpmnDefinition, "semantic_document", semantic_document,
    ) == semantic_document
    assert project_versions_module._restore_value(
        BpmnDefinition, "canonical_xml", "<definitions />",
    ) == "<definitions />"


async def test_bpmn_authority_is_stored_once_as_a_checksum_blob(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    authority_text = "normative-authority-" * 25_000
    async with SessionLocal() as session:
        process = ModelObject(
            project_id=UUID(project["id"]),
            object_type="bpmnContainer",
            name="Blob-backed process",
            metadata_values={},
        )
        session.add(process)
        await session.flush()
        definition = BpmnDefinition(
            project_id=UUID(project["id"]),
            process_model_object_id=process.id,
            semantic_document={"normative_document": {"source": authority_text}},
            canonical_xml=f"<definitions>{authority_text}</definitions>",
            validation_report={"evidence": authority_text},
        )
        session.add(definition)
        await session.commit()
        definition_id = definition.id

    first = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth, json={},
    )
    second = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth, json={},
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    async with SessionLocal() as session:
        blob_count = await session.scalar(select(func.count(ProjectVersionBlob.id)))
        blob = await session.scalar(select(ProjectVersionBlob))
        artifact = await session.scalar(select(ProjectVersionArtifact).where(
            ProjectVersionArtifact.version_id == UUID(first.json()["id"]),
        ))
        version = await session.get(ProjectVersion, UUID(second.json()["id"]))
        assert artifact is not None
        stored = project_versions_module.decode_artifact(artifact)
        stored_definition = stored["sections"]["bpmn_definitions"][str(definition_id)]
        reconstructed = await project_versions_module.reconstruct_version_state(
            session, version,
        )

    assert blob_count == 1
    assert blob is not None
    assert blob.raw_byte_count > artifact.raw_byte_count * 50
    assert set(project_versions_module.BPMN_AUTHORITY_FIELDS).isdisjoint(stored_definition)
    assert len(stored_definition[project_versions_module.BPMN_AUTHORITY_BLOB_REF]) == 64
    restored_definition = reconstructed["sections"]["bpmn_definitions"][str(definition_id)]
    assert restored_definition["semantic_document"]["normative_document"]["source"] == authority_text
    assert restored_definition["canonical_xml"] == f"<definitions>{authority_text}</definitions>"
    assert restored_definition["validation_report"] == {"evidence": authority_text}


async def test_explicit_batch_key_coalesces_one_logical_operation(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    project_id = UUID(project["id"])
    async with SessionLocal() as session:
        stored_project = await session.get(Project, project_id)
        assert stored_project is not None
        actor = await session.get(User, stored_project.owner_id)
        assert actor is not None
        first = await project_versions_module.create_project_version(
            session, project_id, actor, "Bulk classification", batch_key="bulk-run-1",
        )
        await session.commit()
        first_id = first.id

        stored_project.description = "Completed the full bulk classification"
        second = await project_versions_module.create_project_version(
            session, project_id, actor, "Bulk classification", batch_key="bulk-run-1",
        )
        await session.commit()
        versions = list(await session.scalars(select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
        )))
        state = await project_versions_module.reconstruct_version_state(session, second)

    assert second.id == first_id
    assert len(versions) == 1
    assert next(iter(state["sections"]["project"].values()))["description"] == (
        "Completed the full bulk classification"
    )


async def test_reconstruction_batches_the_chain_and_avoids_full_state_copies(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project, board = await create_project_board(client, auth)
    node_ids = [str(uuid4()) for _ in range(25)]
    node_id = node_ids[0]
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node", "action": "create", "id": item_id,
                "data": {
                    "node_type": "rect", "x": 40 + index * 20, "y": 80,
                    "width": 180, "height": 100, "style": {"fill": "#ffffff"},
                    "label": {"text": "Fast reconstruction" if index == 0 else f"Context {index}"},
                    "payload": {"evidence": f"initial-{index}"},
                },
            } for index, item_id in enumerate(node_ids)],
        },
    )
    assert created.status_code == 200, created.text
    first = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={})
    assert first.status_code == 201, first.text

    revision = created.json()["revision"]
    latest = first.json()
    for x_position in (260, 480):
        updated = await client.post(
            f"/api/v1/boards/{board['id']}/operations",
            headers=auth,
            json={
                "clientRequestId": str(uuid4()),
                "baseRevision": revision,
                "operations": [{
                    "entity": "node", "action": "update", "id": node_id,
                    "data": {"x": x_position},
                }],
            },
        )
        assert updated.status_code == 200, updated.text
        revision = updated.json()["revision"]
        saved = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={})
        assert saved.status_code == 201, saved.text
        latest = saved.json()

    async with SessionLocal() as session:
        version = await session.get(ProjectVersion, UUID(latest["id"]))
        assert version is not None and version.chain_length == 2

        def reject_full_state_copy(_value):
            raise AssertionError("reconstruction copied the complete project state")

        monkeypatch.setattr(project_versions_module, "deepcopy", reject_full_state_copy)
        statements: list[str] = []

        def record_statement(_connection, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
        try:
            state = await project_versions_module.reconstruct_version_state(session, version)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record_statement)

    assert len(statements) == 1
    reconstructed_node = state["sections"]["canvas_nodes"][node_id]
    assert reconstructed_node["x"] == 480
    assert reconstructed_node["label"]["text"] == "Fast reconstruction"


async def test_project_versions_save_compact_diffs_and_expose_history(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project, board = await create_project_board(client, auth)
    node_ids = [str(uuid4()) for _ in range(25)]
    node_id = node_ids[0]
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": item_id,
                "data": {
                    "node_type": "rect",
                    "x": 40 + (index % 5) * 220,
                    "y": 80 + (index // 5) * 140,
                    "width": 180,
                    "height": 100,
                    "style": {"fill": "#ffffff"},
                    "label": {"text": "Design review" if index == 0 else f"Planning item {index}"},
                    "payload": {"sequence": index, "notes": f"Independent planning detail {index}"},
                },
            } for index, item_id in enumerate(node_ids)],
        },
    )
    assert created.status_code == 200, created.text

    first = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Initial layout"},
    )
    assert first.status_code == 201, first.text
    assert first.json()["sequence"] == 1
    assert first.json()["artifact_kind"] == "snapshot"

    updated = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": created.json()["revision"],
            "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {"x": 260}}],
        },
    )
    assert updated.status_code == 200, updated.text

    encoded_payloads: list[dict] = []
    original_encode_payload = project_versions_module.encode_payload

    def capture_encode_payload(payload):
        encoded_payloads.append(payload)
        return original_encode_payload(payload)

    monkeypatch.setattr(
        project_versions_module, "encode_payload", capture_encode_payload,
    )

    second = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={},
    )
    assert second.status_code == 201, second.text
    assert second.json()["sequence"] == 2
    assert second.json()["label"] == "Version 2"
    assert second.json()["artifact_kind"] == "diff"
    assert len(encoded_payloads) == 1
    assert "updated" in encoded_payloads[0]["sections"]["canvas_nodes"]

    history = await client.get(f"/api/v1/projects/{project['id']}/versions", headers=auth)
    assert history.status_code == 200, history.text
    assert [item["sequence"] for item in history.json()] == [2, 1]
    assert history.json()[0]["is_latest"] is True
    assert history.json()[1]["is_latest"] is False

    detail = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{second.json()['id']}",
        headers=auth,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["summary"]["updated"] >= 1
    canvas_changes = next(section for section in detail.json()["sections"] if section["section"] == "canvas_nodes")
    node_change = next(item for item in canvas_changes["updated"] if item["id"] == node_id)
    assert node_change["label"] == "Design review"
    assert "x" in node_change["fields"]

    comparison = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{second.json()['id']}/compare",
        headers=auth,
        params={"from_version_id": first.json()["id"]},
    )
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["from_version"]["sequence"] == 1
    assert comparison.json()["to_version"]["sequence"] == 2
    assert comparison.json()["summary"]["updated"] >= 1
    compared_nodes = next(section for section in comparison.json()["sections"] if section["section"] == "canvas_nodes")
    compared_node = next(item for item in compared_nodes["updated"] if item["id"] == node_id)
    assert "x" in compared_node["fields"]

    historical_snapshot = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{first.json()['id']}/boards/{board['id']}/snapshot",
        headers=auth,
    )
    assert historical_snapshot.status_code == 200, historical_snapshot.text
    historical_node = next(item for item in historical_snapshot.json()["nodes"] if item["id"] == node_id)
    assert historical_node["x"] == 40
    assert historical_snapshot.json()["board"]["name"] == "Delivery canvas"

    renamed = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{first.json()['id']}",
        headers=auth,
        json={"label": "  Baseline layout  "},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["label"] == "Baseline layout"


async def test_saving_after_a_damaged_version_starts_a_fresh_snapshot(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node", "action": "create", "id": node_id,
                "data": {"node_type": "rect", "x": 40, "y": 80, "width": 180, "height": 100, "style": {}, "label": {"text": "Repairable"}, "payload": {}},
            }],
        },
    )
    assert created.status_code == 200, created.text
    revision = created.json()["revision"]

    async def move_node(x: int) -> None:
        nonlocal revision
        moved = await client.post(
            f"/api/v1/boards/{board['id']}/operations",
            headers=auth,
            json={"clientRequestId": str(uuid4()), "baseRevision": revision, "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {"x": x}}]},
        )
        assert moved.status_code == 200, moved.text
        revision = moved.json()["revision"]

    async def save() -> dict:
        saved = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={})
        assert saved.status_code == 201, saved.text
        return saved.json()

    first = await save()
    assert first["artifact_kind"] == "snapshot"
    await move_node(120)
    second = await save()
    assert second["artifact_kind"] == "diff"

    # Simulate a database recovery that lost the second version's content.
    async with SessionLocal() as session:
        await session.execute(delete(ProjectVersionArtifact).where(ProjectVersionArtifact.version_id == UUID(second["id"])))
        await session.commit()
        damaged = await session.get(ProjectVersion, UUID(second["id"]))
        with pytest.raises(project_versions_module.ProjectVersionChainError):
            await project_versions_module.reconstruct_version_state(session, damaged)

    await move_node(200)
    third = await save()
    assert third["artifact_kind"] == "snapshot"
    async with SessionLocal() as session:
        repaired = await session.get(ProjectVersion, UUID(third["id"]))
        assert repaired.trigger_reason == "chain_repair"
        assert repaired.base_version_id is None
        assert repaired.chain_length == 0
        assert str(repaired.parent_version_id) == second["id"]
        subjects = list(await session.scalars(select(ProjectVersionSubject).where(ProjectVersionSubject.version_id == repaired.id)))
        # Compared with the last readable snapshot, the board changed; nothing
        # unchanged is reported as newly added.
        assert [(item.subject_type, str(item.subject_id), item.change_kind) for item in subjects] == [("board", board["id"], "changed")]

    await move_node(280)
    fourth = await save()
    assert fourth["artifact_kind"] == "diff"
    async with SessionLocal() as session:
        latest = await session.get(ProjectVersion, UUID(fourth["id"]))
        assert str(latest.base_version_id) == third["id"]
        state = await project_versions_module.reconstruct_version_state(session, latest)
    assert state["sections"]["canvas_nodes"][node_id]["x"] == 280


async def test_version_history_is_clamped_to_the_project_plan(
    client: AsyncClient,
    auth: dict[str, str],
    monkeypatch,
):
    project, _board = await create_project_board(client, auth)
    observed_limits: list[int] = []

    async def capture_limit(_session, _project_id, limit=50):
        observed_limits.append(limit)
        return []

    monkeypatch.setattr(project_versions_router, "list_project_versions", capture_limit)
    for plan_key, expected_limit in (("free", 5), ("pro", 100), ("team", 200), ("enterprise", 200)):
        async with SessionLocal() as session:
            stored_project = await session.get(Project, UUID(project["id"]))
            assert stored_project is not None
            organization = await session.get(Organization, stored_project.organization_id)
            assert organization is not None
            organization.plan_key = plan_key
            await session.commit()

        response = await client.get(
            f"/api/v1/projects/{project['id']}/versions",
            headers=auth,
            params={"limit": 200},
        )
        assert response.status_code == 200, response.text
        assert observed_limits[-1] == expected_limit


async def test_governance_readiness_is_computed_from_existing_project_evidence(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    initial = await client.get(f"/api/v1/projects/{project['id']}/governance/readiness", headers=auth)
    assert initial.status_code == 200, initial.text
    assert initial.json()["score"] == 20
    assert initial.json()["counts"]["versions"] == 0
    assert initial.json()["checks"][0]["status"] == "missing"

    document = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Change rationale", "content": "Governed delivery context and rollback owner."},
    )
    assert document.status_code == 201, document.text
    version = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "Governance baseline"},
    )
    assert version.status_code == 201, version.text

    control_id = str(uuid4())
    bpmn_control = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [{
            "entity": "node", "action": "create", "id": str(uuid4()),
            "data": {
                "node_type": "bpmnTask", "x": 80, "y": 80, "width": 180, "height": 90,
                "label": {"text": "Security approval"},
                "payload": {"bpmn_financial_controls": [{
                    "id": control_id, "control_id": "CTRL-001", "name": "Security approval",
                    "owner_label": "Security lead", "frequency": "Each release", "risk_level": "high",
                    "evidence_url": "https://evidence.example/control-1", "status": "active", "key_control": True,
                    "control_type": "preventive", "execution_type": "manual", "assertions": ["authorization"],
                    "testing_status": "passed", "last_tested_date": "2026-08-20",
                }]},
            },
        }],
    })
    assert bpmn_control.status_code == 200, bpmn_control.text
    task = (await client.post("/api/v1/tasks", headers=auth, json={
        "project_id": project["id"], "title": "Prepare security evidence",
        "description": "Compile the release decision and attach the signed security evidence.",
        "metadata_values": {"acceptance_evidence": "Signed security approval"},
    })).json()
    assigned = await client.post(f"/api/v1/tasks/{task['id']}/assignments", headers=auth, json={
        "subject_key": "security-team", "subject_label": "Security team", "responsibility": "accountable",
    })
    assert assigned.status_code == 201, assigned.text
    timeline = (await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"], "name": "Evidence plan",
    })).json()
    lane = (await client.post(f"/api/v1/timelines/{timeline['id']}/lanes", headers=auth, json={"label": "Governance"})).json()
    scheduled = await client.post(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth, json={
        "task_id": task["id"], "lane_id": lane["id"], "start_date": date.today().isoformat(),
        "finish_date": (date.today() + timedelta(days=2)).isoformat(),
    })
    assert scheduled.status_code == 201, scheduled.text

    readiness = await client.get(f"/api/v1/projects/{project['id']}/governance/readiness", headers=auth)
    assert readiness.status_code == 200, readiness.text
    body = readiness.json()
    assert body["score"] > initial.json()["score"]
    assert body["counts"]["documents"] == 1
    assert body["counts"]["versions"] == 1
    assert body["dossier"]["documents"][0]["title"] == "Change rationale"
    assert body["dossier"]["versions"][0]["label"] == "Governance baseline"
    assert body["counts"]["bpmn_controls"] == 1
    assert body["counts"]["ready_bpmn_controls"] == 1
    assert body["counts"]["tasks"] == 1
    assert body["counts"]["ready_tasks"] == 1
    assert next(check for check in body["checks"] if check["key"] == "controls")["status"] == "ready"
    assert next(check for check in body["checks"] if check["key"] == "tasks")["status"] == "ready"
    assert body["dossier"]["controls"][0]["missing_fields"] == []
    assert body["dossier"]["tasks"][0]["has_custom_evidence"] is True


async def test_readiness_findings_can_be_previewed_and_added_to_programme_plan(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    process_id = str(uuid4())
    step_id = str(uuid4())
    created = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        "clientRequestId": str(uuid4()), "baseRevision": 0,
        "operations": [
            {"entity": "node", "action": "create", "id": process_id, "data": {
                "node_type": "bpmnContainer", "x": 40, "y": 40, "width": 700, "height": 380,
                "label": {"text": "Order to cash"}, "payload": {},
            }},
            {"entity": "node", "action": "create", "id": step_id, "data": {
                "node_type": "bpmnTask", "parent_node_id": process_id, "x": 100, "y": 100,
                "width": 180, "height": 90, "label": {"text": "Approve customer credit"}, "payload": {},
            }},
        ],
    })
    assert created.status_code == 200, created.text

    detail = await client.get(
        f"/api/v1/projects/{project['id']}/governance/readiness/checks/controls", headers=auth,
    )
    assert detail.status_code == 200, detail.text
    finding = next(item for item in detail.json()["findings"] if item["source"]["node_id"] == step_id)
    assert finding["id"] == f"controls:node:{step_id}"
    assert finding["group"]["label"] == "Order to cash"
    assert finding["source"]["board_id"] == board["id"]

    timeline_response = await client.post("/api/v1/timelines", headers=auth, json={
        "project_id": project["id"], "name": "Transformation programme",
    })
    assert timeline_response.status_code == 201, timeline_response.text
    timeline = timeline_response.json()
    request = {
        "clientRequestId": str(uuid4()), "dryRun": True, "timelineId": timeline["id"],
        "baseRevision": timeline["revision"], "items": [{
            "findingIds": [finding["id"]], "title": finding["suggested_title"],
            "description": finding["suggested_description"],
            "responsibleUserId": project["owner_id"], "accountableUserId": project["owner_id"],
            "startDate": date.today().isoformat(), "finishDate": (date.today() + timedelta(days=9)).isoformat(),
        }],
    }
    preview = await client.post(
        f"/api/v1/projects/{project['id']}/governance/remediation-plan", headers=auth, json=request,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["dryRun"] is True
    assert preview.json()["lane"]["willCreate"] is True
    assert preview.json()["items"][0]["action"] == "create"

    request["dryRun"] = False
    applied = await client.post(
        f"/api/v1/projects/{project['id']}/governance/remediation-plan", headers=auth, json=request,
    )
    assert applied.status_code == 200, applied.text
    assert len(applied.json()["createdTaskIds"]) == 1
    assert applied.json()["timelineRevision"] == timeline["revision"] + 1
    repeated = await client.post(
        f"/api/v1/projects/{project['id']}/governance/remediation-plan", headers=auth, json=request,
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["createdTaskIds"] == applied.json()["createdTaskIds"]

    refreshed = await client.get(
        f"/api/v1/projects/{project['id']}/governance/readiness/checks/controls", headers=auth,
    )
    replanned = next(item for item in refreshed.json()["findings"] if item["id"] == finding["id"])
    assert replanned["in_plan"] is True
    assert replanned["linked_task_ids"] == applied.json()["createdTaskIds"]


async def test_version_history_is_readable_but_only_editors_can_save(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    saved = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={})
    assert saved.status_code == 201, saved.text

    viewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "viewer@example.com",
        "password": "viewer-password-strong",
        "display_name": "Version Viewer",
    })
    assert viewer_registration.status_code == 201, viewer_registration.text
    viewer_auth = {"Authorization": f"Bearer {viewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": "viewer@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    history = await client.get(f"/api/v1/projects/{project['id']}/versions", headers=viewer_auth)
    assert history.status_code == 200, history.text
    assert len(history.json()) == 1
    forbidden = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=viewer_auth, json={})
    assert forbidden.status_code == 403
    rename_forbidden = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}",
        headers=viewer_auth,
        json={"label": "Viewer rename"},
    )
    assert rename_forbidden.status_code == 403


async def test_version_reviews_are_assigned_decided_and_audited(client: AsyncClient, auth: dict[str, str]):
    project, _board = await create_project_board(client, auth)
    saved = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Release candidate"},
    )
    assert saved.status_code == 201, saved.text

    reviewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "version-reviewer@example.com",
        "password": "reviewer-password-strong",
        "display_name": "Version Reviewer",
    })
    reviewer = reviewer_registration.json()["user"]
    reviewer_auth = {"Authorization": f"Bearer {reviewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": reviewer["email"], "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text

    requested = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews",
        headers=auth,
        json={"reviewer_id": reviewer["id"], "comment": "Please verify the release scope."},
    )
    assert requested.status_code == 201, requested.text
    assert requested.json()["status"] == "pending"
    assert requested.json()["reviewer"]["id"] == reviewer["id"]

    owner_cannot_decide = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews/{requested.json()['id']}",
        headers=auth,
        json={"status": "approved", "comment": ""},
    )
    assert owner_cannot_decide.status_code == 403

    missing_reason = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews/{requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "changes_requested", "comment": ""},
    )
    assert missing_reason.status_code == 422

    decided = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews/{requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "approved", "comment": "Scope verified."},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    assert decided.json()["comment"] == "Scope verified."

    reviews = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews",
        headers=auth,
    )
    assert reviews.status_code == 200
    assert [item["status"] for item in reviews.json()] == ["approved"]

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    assert audit.status_code == 200
    event_types = [item["event_type"] for item in audit.json()]
    assert "project_version.saved" in event_types
    assert "project_version.review_requested" in event_types
    assert "project_version.review_approved" in event_types


async def test_my_approvals_returns_only_pending_decisions_the_user_can_make(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    saved = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Approval candidate"},
    )
    assert saved.status_code == 201, saved.text

    reviewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "my-approvals-reviewer@example.com",
        "password": "reviewer-password-strong",
        "display_name": "Assigned Reviewer",
    })
    assert reviewer_registration.status_code == 201, reviewer_registration.text
    reviewer = reviewer_registration.json()["user"]
    reviewer_auth = {"Authorization": f"Bearer {reviewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": reviewer["email"], "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text
    requested = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews",
        headers=auth,
        json={"reviewer_id": reviewer["id"], "comment": "Check the evidence."},
    )
    assert requested.status_code == 201, requested.text
    newer_saved = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Newer approval candidate"},
    )
    assert newer_saved.status_code == 201, newer_saved.text
    newer_requested = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{newer_saved.json()['id']}/reviews",
        headers=auth,
        json={"reviewer_id": reviewer["id"], "comment": "Review this one first."},
    )
    assert newer_requested.status_code == 201, newer_requested.text

    async with SessionLocal() as session:
        proposal = ProjectChangeProposal(
            project_id=UUID(project["id"]),
            created_by_id=UUID(project["owner_id"]),
            mcp_token_id=None,
            operation="create_board",
            summary="Add the governed review board",
            payload={"name": "Review board"},
            idempotency_key=f"my-approvals-{uuid4()}",
            request_digest="b" * 64,
            status="pending",
        )
        session.add(proposal)
        await session.commit()
        proposal_id = str(proposal.id)

    reviewer_queue = await client.get("/api/v1/projects/my-approvals", headers=reviewer_auth)
    assert reviewer_queue.status_code == 200, reviewer_queue.text
    assert reviewer_queue.json()["counts"] == {
        "total": 2,
        "version_reviews": 2,
        "change_proposals": 0,
    }
    review_item = reviewer_queue.json()["items"][0]
    assert review_item["kind"] == "version_review"
    assert [item["id"] for item in reviewer_queue.json()["items"]] == [
        newer_requested.json()["id"], requested.json()["id"],
    ]
    assert review_item["version"]["id"] == newer_saved.json()["id"]
    assert review_item["version"]["created_by"]["id"] == project["owner_id"]
    assert review_item["version"]["is_latest"] is True
    assert review_item["project"]["name"] == project["name"]
    assert review_item["requested_by"]["id"] == project["owner_id"]

    filtered = await client.get(
        "/api/v1/projects/my-approvals",
        headers=reviewer_auth,
        params={"project_id": project["id"]},
    )
    assert filtered.status_code == 200, filtered.text
    assert [item["id"] for item in filtered.json()["items"]] == [
        newer_requested.json()["id"], requested.json()["id"],
    ]
    inaccessible = await client.get(
        "/api/v1/projects/my-approvals",
        headers=reviewer_auth,
        params={"project_id": str(uuid4())},
    )
    assert inaccessible.status_code == 404

    owner_queue = await client.get("/api/v1/projects/my-approvals", headers=auth)
    assert owner_queue.status_code == 200, owner_queue.text
    assert owner_queue.json()["counts"] == {
        "total": 1,
        "version_reviews": 0,
        "change_proposals": 1,
    }
    proposal_item = owner_queue.json()["items"][0]
    assert proposal_item["kind"] == "change_proposal"
    assert proposal_item["proposal"]["payload"]["name"] == "Review board"

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{saved.json()['id']}/reviews/{requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "approved", "comment": "Evidence verified."},
    )
    assert approved.status_code == 200, approved.text
    newer_approved = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{newer_saved.json()['id']}/reviews/{newer_requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "approved", "comment": "Newest evidence verified."},
    )
    assert newer_approved.status_code == 200, newer_approved.text
    after_review = await client.get("/api/v1/projects/my-approvals", headers=reviewer_auth)
    assert after_review.status_code == 200
    assert after_review.json()["counts"]["total"] == 0

    rejected = await client.patch(
        f"/api/v1/projects/{project['id']}/change-proposals/{proposal_id}",
        headers=auth,
        json={"decision": "reject", "comment": "Not required."},
    )
    assert rejected.status_code == 200, rejected.text
    after_proposal = await client.get("/api/v1/projects/my-approvals", headers=auth)
    assert after_proposal.status_code == 200
    assert after_proposal.json()["counts"]["total"] == 0


async def test_project_version_release_requires_approved_reviews_and_preserves_withdrawal_evidence(
    client: AsyncClient,
    auth: dict[str, str],
):
    project, _board = await create_project_board(client, auth)
    saved = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "August release"},
    )
    assert saved.status_code == 201, saved.text
    version = saved.json()
    assert version["release_status"] == "unreleased"
    assert version["release_notes"] == ""
    assert version["released_at"] is None
    assert version["released_by_id"] is None

    no_review = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release",
        headers=auth,
        json={"confirmation": "RELEASE", "release_notes": "Approved scope"},
    )
    assert no_review.status_code == 409, no_review.text
    assert no_review.json()["detail"]["code"] == "release_requires_review"

    reviewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "release-reviewer@example.com",
        "password": "release-reviewer-password",
        "display_name": "Release Reviewer",
    })
    assert reviewer_registration.status_code == 201, reviewer_registration.text
    reviewer = reviewer_registration.json()["user"]
    reviewer_auth = {"Authorization": f"Bearer {reviewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships",
        headers=auth,
        json={"email": reviewer["email"], "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text
    requested = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/reviews",
        headers=auth,
        json={"reviewer_id": reviewer["id"], "comment": "Verify the release evidence."},
    )
    assert requested.status_code == 201, requested.text

    pending = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release",
        headers=auth,
        json={"confirmation": "RELEASE", "release_notes": "Approved scope"},
    )
    assert pending.status_code == 409, pending.text
    assert pending.json()["detail"]["code"] == "release_reviews_not_approved"
    assert pending.json()["detail"]["statuses"] == ["pending"]

    viewer_cannot_release = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release",
        headers=reviewer_auth,
        json={"confirmation": "RELEASE", "release_notes": "Approved scope"},
    )
    assert viewer_cannot_release.status_code == 403

    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/reviews/{requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "approved", "comment": "Evidence verified."},
    )
    assert approved.status_code == 200, approved.text

    released = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release",
        headers=auth,
        json={"confirmation": "RELEASE", "release_notes": "  Approved August scope.  "},
    )
    assert released.status_code == 200, released.text
    release = released.json()
    assert release["release_status"] == "released"
    assert release["release_notes"] == "Approved August scope."
    assert release["released_at"]
    assert release["released_by_id"] == project["owner_id"]

    history = await client.get(f"/api/v1/projects/{project['id']}/versions", headers=auth)
    assert history.status_code == 200, history.text
    assert history.json()[0]["release_status"] == "released"
    assert history.json()[0]["release_notes"] == "Approved August scope."

    reviews_remain_readable = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/reviews",
        headers=auth,
    )
    assert reviews_remain_readable.status_code == 200, reviews_remain_readable.text
    assert reviews_remain_readable.json()[0]["status"] == "approved"

    rename_locked = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}",
        headers=auth,
        json={"label": "Changed published name"},
    )
    assert rename_locked.status_code == 422

    rerequest_locked = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/reviews",
        headers=auth,
        json={"reviewer_id": reviewer["id"], "comment": "Re-open"},
    )
    assert rerequest_locked.status_code == 409
    assert rerequest_locked.json()["detail"]["code"] == "released_version_reviews_locked"
    decision_locked = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/reviews/{requested.json()['id']}",
        headers=reviewer_auth,
        json={"status": "changes_requested", "comment": "Late concern"},
    )
    assert decision_locked.status_code == 409

    invalid_withdrawal = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release/withdraw",
        headers=auth,
        json={"confirmation": "WITHDRAW", "reason": "   "},
    )
    assert invalid_withdrawal.status_code == 422
    viewer_cannot_withdraw = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release/withdraw",
        headers=reviewer_auth,
        json={"confirmation": "WITHDRAW", "reason": "Not authorized"},
    )
    assert viewer_cannot_withdraw.status_code == 403

    withdrawn = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}/release/withdraw",
        headers=auth,
        json={"confirmation": "WITHDRAW", "reason": "Superseded by an urgent correction."},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["release_status"] == "withdrawn"
    assert withdrawn.json()["released_at"] == release["released_at"]
    assert withdrawn.json()["release_notes"] == "Approved August scope."

    rename_after_withdrawal = await client.patch(
        f"/api/v1/projects/{project['id']}/versions/{version['id']}",
        headers=auth,
        json={"label": "Withdrawn August release"},
    )
    assert rename_after_withdrawal.status_code == 200, rename_after_withdrawal.text

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    assert audit.status_code == 200, audit.text
    release_event = next(item for item in audit.json() if item["event_type"] == "project_version.released")
    withdrawal_event = next(
        item for item in audit.json() if item["event_type"] == "project_version.release_withdrawn"
    )
    assert release_event["data"]["review_count"] == 1
    assert withdrawal_event["data"]["reason"] == "Superseded by an urgent correction."


async def test_project_version_restore_creates_safety_version_and_audit_event(client: AsyncClient, auth: dict[str, str]):
    project, board = await create_project_board(client, auth)
    node_id = str(uuid4())
    created = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": 0,
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": node_id,
                "data": {"node_type": "rect", "x": 40, "y": 80, "label": {"text": "Baseline"}},
            }],
        },
    )
    assert created.status_code == 200, created.text
    baseline = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Approved baseline"},
    )
    assert baseline.status_code == 201, baseline.text

    changed = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={
            "clientRequestId": str(uuid4()),
            "baseRevision": created.json()["revision"],
            "operations": [{"entity": "node", "action": "update", "id": node_id, "data": {"x": 640}}],
        },
    )
    assert changed.status_code == 200, changed.text
    current = await client.post(
        f"/api/v1/projects/{project['id']}/versions",
        headers=auth,
        json={"label": "Moved layout"},
    )
    assert current.status_code == 201, current.text

    restored = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{baseline.json()['id']}/restore",
        headers=auth,
        json={"confirmation": "RESTORE"},
    )
    assert restored.status_code == 200, restored.text
    result = restored.json()
    assert result["restored_version"]["sequence"] == 4
    assert result["restored_version"]["label"] == "Restored V1: Approved baseline"

    live = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert live.status_code == 200, live.text
    live_node = next(item for item in live.json()["nodes"] if item["id"] == node_id)
    assert live_node["x"] == 40

    safety = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{result['safety_version_id']}/boards/{board['id']}/snapshot",
        headers=auth,
    )
    assert safety.status_code == 200, safety.text
    safety_node = next(item for item in safety.json()["nodes"] if item["id"] == node_id)
    assert safety_node["x"] == 640

    audit = await client.get(f"/api/v1/projects/{project['id']}/audit-events", headers=auth)
    restore_event = next(item for item in audit.json() if item["event_type"] == "project_version.restored")
    assert restore_event["data"]["target_version_id"] == baseline.json()["id"]
    assert restore_event["data"]["safety_version_id"] == result["safety_version_id"]


async def test_project_version_restore_inserts_timeline_parents_before_linking_children(
    client: AsyncClient,
    auth: dict[str, str],
):
    from datetime import date
    from app.models import ModelObject, Task, Timeline, TimelineLane, TimelineTask

    project, _board = await create_project_board(client, auth)
    project_id = UUID(project["id"])
    child_schedule_id = UUID("00000000-0000-0000-0000-000000000001")
    parent_schedule_id = UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
    async with SessionLocal() as session:
        timeline_object = ModelObject(project_id=project_id, object_type="timeline", name="Plan")
        parent_object = ModelObject(project_id=project_id, object_type="activity", name="Parent")
        child_object = ModelObject(project_id=project_id, object_type="activity", name="Child")
        session.add_all([timeline_object, parent_object, child_object])
        await session.flush()
        timeline = Timeline(model_object_id=timeline_object.id, project_id=project_id, name="Plan")
        parent_task = Task(model_object_id=parent_object.id, project_id=project_id, title="Parent")
        child_task = Task(model_object_id=child_object.id, project_id=project_id, title="Child")
        session.add_all([timeline, parent_task, child_task])
        await session.flush()
        lane = TimelineLane(timeline_id=timeline.id, label="Delivery", sort_order=0)
        session.add(lane)
        await session.flush()
        parent_schedule = TimelineTask(
            id=parent_schedule_id, timeline_id=timeline.id, task_id=parent_task.id,
            parent_id=None, lane_id=lane.id, start_date=date(2026, 1, 1), finish_date=date(2026, 1, 2),
        )
        child_schedule = TimelineTask(
            id=child_schedule_id, timeline_id=timeline.id, task_id=child_task.id,
            parent_id=parent_schedule_id, lane_id=lane.id, start_date=date(2026, 1, 1), finish_date=date(2026, 1, 2),
        )
        session.add_all([parent_schedule, child_schedule])
        await session.commit()

    baseline = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "Nested plan"},
    )
    assert baseline.status_code == 201, baseline.text
    async with SessionLocal() as session:
        child_schedule = await session.get(TimelineTask, child_schedule_id)
        child_schedule.parent_id = None
        await session.commit()

    restored = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{baseline.json()['id']}/restore",
        headers=auth,
        json={"confirmation": "RESTORE"},
    )
    assert restored.status_code == 200, restored.text
    async with SessionLocal() as session:
        child_schedule = await session.get(TimelineTask, child_schedule_id)
        assert child_schedule is not None
        assert child_schedule.parent_id == parent_schedule_id


async def test_sparse_checkpoint_captures_live_rows_without_replaying_history(client, auth, monkeypatch):
    from datetime import datetime
    from sqlalchemy import select
    from app.models import Board, CanvasNode, Project, ProjectVersionArtifact, User
    project, board = await create_project_board(client, auth)
    project_id, board_id = UUID(project["id"]), UUID(board["id"])
    evidence = {"kind": "checkpoint-test", "receipt": "preserved"}
    async with SessionLocal() as session:
        stored_project = await session.get(Project, project_id)
        actor = await session.get(User, stored_project.owner_id)
        first = CanvasNode(board_id=board_id, node_type="rectangle", label={"text": "Before"})
        removed = CanvasNode(board_id=board_id, node_type="rectangle", label={"text": "Remove"})
        untouched = CanvasNode(board_id=board_id, node_type="rectangle", label={"text": "Keep"})
        session.add_all([first, removed, untouched])
        await session.flush()
        baseline = await project_versions_module.create_project_version(session, project_id, actor, "Before checkpoint")
        await session.commit()
        first.label = {"text": "After"}
        removed.deleted_at = datetime(2026, 1, 1)
        added = CanvasNode(board_id=board_id, node_type="rectangle", label={"text": "Added"})
        session.add(added)
        stored_board = await session.get(Board, board_id)
        stored_board.revision += 1
        await session.flush()
        fields = project_versions_module.SECTION_FIELDS["canvas_nodes"][1]
        overrides = {"boards": {str(board_id): project_versions_module._version_model_dict(stored_board, project_versions_module.SECTION_FIELDS["boards"][1])}, "canvas_nodes": {str(first.id): project_versions_module._version_model_dict(first, fields), str(removed.id): None, str(added.id): project_versions_module._version_model_dict(added, fields)}}
        async def replay_forbidden(*args, **kwargs):
            raise AssertionError("A mandatory sparse checkpoint must not decode old history")
        with monkeypatch.context() as patch:
            patch.setattr(project_versions_module, "SNAPSHOT_CHAIN_CAP", 1)
            patch.setattr(project_versions_module, "reconstruct_version_state", replay_forbidden)
            checkpoint = await project_versions_module.create_project_version(session, project_id, actor, "Checkpoint", state_overrides=overrides, integrity_evidence=evidence)
        await session.commit()
        assert checkpoint.artifact_kind == "snapshot"
        assert checkpoint.trigger_reason == "chain_cap"
        assert checkpoint.parent_version_id == baseline.id
        assert checkpoint.base_version_id is None and checkpoint.chain_length == 0
        artifact = await session.scalar(select(ProjectVersionArtifact).where(ProjectVersionArtifact.version_id == checkpoint.id))
        assert artifact.payload_type == "state"
        assert project_versions_module.decode_artifact(artifact)["integrity_evidence"] == evidence
        restored = await project_versions_module.reconstruct_version_state(session, checkpoint)
        nodes = restored["sections"]["canvas_nodes"]
        assert nodes[str(first.id)]["label"]["text"] == "After"
        assert str(removed.id) not in nodes
        assert nodes[str(added.id)]["label"]["text"] == "Added"
        assert nodes[str(untouched.id)]["label"]["text"] == "Keep"
        old = await project_versions_module.reconstruct_version_state(session, baseline)
        assert old["sections"]["canvas_nodes"][str(first.id)]["label"]["text"] == "Before"
        assert str(removed.id) in old["sections"]["canvas_nodes"]


async def test_snapshot_rows_read_only_declared_fields_without_tracking(client, auth):
    from sqlalchemy import select
    from app.models import CanvasNode
    project, board = await create_project_board(client, auth)
    async with SessionLocal() as session:
        node = CanvasNode(board_id=UUID(board["id"]), node_type="rectangle", label={"text": "Révision 日本語"}, style={"unused": "large presentation content" * 100})
        session.add(node)
        await session.commit()
        node_id = node.id
    async with SessionLocal() as session:
        rows = await project_versions_module._rows_by_id(session, CanvasNode, ("id", "node_type", "label"), CanvasNode.id == node_id)
        assert rows == {str(node_id): {"id": str(node_id), "node_type": "rectangle", "label": {"text": "Révision 日本語"}}}
        assert not session.identity_map
