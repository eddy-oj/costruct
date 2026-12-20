from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from httpx import AsyncClient

from app.database import SessionLocal
from app.models import ProjectVersionReview
from app import version_governance as version_governance_module
from app.version_governance import _item_status, derive_version_subjects


def test_child_changes_are_indexed_under_the_owning_board() -> None:
    project_id, board_id, node_id = uuid4(), uuid4(), uuid4()
    before = {"sections": {"boards": {str(board_id): {"id": str(board_id), "name": "Process map"}}, "canvas_nodes": {}}}
    after = {"sections": {"boards": {str(board_id): {"id": str(board_id), "name": "Process map"}}, "canvas_nodes": {str(node_id): {"id": str(node_id), "board_id": str(board_id), "label": "Review"}}}}

    subjects = derive_version_subjects(project_id, before, after)

    assert [(item["subject_type"], item["subject_id"], item["subject_name"]) for item in subjects] == [("board", board_id, "Process map")]


def test_removed_item_keeps_its_historical_name() -> None:
    project_id, board_id = uuid4(), uuid4()
    before = {"sections": {"boards": {str(board_id): {"id": str(board_id), "name": "Former board"}}}}
    after = {"sections": {"boards": {}}}

    subject = derive_version_subjects(project_id, before, after)[0]

    assert subject["subject_name"] == "Former board"
    assert subject["change_kind"] == "removed"


def test_cross_version_approval_drift_and_current_version_alignment() -> None:
    signer_a, signer_b, v1_id, v2_id = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    versions = [SimpleNamespace(id=v1_id, subject_sequence=1), SimpleNamespace(id=v2_id, subject_sequence=2)]
    signoffs = [
        SimpleNamespace(signer_id=signer_a, version_subject_id=v1_id, status="approved", updated_at=now),
        SimpleNamespace(signer_id=signer_a, version_subject_id=v2_id, status="pending", updated_at=now),
        SimpleNamespace(signer_id=signer_b, version_subject_id=v2_id, status="approved", updated_at=now),
    ]

    assert _item_status({signer_a, signer_b}, versions, signoffs)[0] == "drift"

    signoffs[1].status = "approved"
    assert _item_status({signer_a, signer_b}, versions, signoffs)[0] == "aligned"

    signoffs[1].status = "changes_requested"
    assert _item_status({signer_a, signer_b}, versions, signoffs)[0] == "gap"


async def test_version_reads_never_reconstruct_history(client: AsyncClient, auth: dict[str, str], monkeypatch) -> None:
    project = (await client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "Indexed history", "description": "Read performance regression"},
    )).json()
    board = (await client.post(
        "/api/v1/boards",
        headers=auth,
        json={"project_id": project["id"], "name": "Indexed board"},
    )).json()
    saved = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "Indexed version"})
    assert saved.status_code == 201, saved.text

    async def reject_reconstruction(*_args, **_kwargs):
        raise AssertionError("version reads must use the subject index, not reconstruct history")

    monkeypatch.setattr(version_governance_module, "ensure_project_version_index", reject_reconstruction)

    urls = [
        f"/api/v1/projects/{project['id']}/versions",
        f"/api/v1/projects/{project['id']}/versions/search?type=board&query=Indexed",
        f"/api/v1/projects/{project['id']}/version-subjects?type=board&query=Indexed",
        f"/api/v1/projects/{project['id']}/governance/signoff-matrix",
    ]
    for url in urls:
        response = await client.get(url, headers=auth)
        assert response.status_code == 200, response.text

    history = (await client.get(urls[0], headers=auth)).json()
    assert history[0]["changed_subjects"][0]["subject_id"] == board["id"]


async def test_board_signoff_drift_clears_when_the_newest_item_is_approved(client: AsyncClient, auth: dict[str, str]) -> None:
    project_response = await client.post("/api/v1/projects", headers=auth, json={"name": "Governed versions", "description": "Cross-version sign-off evidence"})
    project = project_response.json()
    board_response = await client.post("/api/v1/boards", headers=auth, json={"project_id": project["id"], "name": "Approval board"})
    board = board_response.json()
    first = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "First"})
    assert first.status_code == 201, first.text

    policy = await client.put(
        f"/api/v1/projects/{project['id']}/governance/signoff-policies/board/{board['id']}",
        headers=auth,
        json={"signer_ids": [project["owner_id"]], "scope": "current_pending_and_future"},
    )
    assert policy.status_code == 200, policy.text
    detail = (await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix/board/{board['id']}", headers=auth)).json()
    first_cell = detail["cells"][0]
    approved = await client.patch(
        f"/api/v1/projects/{project['id']}/governance/version-subjects/{first_cell['version_id']}/signoffs/{first_cell['id']}",
        headers=auth,
        json={"status": "approved", "comment": "Approved V1"},
    )
    assert approved.status_code == 200, approved.text

    changed = await client.post(
        f"/api/v1/boards/{board['id']}/operations",
        headers=auth,
        json={"clientRequestId": str(uuid4()), "baseRevision": board["revision"], "operations": [{"entity": "node", "action": "create", "id": str(uuid4()), "data": {"node_type": "rect", "x": 10, "y": 10, "width": 120, "height": 80, "label": {"text": "Changed"}, "style": {}, "payload": {}}}]},
    )
    assert changed.status_code == 200, changed.text
    second = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={"label": "Second"})
    assert second.status_code == 201, second.text

    summary = (await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)).json()
    board_row = next(item for item in summary["items"] if item["type"] == "board" and item["subject_id"] == board["id"])
    assert board_row["status"] == "drift"
    assert "V1" in board_row["explanation"][0]
    async with SessionLocal() as session:
        session.add(ProjectVersionReview(
            project_id=UUID(project["id"]), version_id=UUID(second.json()["id"]),
            reviewer_id=UUID(project["owner_id"]), requested_by_id=UUID(project["owner_id"]),
            status="approved", comment="Project review complete",
        ))
        await session.commit()
    blocked_release = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{second.json()['id']}/release",
        headers=auth, json={"confirmation": "RELEASE", "release_notes": "Governed release"},
    )
    assert blocked_release.status_code == 409
    assert blocked_release.json()["detail"]["code"] == "release_item_signoffs_not_approved"

    detail = (await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix/board/{board['id']}", headers=auth)).json()
    newest_cell = next(item for item in detail["cells"] if item["version_id"] == detail["versions"][0]["id"])
    await client.patch(
        f"/api/v1/projects/{project['id']}/governance/version-subjects/{newest_cell['version_id']}/signoffs/{newest_cell['id']}",
        headers=auth,
        json={"status": "approved", "comment": "Approved V2"},
    )
    aligned = (await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)).json()
    assert next(item for item in aligned["items"] if item["type"] == "board")["status"] == "aligned"
    released = await client.post(
        f"/api/v1/projects/{project['id']}/versions/{second.json()['id']}/release",
        headers=auth, json={"confirmation": "RELEASE", "release_notes": "Governed release"},
    )
    assert released.status_code == 200, released.text


