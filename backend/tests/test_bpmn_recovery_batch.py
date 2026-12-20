"""Batching must retain full proofs, fresh reads and older/distinct histories."""
from collections import Counter
from copy import deepcopy
from uuid import UUID
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import BpmnDraftBase,BpmnDraftEdit,CanvasNode
from app.bpmn.draft_journal import load_draft_projection
from app.bpmn.draft_recovery_batch import load_recovery_batch
from app.bpmn.normative_authoring_contract import BpmnPublicRestoreNodeV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_partial_geometry_drafts import save
from test_bpmn_subprocess_geometry_drafts import subprocess_xml
from test_bpmn_subprocess_lifecycle_drafts import remove,rename,restore_operations,TREE

async def test_subtree_restoration_verifies_each_shared_origin_once_and_restores_every_identity(client,auth,monkeypatch):
    from app.bpmn import draft_recovery_batch
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);undo=restore_operations(state)
        removed=await save(session,base,human,imported['board_revision'],[remove()])
        origin=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.board_id==base.board_id,BpmnDraftEdit.board_revision==removed['board_revision']));origin_id=origin.id
        checks=Counter();original=draft_recovery_batch.verify_draft_edit
        def checked(edit):checks[edit.id]+=1;return original(edit)
        monkeypatch.setattr(draft_recovery_batch,'verify_draft_edit',checked)
        await save(session,base,human,removed['board_revision'],undo)
        current=await load_draft_projection(session,base)
        assert checks[origin_id]==1
        assert {key:row.id for key,row in current.nodes_by_key.items()}=={key:row.id for key,row in state.nodes_by_key.items()}
        assert {key:row.id for key,row in current.edges_by_key.items()}=={key:row.id for key,row in state.edges_by_key.items()}

async def test_recovery_proof_is_read_only_and_next_request_rechecks_even_unrequested_sibling_fields(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);root_id=str(state.nodes_by_key['Sub'].id);other_id=str(state.nodes_by_key['X'].id)
        removed=await save(session,base,human,imported['board_revision'],[remove()]);operation=BpmnPublicRestoreNodeV1(client_node_id=UUID(root_id))
        batch=await load_recovery_batch(session,base,[operation]);proof=batch.deletions[('nodes',root_id)]
        with pytest.raises(TypeError):proof.before_rows['nodes'][root_id]['label']['text']='Changed frozen proof'
        origin=await session.get(BpmnDraftEdit,proof.id);rows=deepcopy(origin.before_rows);rows['nodes'][other_id]['label']['text']='Unsigned sibling tamper';origin.before_rows=rows;await session.commit()
        assert proof.before_rows['nodes'][root_id]['label']['text']=='Review group'
        with pytest.raises(BpmnDomainError):await load_recovery_batch(session,base,[operation])
        assert (await session.get(CanvasNode,UUID(root_id))).deleted_at is not None

async def test_older_deletion_outside_recent_window_remains_restorable_without_overwriting_later_edits(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);root_id=state.nodes_by_key['Sub'].id
        latest=await save(session,base,human,imported['board_revision'],[remove()])
        for index in range(20):latest=await save(session,base,human,latest['board_revision'],[rename('Outside','Later title '+str(index))])
        await save(session,base,human,latest['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=root_id)])
        current=await load_draft_projection(session,base)
        assert current.nodes_by_key['Sub'].id==root_id
        assert TREE&set(current.nodes_by_key)=={'Sub'}
        assert current.nodes_by_key['Outside'].label['text']=='Later title 19'

async def test_one_batch_uses_each_nodes_latest_deletion_when_their_histories_differ(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=subprocess_xml())
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        latest=await save(session,base,human,imported['board_revision'],[remove()])
        latest=await save(session,base,human,latest['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=state.nodes_by_key[key].id) for key in ['Sub','Deep','A','X']])
        latest=await save(session,base,human,latest['board_revision'],[rename('A','Latest first task'),rename('X','Latest nested task')])
        latest=await save(session,base,human,latest['board_revision'],[remove('A')])
        latest=await save(session,base,human,latest['board_revision'],[remove('X')])
        await save(session,base,human,latest['board_revision'],[BpmnPublicRestoreNodeV1(client_node_id=state.nodes_by_key[key].id) for key in ['A','X']])
        current=await load_draft_projection(session,base)
        assert current.nodes_by_key['A'].label['text']=='Latest first task'
        assert current.nodes_by_key['X'].label['text']=='Latest nested task'
        assert current.nodes_by_key['A'].payload['bpmn_draft_restored_from']!=current.nodes_by_key['X'].payload['bpmn_draft_restored_from']
