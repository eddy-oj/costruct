"""Bulk recovery retains exact data and identity checks with bounded scans."""
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID,uuid4
import math,random,struct
import pytest
from app.database import SessionLocal
from app.models import BpmnDraftBase
from app.bpmn.canvas_query import CanvasReadRow
from app.bpmn.draft_journal import load_draft_projection,canonical_draft_json
from app.bpmn.draft_operations import compile_draft_operations
from app.bpmn.draft_flow_creation import FlowCreationIndex
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_flow_creation_drafts import creation,restore_operation
from test_bpmn_partial_geometry_drafts import save
from test_bpmn_flow_deletion_drafts import remove


async def test_many_new_connectors_visit_existing_identities_once_and_keep_append_order(client,auth):
    _p,_b,_imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        # This standard fixture has Activity/Event rather than A/C.
        keys=[key for key,row in state.nodes_by_key.items() if row.node_type not in {'bpmnContainer','bpmnPool','bpmnLane'}]
        source,target=keys[:2];reads=Counter();original=dict(state.edges_by_key)
        class ObservedEdge(CanvasReadRow):
            def __getattr__(self,name):
                if name=='id':reads[str(self['id'])]+=1
                return super().__getattr__(name)
        state.edges_by_key={key:ObservedEdge(row) for key,row in original.items()}
        start=max((row.sort_order for row in original.values()),default=-1)+1
        operations=[creation().model_copy(update={'source_node_key':source,'target_node_key':target}) for _ in range(200)]
        _before,after=await compile_draft_operations(session,base=base,operations=operations,_verified_native_state=state,_actor_id=human)
        assert sum(reads.values())<=len(original)*2
        assert [after['edges'][str(op.client_edge_id)]['sort_order'] for op in operations]==list(range(start,start+200))
        # Duplicate identities within the growing batch remain rejected.
        with pytest.raises(BpmnDomainError,match='identity is already visible'):
            await compile_draft_operations(session,base=base,operations=[operations[0],operations[0]],_verified_native_state=state,_actor_id=human)


