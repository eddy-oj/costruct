from __future__ import annotations

from uuid import UUID, uuid4

from app.database import SessionLocal
from app.models import Project, ProjectDocument
from httpx import AsyncClient


async def create_fixture(client: AsyncClient, auth: dict[str, str]) -> tuple[dict, dict, dict, dict, dict]:
    project_response = await client.post(
        "/api/v1/projects", headers=auth,
        json={"name": "Deliverables project", "description": "Structured evidence"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    board_response = await client.post(
        "/api/v1/boards", headers=auth,
        json={"project_id": project["id"], "name": "Evidence board"},
    )
    assert board_response.status_code == 201, board_response.text
    document_response = await client.post(
        f"/api/v1/projects/{project['id']}/documents", headers=auth,
        json={"title": "Delivery dossier", "content": "Signed delivery evidence."},
    )
    assert document_response.status_code == 201, document_response.text
    task_response = await client.post(
        "/api/v1/tasks", headers=auth,
        json={"project_id": project["id"], "title": "Ship governed release"},
    )
    assert task_response.status_code == 201, task_response.text
    task = task_response.json()
    timeline = await client.post(
        "/api/v1/timelines", headers=auth,
        json={"project_id": project["id"], "name": "Evidence timeline"},
    )
    assert timeline.status_code == 201, timeline.text
    lane = await client.post(
        f"/api/v1/timelines/{timeline.json()['id']}/lanes", headers=auth,
        json={"label": "Delivery"},
    )
    assert lane.status_code == 201, lane.text
    scheduled = await client.post(
        f"/api/v1/timelines/{timeline.json()['id']}/tasks", headers=auth,
        json={
            "task_id": task["id"], "lane_id": lane.json()["id"],
            "start_date": "2026-08-01", "finish_date": "2026-08-02",
        },
    )
    assert scheduled.status_code == 201, scheduled.text
    placed = await client.post(
        f"/api/v1/boards/{board_response.json()['id']}/timeline-placements/{timeline.json()['id']}",
        headers=auth, json={"x": 40, "y": 40, "width": 900, "height": 520},
    )
    assert placed.status_code == 201, placed.text
    return project, board_response.json(), document_response.json(), task, timeline.json()


async def test_deliverables_reconcile_with_stable_ids_revision_and_snapshot(
    client: AsyncClient, auth: dict[str, str],
):
    project, board, document, task, _timeline = await create_fixture(client, auth)
    payload = {
        "baseRevision": 0,
        "clientRequestId": str(uuid4()),
        "deliverables": [
            {
                "external_key": "signed-dossier",
                "kind": "project_document",
                "title": "Signed delivery dossier",
                "status": "verified",
                "sort_order": 0,
                "project_document_id": document["id"],
                "notes": "Approved by the release owner.",
            },
            {
                "external_key": "release-run",
                "kind": "ci_run",
                "title": "Release verification",
                "status": "available",
                "sort_order": 1,
                "external_url": "https://ci.example.test/runs/42",
            },
        ],
    }
    created = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth, json=payload,
    )
    assert created.status_code == 200, created.text
    assert created.json()["revision"] == 1
    ids = {item["external_key"]: item["id"] for item in created.json()["deliverables"]}

    stale_payload = {**payload, "clientRequestId": str(uuid4())}
    stale = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth, json=stale_payload,
    )
    assert stale.status_code == 409

    updated_payload = {
        "baseRevision": 1,
        "clientRequestId": str(uuid4()),
        "deliverables": [
            {**payload["deliverables"][1], "status": "verified", "sort_order": 0},
            {**payload["deliverables"][0], "sort_order": 1},
        ],
    }
    updated = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth, json=updated_payload,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2
    assert {item["external_key"]: item["id"] for item in updated.json()["deliverables"]} == ids

    listed = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert listed.status_code == 200, listed.text
    assert [item["external_key"] for item in listed.json()["deliverables"]] == [
        "release-run", "signed-dossier",
    ]

    snapshot = await client.get(f"/api/v1/boards/{board['id']}/snapshot", headers=auth)
    assert snapshot.status_code == 200, snapshot.text
    assert {item["external_key"] for item in snapshot.json()["taskDeliverables"]} == set(ids)

    viewer_registration = await client.post("/api/v1/auth/register", json={
        "email": "deliverables-viewer@example.com", "password": "viewer-password-strong",
        "display_name": "Deliverables Viewer",
    })
    assert viewer_registration.status_code == 201, viewer_registration.text
    viewer_auth = {"Authorization": f"Bearer {viewer_registration.json()['access_token']}"}
    membership = await client.post(
        f"/api/v1/projects/{project['id']}/memberships", headers=auth,
        json={"email": "deliverables-viewer@example.com", "role": "viewer"},
    )
    assert membership.status_code == 201, membership.text
    assert (await client.get(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=viewer_auth,
    )).status_code == 200
    forbidden = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=viewer_auth,
        json={"baseRevision": 2, "clientRequestId": str(uuid4()), "deliverables": []},
    )
    assert forbidden.status_code == 403


