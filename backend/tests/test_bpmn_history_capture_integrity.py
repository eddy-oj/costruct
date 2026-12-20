"""Fast history capture keeps the existing signed recovery wire contract."""
import base64
from copy import deepcopy
import json

import pytest
from sqlalchemy import select, update

from app.database import SessionLocal
from app.models import BpmnDraftBase, BpmnDraftEdit, CanvasNode
from app.bpmn import draft_history
from app.bpmn.draft_journal import (
    _seal, base_claims, canonical_draft_json, edit_claims, load_draft_projection,
    read_draft_chain, sign_draft_edit,
)
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_draft_service import rename, save


async def pending(client, auth):
    _project, _board, imported, base_id, actor = await prepared(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        first = await save(session, base, actor, imported['board_revision'], rename('Unfinished \U0001f30d "review"'))
        await save(session, base, actor, first['board_revision'], rename(''), request='second-capture-edit')
        await session.commit()
    return base_id


async def test_capture_matches_existing_signed_package_and_detaches_its_mutable_rows(client, auth):
    base_id = await pending(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        chain = await read_draft_chain(session, base=base)
        stored = bytes(await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base_id)))
        body = json.loads(canonical_draft_json({
            'format': draft_history.FORMAT,
            'base': {**base_claims(base), 'signature': base.signature},
            'snapshot': base64.b64encode(stored).decode('ascii'),
            'edits': [{**edit_claims(edit), 'signature': edit.signature, 'pending': edit.pending,
                       'materialized_version_id': edit.materialized_version_id,
                       'resolution_signature': edit.resolution_signature} for edit in chain],
        }))
        expected = {**body, 'signature': _seal('history', body)}
        context = await draft_history.capture_project_drafts(session, base.project_id)
        capsule, snapshot = context[str(base.definition_id)]
        assert capsule == expected
        unpacked_base, unpacked_snapshot = draft_history.unpack_capsule(capsule, project_id=base.project_id)
        assert unpacked_base.id == str(base_id) and unpacked_snapshot == snapshot
        capsule['edits'][0]['operations'][0]['name'] = 'Changed by a preview caller'
        assert chain[0].operations[0]['name'] == 'Unfinished \U0001f30d "review"'
        assert (await draft_history.capture_project_drafts(session, base.project_id))[str(base.definition_id)][0] == expected


@pytest.mark.parametrize('damage', ['completion_marker', 'earlier_payload', 'snapshot', 'native', 'scope'])
async def test_capture_still_rejects_fresh_live_damage_before_building_history(client, auth, damage):
    base_id = await pending(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        edits = list(await session.scalars(select(BpmnDraftEdit).where(BpmnDraftEdit.base_id == base_id)
                                          .order_by(BpmnDraftEdit.board_revision)))
        if damage == 'completion_marker':
            # A corrupt resolved flag must not hide this definition from capture.
            edits[-1].pending = False
        elif damage == 'earlier_payload':
            operations = deepcopy(edits[0].operations)
            operations[0]['name'] = 'Tampered before the head'
            edits[0].operations = operations
        elif damage == 'snapshot':
            stored = bytes(await session.scalar(select(BpmnDraftBase.snapshot).where(BpmnDraftBase.id == base_id)))
            await session.execute(update(BpmnDraftBase).where(BpmnDraftBase.id == base_id)
                                  .values(snapshot=stored[:-1]+bytes([stored[-1]^1])))
        elif damage == 'native':
            state = await load_draft_projection(session, base)
            node = await session.get(CanvasNode, state.nodes_by_key['Activity'].id)
            node.label = {'text': 'Changed outside the saved edit sequence'}
        else:
            edits[0].process_id = (await load_draft_projection(session, base)).nodes_by_key['Activity'].id
            sign_draft_edit(edits[0])
        await session.flush()
        with pytest.raises(BpmnDomainError):
            await draft_history.capture_project_drafts(session, base.project_id)


async def test_capture_preserves_the_recovery_package_size_limit(client, auth, monkeypatch):
    base_id = await pending(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        monkeypatch.setattr(draft_history, 'MAX_DRAFT_SNAPSHOT_BYTES', 1)
        with pytest.raises(BpmnDomainError):
            await draft_history.capture_project_drafts(session, base.project_id)


async def test_external_history_unpack_keeps_the_same_size_boundary(client, auth, monkeypatch):
    base_id = await pending(client, auth)
    async with SessionLocal() as session:
        base = await session.get(BpmnDraftBase, base_id)
        capsule, _snapshot = (await draft_history.capture_project_drafts(session, base.project_id))[str(base.definition_id)]
        monkeypatch.setattr(draft_history, 'MAX_DRAFT_SNAPSHOT_BYTES', 1)
        with pytest.raises(BpmnDomainError):
            draft_history.unpack_capsule(capsule, project_id=base.project_id)
