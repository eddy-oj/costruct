"""Compact move recovery keeps full verification and legacy-history support."""
from copy import deepcopy
from uuid import UUID
import pytest
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Board,BpmnDraftBase,BpmnDraftEdit,CanvasNode,ProjectVersion,User
from app.project_versions import create_project_version,reconstruct_version_state
from app.bpmn.draft_journal import (canonical_draft_json,load_draft_projection,read_draft_chain,
    native_snapshot,sign_draft_edit,verify_draft_edit)
from app.bpmn.draft_service import materialize_draft_base
from app.bpmn.draft_history import draft_view_state
from app.bpmn.normative_authoring_contract import BpmnPublicTranslateDiAggregateV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_draft_service import save,rename

async def moved(session,base,actor,revision):
    state=await load_draft_projection(session,base)
    return await save(session,base,actor,revision,BpmnPublicTranslateDiAggregateV1(
        semantic_root_key=state.process.payload['bpmn_semantic_key'],dx=80,dy=60),request='compact-process-move')

async def test_move_recovery_omits_untouched_metadata_but_keeps_full_receipt_and_mixed_legacy_chain(client,auth):
    _p,_b,imported,base_id,actor=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        before=native_snapshot(state);positions={k:(n.x,n.y) for k,n in state.nodes_by_key.items()}
        renamed=await save(session,base,actor,imported['board_revision'],rename('Mixed legacy title'),request='legacy-title')
        receipt=await moved(session,base,actor,renamed['board_revision']);chain=await read_draft_chain(session,base=base)
        assert len(chain)==2 and 'recovery_row_format' not in chain[0].receipt
        edit=chain[1];assert edit.receipt['recovery_row_format']=='changed-fields-v1'
        assert all(set(row)=={'id','x','y','revision'} for row in edit.after_rows['nodes'].values())
        assert all({'payload','style','label'}<=set(row) for row in receipt['changed_nodes'])
        full_size=len(canonical_draft_json({'nodes':before['nodes'],'edges':before['edges']}))
        assert len(canonical_draft_json(edit.before_rows))<full_size/2
        result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=receipt['board_revision']);await session.commit()
        assert result['validated'];state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert all((n.x,n.y)==(positions[k][0]+80,positions[k][1]+60) for k,n in state.nodes_by_key.items())
        assert state.nodes_by_key['Activity'].label['text']=='Mixed legacy title'

@pytest.mark.parametrize('damage',['format','missing_revision','mismatched_fields','unknown_field','identity','revision'])
async def test_even_signed_compact_recovery_requires_consistent_targets_and_field_contracts(client,auth,damage):
    _p,_b,imported,base_id,actor=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);await moved(session,base,actor,imported['board_revision'])
        edit=(await read_draft_chain(session,base=base))[0]
        edit.before_rows=deepcopy(edit.before_rows);edit.after_rows=deepcopy(edit.after_rows);edit.receipt=deepcopy(edit.receipt)
        key=next(iter(edit.after_rows['nodes']));before=edit.before_rows['nodes'][key];after=edit.after_rows['nodes'][key]
        if damage=='format':edit.receipt['recovery_row_format']='unknown'
        elif damage=='missing_revision':before.pop('revision');after.pop('revision')
        elif damage=='mismatched_fields':after.pop('x')
        elif damage=='unknown_field':before['made_up']=1;after['made_up']=2
        elif damage=='identity':after['id']='another-node'
        else:after['revision']+=1
        sign_draft_edit(edit)
        with pytest.raises(BpmnDomainError):verify_draft_edit(edit)
        await session.rollback()

async def test_compact_move_history_preview_restore_and_validation_preserve_geometry_and_colour(client,auth):
    project,board,imported,base_id,actor=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        positions={k:(n.x,n.y) for k,n in state.nodes_by_key.items()};node_id=state.nodes_by_key['Activity'].id
        saved=await moved(session,base,actor,imported['board_revision'])
        node=await session.get(CanvasNode,node_id);node.style={**node.style,'fill':'#345678'}
        version=await create_project_version(session,base.project_id,await session.get(User,actor),'Compact movement checkpoint');await session.commit();version_id=version.id
        canonical=await reconstruct_version_state(session,await session.get(ProjectVersion,version_id))
        visible=draft_view_state(canonical,project_id=base.project_id)
        assert canonical['sections']['canvas_nodes'][str(node_id)]['x']==positions['Activity'][0]
        assert visible['sections']['canvas_nodes'][str(node_id)]['x']==positions['Activity'][0]+80
        assert visible['sections']['canvas_nodes'][str(node_id)]['style']['fill']=='#345678'
        result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
    restored=await client.post(f"/api/v1/projects/{project['id']}/versions/{version_id}/restore",headers=auth,json={'confirmation':'RESTORE'})
    assert restored.status_code==200,restored.text
    async with SessionLocal() as session:
        latest=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.definition_id==UUID(imported['definition_id'])).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
        base=await session.get(BpmnDraftBase,latest.base_id);state=await load_draft_projection(session,base)
        assert all((n.x,n.y)==(positions[k][0]+80,positions[k][1]+60) for k,n in state.nodes_by_key.items())
        assert state.nodes_by_key['Activity'].style['fill']=='#345678'
        result=await materialize_draft_base(session,base=base,user_id=actor,expected_board_revision=(await session.get(Board,base.board_id)).revision);await session.commit();assert result['validated']