async def test_deliverables_reject_cross_project_refs_unsafe_paths_hashes_and_limits(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board, _document, task, _timeline = await create_fixture(client, auth)
    async with SessionLocal() as session:
        source_project = await session.get(Project, UUID(project["id"]))
        assert source_project is not None
        foreign_project = Project(
            name="Foreign project", description="Out of scope",
            owner_id=source_project.owner_id, organization_id=source_project.organization_id,
        )
        session.add(foreign_project)
        await session.flush()
        foreign_document = ProjectDocument(
            project_id=foreign_project.id, model_object_id=None, title="Foreign evidence", content="",
            created_by_id=source_project.owner_id, updated_by_id=source_project.owner_id,
        )
        session.add(foreign_document)
        await session.commit()
        foreign_document_id = str(foreign_document.id)
    cases = [
        ({
            "external_key": "foreign", "kind": "project_document", "title": "Foreign",
            "status": "planned", "sort_order": 0, "project_document_id": foreign_document_id,
        }, "invalid_native_reference"),
        ({
            "external_key": "missing", "kind": "project_document", "title": "Missing",
            "status": "planned", "sort_order": 0, "project_document_id": str(uuid4()),
        }, "invalid_native_reference"),
        ({
            "external_key": "path", "kind": "repository_file", "title": "Path",
            "status": "planned", "sort_order": 0, "repository": "owner/repo",
            "source_revision": "a" * 40, "repository_path": "evidence/../secret.txt",
        }, "unsafe_repository_path"),
        ({
            "external_key": "hash", "kind": "repository_file", "title": "Hash",
            "status": "planned", "sort_order": 0, "repository": "owner/repo",
            "source_revision": "ABC", "repository_path": "evidence/report.md",
        }, "invalid_source_revision"),
        ({
            "external_key": "unsafe-url", "kind": "external_url", "title": "Unsafe URL",
            "status": "planned", "sort_order": 0,
            "external_url": "https://user:secret@example.test/evidence",
        }, "invalid_external_url"),
    ]
    for item, code in cases:
        response = await client.put(
            f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
            json={"baseRevision": 0, "clientRequestId": str(uuid4()), "deliverables": [item]},
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == code

    too_many = [{
        "external_key": f"item-{index}", "kind": "external_url", "title": f"Item {index}",
        "status": "planned", "sort_order": index,
        "external_url": f"https://example.test/{uuid4()}",
    } for index in range(21)]
    response = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
        json={"baseRevision": 0, "clientRequestId": str(uuid4()), "deliverables": too_many},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "deliverable_limit"


async def test_project_versions_diff_and_restore_structured_deliverables(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board, _document, task, _timeline = await create_fixture(client, auth)
    original = {
        "external_key": "release-evidence", "kind": "external_url",
        "title": "Release evidence", "status": "available", "sort_order": 0,
        "external_url": "https://evidence.example.test/releases/1",
    }
    created = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
        json={"baseRevision": 0, "clientRequestId": str(uuid4()), "deliverables": [original]},
    )
    assert created.status_code == 200, created.text
    deliverable_id = created.json()["deliverables"][0]["id"]
    baseline = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth,
        json={"label": "Deliverable baseline"},
    )
    assert baseline.status_code == 201, baseline.text

    changed = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
        json={
            "baseRevision": 1, "clientRequestId": str(uuid4()),
            "deliverables": [{**original, "title": "Verified release evidence", "status": "verified"}],
        },
    )
    assert changed.status_code == 200, changed.text
    current = await client.post(
        f"/api/v1/projects/{project['id']}/versions", headers=auth,
        json={"label": "Verified evidence"},
    )
    assert current.status_code == 201, current.text
    detail = await client.get(
        f"/api/v1/projects/{project['id']}/versions/{current.json()['id']}", headers=auth,
    )
    assert detail.status_code == 200, detail.text
    section = next(
        item for item in detail.json()["sections"] if item["section"] == "task_deliverables"
    )
    assert section["updated"][0]["id"] == deliverable_id
    assert {"title", "status"}.issubset(section["updated"][0]["fields"])

    restored = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{baseline.json()['id']}/restore", headers=auth,
        json={"confirmation": "RESTORE"},
    )
    assert restored.status_code == 200, restored.text
    listed = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert listed.status_code == 200, listed.text
    item = listed.json()["deliverables"][0]
    assert item["id"] == deliverable_id
    assert item["title"] == "Release evidence"
    assert item["status"] == "available"