async def test_ungoverned_overview_does_not_check_every_historical_subject(client, auth, monkeypatch):
    project = (await client.post('/api/v1/projects', headers=auth, json={'name': 'Overview history'})).json()
    board = (await client.post('/api/v1/boards', headers=auth, json={'project_id': project['id'], 'name': 'History board'})).json()
    version = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={'label': 'Unreviewed version'})
    assert version.status_code == 201, version.text
    async def unnecessary_permission_check(*args, **kwargs):
        raise AssertionError('An ungoverned history entry contributes no sign-off or overview risk')
    monkeypatch.setattr(version_governance_module, '_visible_subject', unnecessary_permission_check)
    matrix = await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)
    assert matrix.status_code == 200 and matrix.json()['items'] == []
    overview = await client.get('/api/v1/projects/portfolio', headers=auth)
    assert overview.status_code == 200, overview.text
    assert any(row['id'] == project['id'] for row in overview.json()['projects'])


async def test_matrix_checks_a_governed_resource_once_and_keeps_historical_signoffs(client, auth, monkeypatch):
    from sqlalchemy import delete, func, select
    from app.models import ProjectVersionSubject, VersionSignoffPolicy
    project = (await client.post('/api/v1/projects', headers=auth, json={'name': 'Governed overview'})).json()
    board = (await client.post('/api/v1/boards', headers=auth, json={'project_id': project['id'], 'name': 'Governed board'})).json()
    first = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={'label': 'Before'})
    assert first.status_code == 201, first.text
    policy = await client.put(f"/api/v1/projects/{project['id']}/governance/signoff-policies/board/{board['id']}",
        headers=auth, json={'signer_ids': [project['owner_id']], 'scope': 'current_pending_and_future'})
    assert policy.status_code == 200, policy.text
    change = await client.post(f"/api/v1/boards/{board['id']}/operations", headers=auth, json={
        'clientRequestId': str(uuid4()), 'baseRevision': board['revision'], 'operations': [{'entity': 'node', 'action': 'create',
        'id': str(uuid4()), 'data': {'node_type': 'rect', 'x': 10, 'y': 10, 'width': 120, 'height': 80,
        'label': {'text': 'New work'}, 'style': {}, 'payload': {}}}]})
    assert change.status_code == 200, change.text
    second = await client.post(f"/api/v1/projects/{project['id']}/versions", headers=auth, json={'label': 'After'})
    assert second.status_code == 201, second.text
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(ProjectVersionSubject).where(
            ProjectVersionSubject.subject_type == 'board', ProjectVersionSubject.subject_id == UUID(board['id']))) >= 2
    checks = []
    original = version_governance_module._visible_subject
    async def counted_permission(session, project_id, user, subject, role):
        checks.append((subject.access_resource_type, subject.access_resource_id))
        return await original(session, project_id, user, subject, role)
    monkeypatch.setattr(version_governance_module, '_visible_subject', counted_permission)
    matrix = await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)
    assert matrix.status_code == 200, matrix.text
    assert len(checks) == 1
    assert matrix.json()['items'][0]['subject_id'] == board['id']
    # A removed policy must not hide surviving historical decisions.
    async with SessionLocal() as session:
        await session.execute(delete(VersionSignoffPolicy).where(VersionSignoffPolicy.project_id == UUID(project['id'])))
        await session.commit()
    historical = await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)
    assert historical.status_code == 200, historical.text
    row = next(item for item in historical.json()['items'] if item['subject_id'] == board['id'])
    assert row['status'] == 'no_policy'
    # The same visibility decision still applies to all historical versions.
    async def hidden_resource(*args, **kwargs): return False
    monkeypatch.setattr(version_governance_module, '_visible_subject', hidden_resource)
    hidden = await client.get(f"/api/v1/projects/{project['id']}/governance/signoff-matrix", headers=auth)
    assert hidden.status_code == 200 and hidden.json()['items'] == []