async def test_restored_highest_connector_keeps_its_order_and_new_connector_follows_it(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicCreateFlowV1
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        key,old=max(state.edges_by_key.items(),key=lambda item:item[1].sort_order)
        by_id={row.id:key for key,row in state.nodes_by_key.items()}
        restore=BpmnPublicCreateFlowV1(client_edge_id=old.id,flow_kind=old.style['bpmnFlowKind'],source_node_key=by_id[old.source_node_id],target_node_key=by_id[old.target_node_id],source_side=old.source['port'],source_offset=old.source.get('offset',.5),target_side=old.target['port'],target_offset=old.target.get('offset',.5),label=old.label)
        removed=await save(session,base,human,imported['board_revision'],[remove(key)])
        added=restore.model_copy(update={'client_edge_id':uuid4(),'label':'New connector'})
        receipt=await save(session,base,human,removed['board_revision'],[restore,added])
        rows={row['id']:row for row in receipt['changed_edges']}
        assert rows[str(old.id)]['sort_order']==old.sort_order
        assert rows[str(added.client_edge_id)]['sort_order']==old.sort_order+1


def test_negative_append_order_is_preserved_for_existing_and_restored_connectors():
    index=FlowCreationIndex({'a':SimpleNamespace(id=uuid4(),sort_order=-9)})
    assert index.next_sort_order==-8
    index.record(str(uuid4()),-5);assert index.next_sort_order==-4
    empty=FlowCreationIndex({});assert empty.next_sort_order==0
    empty.record(str(uuid4()),-3);assert empty.next_sort_order==-2


def float_values():
    randomizer=random.Random(104);values=[1,1.0,-0.0,0.0,True,None,'é\n→',2**63,2**64-1,5e-324,1.7976931348623157e308]
    while len(values)<1000:
        value=struct.unpack('!d',randomizer.getrandbits(64).to_bytes(8,'big'))[0]
        if math.isfinite(value):values.append(value)
    return values


@pytest.mark.parametrize('values',[float_values(),[2**256,-2**256,1.0,-0.0]])
def test_verified_projection_copy_preserves_exact_signed_numbers_and_owns_nested_data(monkeypatch,values):
    from app.bpmn import draft_recovery_batch as recovery
    source={'nodes':{'node':{'id':'node','model_object_id':'model','payload':{'numbers':values}},
        'unrequested':{'id':'unrequested','payload':{'sibling':'must verify full origin'}}},
        'model_objects':{'model':{'id':'model','metadata_values':{'nested':[{'label':'original'}]}}}}
    after={'nodes':{'node':None},'model_objects':{'model':None}}
    edit=SimpleNamespace(id=uuid4(),base_id=uuid4(),project_id=uuid4(),definition_id=uuid4(),board_id=uuid4(),process_id=uuid4(),pending=True,board_revision=2,before_rows=deepcopy(source),after_rows=deepcopy(after))
    checked=[]
    def verify(value):
        assert value.before_rows['nodes']['unrequested']['payload']['sibling']=='must verify full origin'
        checked.append(value.id)
    monkeypatch.setattr(recovery,'verify_draft_edit',verify)
    original_copy=recovery._own_verified_rows
    def own(rows):
        assert checked==[edit.id]
        return original_copy(rows)
    monkeypatch.setattr(recovery,'_own_verified_rows',own)
    snapshot=recovery.verified_snapshot(edit,[('nodes','node')])
    expected={'nodes':{'node':source['nodes']['node']},'model_objects':source['model_objects']}
    assert canonical_draft_json(snapshot.before_rows)==canonical_draft_json(expected)
    edit.before_rows['nodes']['node']['payload']['numbers'].append('later edit')
    edit.before_rows['model_objects']['model']['metadata_values']['nested'][0]['label']='later edit'
    assert canonical_draft_json(snapshot.before_rows)==canonical_draft_json(expected)
    with pytest.raises(TypeError):snapshot.before_rows['nodes']['node']['payload']['numbers'].append('changed proof')


@pytest.mark.parametrize('kind',['nodes','edges','restore-group'])
async def test_bulk_write_values_never_alias_signed_journal_or_receipt(kind,client,auth):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from app.models import CanvasNode,CanvasEdge,ModelObject,BpmnDraftEdit
    from app.bpmn.draft_journal import verify_draft_edit
    from app.bpmn.draft_service import save_draft_operations
    from test_bpmn_node_creation_drafts import creation as create_node
    from test_bpmn_subprocess_geometry_drafts import subprocess_xml
    from test_bpmn_subprocess_lifecycle_drafts import remove as remove_group,restore_operations
    scope={'xml':subprocess_xml()} if kind=='restore-group' else {}
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,**scope)
    held={}
    def capture(session,context,instances):
        for row in session.new|session.dirty:
            if isinstance(row,(CanvasNode,CanvasEdge,ModelObject,BpmnDraftEdit)):held[id(row)]=row
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        keys=[key for key,row in state.nodes_by_key.items() if row.node_type not in {'bpmnContainer','bpmnPool','bpmnLane'}]
        original_edit=None;revision=imported['board_revision']
        if kind=='restore-group':
            operations=restore_operations(state)
            removed=await save(session,base,human,revision,[remove_group()])
            original_edit=await session.get(BpmnDraftEdit,UUID(removed['draft_id']))
            revision=removed['board_revision']
        else:
            operations=([create_node(),create_node()] if kind=='nodes' else
                [creation().model_copy(update={'source_node_key':keys[0],'target_node_key':keys[1]}) for _ in range(2)])
        event.listen(Session,'before_flush',capture)
        try:
            receipt=await save_draft_operations(session,base=base,user_id=human,client_request_id='owned-bulk-write',expected_board_revision=revision,operations=operations)
            await session.commit()
        finally:event.remove(Session,'before_flush',capture)
        edit=next(row for row in held.values() if isinstance(row,BpmnDraftEdit) and str(row.id)==receipt['draft_id'])
        before=canonical_draft_json({'before':edit.before_rows,'after':edit.after_rows,'receipt':edit.receipt})
        candidates=[row for row in held.values() if isinstance(row,(CanvasNode,CanvasEdge,ModelObject))]
        assert len(candidates)>=2
        # Strong references capture the actual ORM objects used during writing,
        # rather than independently decoded values fetched after commit.
        for row in candidates:
            if isinstance(row,ModelObject):row.metadata_values['later_owner_edit']=True
            elif isinstance(row,CanvasNode):row.payload['later_owner_edit']=True;row.label['text']='Later edit'
            else:row.style['later_owner_edit']=True
        verify_draft_edit(edit)
        if original_edit is not None:verify_draft_edit(original_edit)
        assert canonical_draft_json({'before':edit.before_rows,'after':edit.after_rows,'receipt':edit.receipt})==before
        assert canonical_draft_json(receipt)==canonical_draft_json(edit.receipt)