async def test_timeline_import_dry_run_merge_and_replace_deliverables(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board, _document, task, timeline = await create_fixture(client, auth)
    existing = {
        "external_key": "existing", "kind": "external_url", "title": "Existing evidence",
        "status": "available", "sort_order": 0, "external_url": "https://example.test/existing",
    }
    seeded = await client.put(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
        json={"baseRevision": 0, "clientRequestId": str(uuid4()), "deliverables": [existing]},
    )
    assert seeded.status_code == 200, seeded.text
    current_timeline = await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)
    assert current_timeline.status_code == 200, current_timeline.text
    row = {
        "rowNumber": 2, "outline": "1", "activity": task["title"], "lane": "Delivery",
        "start": "2026-08-01", "finish": "2026-08-02", "status": "Not started",
        "progress": "0", "assignments": "", "dependencies": "", "deliverables": "",
        "metadata": {},
    }
    v1_import = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={
            "clientRequestId": str(uuid4()), "baseRevision": current_timeline.json()["revision"],
            "dryRun": False, "rows": [row],
        },
    )
    assert v1_import.status_code == 200, v1_import.text
    after_v1 = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert [item["external_key"] for item in after_v1.json()["deliverables"]] == ["existing"]
    current_timeline = await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)
    imported = {
        "rowNumber": 2, "activityId": task["id"], "outline": "1", "activity": task["title"],
        "externalKey": "new-evidence", "kind": "external_url", "title": "Imported evidence",
        "status": "available", "resourceId": "", "repository": "", "sourceRevision": "",
        "repositoryPath": "", "sha256": "", "url": "https://example.test/imported",
        "notes": "Workbook evidence", "sortOrder": "1",
    }
    base = {
        "baseRevision": current_timeline.json()["revision"], "rows": [row],
        "deliverables": [imported], "deliverablesMode": "merge",
        "workbookProjectId": project["id"], "workbookTimelineId": timeline["id"],
    }
    preview = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={**base, "clientRequestId": str(uuid4()), "dryRun": True},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["canImport"] is True
    assert preview.json()["summary"]["createdDeliverables"] == 1
    after_preview = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert [item["external_key"] for item in after_preview.json()["deliverables"]] == ["existing"]

    applied = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={**base, "clientRequestId": str(uuid4()), "dryRun": False},
    )
    assert applied.status_code == 200, applied.text
    merged = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert {item["external_key"] for item in merged.json()["deliverables"]} == {
        "existing", "new-evidence",
    }

    latest_timeline = await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)
    replace = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={
            **base, "baseRevision": latest_timeline.json()["revision"],
            "clientRequestId": str(uuid4()), "dryRun": False, "deliverablesMode": "replace",
            "deliverables": [{**imported, "status": "verified", "sortOrder": "0"}],
        },
    )
    assert replace.status_code == 200, replace.text
    assert replace.json()["summary"]["removedDeliverables"] == 1
    replaced = await client.get(f"/api/v1/tasks/{task['id']}/deliverables", headers=auth)
    assert [(item["external_key"], item["status"]) for item in replaced.json()["deliverables"]] == [
        ("new-evidence", "verified"),
    ]


async def test_timeline_import_duplicate_deliverables_fail_closed_and_roll_back_activity_changes(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board, _document, task, timeline = await create_fixture(client, auth)
    timeline_state = await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)
    before = await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)
    before_schedule = before.json()["timelineTasks"][0]
    row = {
        "rowNumber": 2, "outline": "1", "activity": task["title"], "lane": "Delivery",
        "start": "2026-08-10", "finish": "2026-08-12", "status": "Complete", "progress": "100",
        "assignments": "", "dependencies": "", "deliverables": "", "metadata": {},
    }
    deliverable = {
        "rowNumber": 2, "activityId": task["id"], "outline": "1", "activity": task["title"],
        "externalKey": "duplicate", "kind": "external_url", "title": "Evidence",
        "status": "available", "resourceId": "", "repository": "", "sourceRevision": "",
        "repositoryPath": "", "sha256": "", "url": "https://example.test/evidence",
        "notes": "", "sortOrder": "0",
    }
    failed = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={
            "clientRequestId": str(uuid4()), "baseRevision": timeline_state.json()["revision"],
            "dryRun": False, "rows": [row], "deliverables": [deliverable, {**deliverable, "rowNumber": 3}],
            "deliverablesMode": "merge", "workbookProjectId": project["id"],
            "workbookTimelineId": timeline["id"],
        },
    )
    assert failed.status_code == 422, failed.text
    report = failed.json()["detail"]["report"]
    assert any("duplicated" in issue["message"] for issue in report["issues"])
    after = await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)
    after_task = next(item for item in after.json()["tasks"] if item["id"] == task["id"])
    after_schedule = after.json()["timelineTasks"][0]
    assert after_task["status"] == "not_started"
    assert after_schedule["start_date"] == before_schedule["start_date"]
    assert after_schedule["finish_date"] == before_schedule["finish_date"]
    assert (await client.get(
        f"/api/v1/tasks/{task['id']}/deliverables", headers=auth,
    )).json()["deliverables"] == []


async def test_timeline_import_ambiguous_deliverable_activity_fallback_fails_closed(
    client: AsyncClient, auth: dict[str, str],
):
    project, _board, _document, task, timeline = await create_fixture(client, auth)
    current = await client.get(f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth)
    lane_id = current.json()["timelineTasks"][0]["lane_id"]
    duplicate_task = await client.post(
        "/api/v1/tasks", headers=auth,
        json={"project_id": project["id"], "title": task["title"]},
    )
    assert duplicate_task.status_code == 201, duplicate_task.text
    scheduled = await client.post(
        f"/api/v1/timelines/{timeline['id']}/tasks", headers=auth,
        json={
            "task_id": duplicate_task.json()["id"], "lane_id": lane_id,
            "start_date": "2026-08-03", "finish_date": "2026-08-04",
        },
    )
    assert scheduled.status_code == 201, scheduled.text
    timeline_state = await client.get(f"/api/v1/timelines/{timeline['id']}", headers=auth)
    rows = [{
        "rowNumber": index + 2, "outline": str(index + 1), "activity": task["title"], "lane": "Delivery",
        "start": start, "finish": finish, "status": "Not started", "progress": "0",
        "assignments": "", "dependencies": "", "deliverables": "", "metadata": {},
    } for index, (start, finish) in enumerate((("2026-08-01", "2026-08-02"), ("2026-08-03", "2026-08-04")))]
    preview = await client.post(
        f"/api/v1/timelines/{timeline['id']}/import", headers=auth,
        json={
            "clientRequestId": str(uuid4()), "baseRevision": timeline_state.json()["revision"],
            "dryRun": True, "rows": rows, "deliverables": [{
                "rowNumber": 2, "activityId": "", "outline": "", "activity": task["title"],
                "externalKey": "ambiguous", "kind": "external_url", "title": "Evidence",
                "status": "available", "resourceId": "", "repository": "", "sourceRevision": "",
                "repositoryPath": "", "sha256": "", "url": "https://example.test/evidence",
                "notes": "", "sortOrder": "0",
            }],
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["canImport"] is False
    assert any(
        "ambiguous" in issue["message"] for issue in preview.json()["issues"]
        if issue["category"] == "Deliverables"
    )
