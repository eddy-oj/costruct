"""A whole-process drag is one durable intent, including routes and labels."""
import math
from uuid import UUID
import pytest
from lxml import etree
from sqlalchemy import func,select
from app.database import SessionLocal
from app.models import Board,BpmnDefinition,BpmnDraftBase,CanvasEdge,CanvasNode,ProjectVersion
from app.bpmn.draft_journal import load_draft_projection,read_draft_chain
from app.bpmn.draft_service import save_draft_operations,materialize_draft_base
from app.bpmn.normative_authoring_contract import BpmnPublicTranslateDiAggregateV1,BpmnPublicEditElementV1,BpmnPublicMoveDiShapeV1
from app.bpmn.schemas import BpmnDomainError
from test_bpmn_draft_journal import prepared
from test_bpmn_normative_authoring_api import BASE_XML,_import_definition,_authority_page,_definition_path,_mutation_payload,_create_project_board

async def save(session,base,human,revision,operations):
    result=await save_draft_operations(session,base=base,user_id=human,client_request_id=__import__('uuid').uuid4().hex,
        expected_board_revision=revision,operations=operations);await session.commit();return result

def translate(key,dx=120.25,dy=80.5):return BpmnPublicTranslateDiAggregateV1(semantic_root_key=key,dx=dx,dy=dy)

async def test_complete_process_move_saves_beside_unfinished_title_and_preserves_routes_then_validates(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        before={key:(n.x,n.y,n.width,n.height) for key,n in state.nodes_by_key.items()}
        routes={key:(dict(e.source),dict(e.target),list(e.waypoints)) for key,e in state.edges_by_key.items()}
        root_key=state.process.payload['bpmn_semantic_key'];xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        versions=await session.scalar(select(func.count()).select_from(ProjectVersion))
        unfinished=await save(session,base,human,imported['board_revision'],[BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',name='',subtype='task')])
        moved=await save(session,base,human,unfinished['board_revision'],[translate(root_key)])
        assert moved['requires_validation'] and len(moved['changed_nodes'])==len(before)
        assert (await session.get(BpmnDefinition,base.definition_id)).canonical_xml==xml
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        for key,n in state.nodes_by_key.items():assert (n.x,n.y,n.width,n.height)==(before[key][0]+120.25,before[key][1]+80.5,*before[key][2:])
        for key,e in state.edges_by_key.items():
            for endpoint,old in ((e.source,routes[key][0]),(e.target,routes[key][1])):
                if 'x' in old:assert endpoint['x']==old['x']+120.25 and endpoint['y']==old['y']+80.5
            assert e.waypoints==[{**p,'x':p['x']+120.25,'y':p['y']+80.5} for p in routes[key][2]]
        corrected=await save(session,base,human,moved['board_revision'],[BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',name='Finished task',subtype='task')])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=corrected['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        for key in ('Start','Activity','End'):
            n=state.nodes_by_key[key];assert math.isclose(n.x,before[key][0]+120.25,abs_tol=1e-9) and math.isclose(n.y,before[key][1]+80.5,abs_tol=1e-9)
        assert state.nodes_by_key['Activity'].label['text']=='Finished task'
        assert await session.scalar(select(func.count()).select_from(ProjectVersion))==versions+1
        assert all(not e.pending for e in await read_draft_chain(session,base=base))

@pytest.mark.parametrize('protected',['locked_node','hidden_node','different_layer','locked_edge','hidden_edge'])
async def test_a_protected_descendant_blocks_the_complete_move_without_partial_changes(client,auth,protected):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);root_key=state.process.payload['bpmn_semantic_key']
        if protected.endswith('node') or protected=='different_layer':
            target=await session.get(CanvasNode,state.nodes_by_key['Activity'].id)
            if protected=='locked_node':target.locked=True
            elif protected=='hidden_node':target.hidden=True
            else:target.layer_index=target.layer_index+1
        else:
            target=await session.get(CanvasEdge,next(iter(state.edges_by_key.values())).id);target.style={**target.style,('locked' if protected=='locked_edge' else 'hidden'):True}
        await session.commit();before={k:(n.x,n.y) for k,n in state.nodes_by_key.items()}
        with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,
            client_request_id='protected-whole-process',expected_board_revision=imported['board_revision'],operations=[translate(root_key)])
        await session.rollback()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        assert {k:(n.x,n.y) for k,n in state.nodes_by_key.items()}==before
        assert (await session.get(Board,base.board_id)).revision==imported['board_revision']
        assert not await read_draft_chain(session,base=base)

async def test_wrong_root_and_out_of_range_move_cannot_partially_change_the_process(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth)
    for key,dx in [('Activity',50),('Process',10_000_000)]:
        async with SessionLocal() as session:
            base=await session.get(BpmnDraftBase,base_id)
            with pytest.raises(BpmnDomainError):await save_draft_operations(session,base=base,user_id=human,
                client_request_id=f'invalid-{dx}',expected_board_revision=imported['board_revision'],operations=[translate(key,dx,0)])
            await session.rollback()

async def test_canonical_fallback_supports_one_bounded_whole_process_translation(client,auth):
    project,board,imported=await _import_definition(client,auth)
    _,authority=await _authority_page(client,auth,project,board,imported)
    response=await client.post(f"{_definition_path(project,imported)}/normative/operations",headers=auth,
        json=_mutation_payload(board=board,imported=imported,authority=authority,operations=[{
            'kind':'translate_di_aggregate','semantic_root_key':'Process','dx':80,'dy':60}]))
    assert response.status_code==200,response.text


def coordinates(xml):
    root=etree.fromstring(xml.encode());result={}
    for diagram in root.findall('{http://www.omg.org/spec/BPMN/20100524/DI}BPMNDiagram'):
        values=[]
        for item in diagram.iter():
            if isinstance(item.tag,str) and etree.QName(item).localname in ('Bounds','waypoint'):
                values.append((float(item.get('x')),float(item.get('y'))))
        result[diagram.get('id')]=values
    return result

@pytest.mark.parametrize("idless",[False,True])
async def test_repeated_translations_keep_selected_external_labels_and_leave_other_diagram_unchanged(client,auth,idless):
    root=etree.fromstring(BASE_XML.encode());ns='http://www.omg.org/spec/BPMN/20100524/DI';dc='http://www.omg.org/spec/DD/20100524/DC'
    diagram=root.find('{'+ns+'}BPMNDiagram');diagram.set('id','SelectedDiagram')
    shape=root.find('.//{'+ns+'}BPMNShape');label=etree.SubElement(shape,'{'+ns+'}BPMNLabel');etree.SubElement(label,'{'+dc+'}Bounds',x='110',y='175',width='100',height='25')
    from copy import deepcopy
    other=deepcopy(diagram);other.set('id','OtherDiagram')
    for item in other.iter():
        if item is not other and item.get('id'):item.set('id','Other_'+item.get('id'))
    root.append(other)
    if idless:diagram.attrib.pop('id')
    xml=etree.tostring(root,encoding='unicode')
    # Explicit view selection belongs to the import helper; its default rejects
    # ambiguous views, so import one selected view through its preview token.
    project,board=await _create_project_board(client,auth)
    preview=await client.post(f"/api/v1/projects/{project['id']}/bpmn/import/preview",headers=auth,json={'xml':xml})
    assert preview.status_code==200,preview.text
    token=preview.json()['available_views'][0]['view_token']
    response=await client.post(f"/api/v1/projects/{project['id']}/bpmn/import/commit",headers=auth,json={
        'xml':xml,'selection':{'view_token':token},'destination':{'kind':'current_board','board_id':board['id'],'expected_board_revision':0},'target':{'kind':'new_process'}})
    assert response.status_code==201,response.text
    imported=response.json()
    from app.bpmn.draft_service import prepare_draft_base
    async with SessionLocal() as session:
        from app.models import Project
        human=(await session.get(Project,UUID(project['id']))).owner_id
        base=await prepare_draft_base(session,project_id=UUID(project['id']),definition_id=UUID(imported['definition_id']),board_id=UUID(board['id']),process_id=UUID(imported['process_id']),user_id=human)
        base_id=base.id;state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key'];before=coordinates((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        revision=imported['board_revision']
        if idless:
            changed=await save(session,base,human,revision,[BpmnPublicEditElementV1(semantic_node_key='Activity',node_type='bpmnTask',name='AI activity',subtype='task',agent_binding={'schema_version':3,'agent_classification':'deterministic'})])
            revision=changed['board_revision']
        first=await save(session,base,human,revision,[translate(key,160.25,80.5)])
        second=await save(session,base,human,first['board_revision'],[translate(key,-40.25,-20.5)])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=second['board_revision']);await session.commit();assert result['validated']
        after=coordinates((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)
        assert after['OtherDiagram']==before['OtherDiagram']
        selected_id=None if idless else 'SelectedDiagram'
        assert after[selected_id]==[(x+120,y+60) for x,y in before[selected_id]]


def test_diagram_translation_counts_its_descendants_against_graph_work_budget(monkeypatch):
    from app.bpmn import normative_operations as operations
    from app.bpmn.normative_codec import parse_bpmn_normative_document
    document=parse_bpmn_normative_document(BASE_XML)
    batch=operations.BpmnNormativeOperationBatchV1(expected_graph_sha256=operations.normative_authoring_graph_sha256(document),
        operations=[operations.BpmnTranslateDiSubtreeV1(diagram_occurrence_key=document.di_root_keys[0],dx=20,dy=30)])
    monkeypatch.setattr(operations,'MAX_NORMATIVE_BATCH_WORK_ITEMS',2)
    result=operations.apply_bpmn_normative_operations(document,batch)
    assert not result.applied and any(d.code=='normative_operation_batch_work_limit_exceeded' for d in result.diagnostics)

async def test_cumulative_valid_coordinates_are_not_limited_by_one_request_delta(client,auth):
    _p,_b,imported,base_id,human=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base)
        key=state.process.payload['bpmn_semantic_key'];minimum=min(n.x for n in state.nodes_by_key.values());assert minimum>0
        total=-10_000_000-minimum/2
        before=state.nodes_by_key['Activity'].x
        first=await save(session,base,human,imported['board_revision'],[translate(key,-5_000_000,0)])
        second=await save(session,base,human,first['board_revision'],[translate(key,total+5_000_000,0)])
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=second['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert math.isclose(state.nodes_by_key['Activity'].x,before+total,abs_tol=1e-8)

async def test_replaying_an_old_group_move_keeps_the_newer_position(client,auth,monkeypatch):
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key'];before=state.process.x
        operation=translate(key,100,50)
        first=await save_draft_operations(session,base=base,user_id=human,client_request_id='replay-group',expected_board_revision=imported['board_revision'],operations=[operation]);await session.commit()
        second=await save(session,base,human,first['board_revision'],[translate(key,40,20)])
        replay=await save_draft_operations(session,base=base,user_id=human,client_request_id='replay-group',expected_board_revision=imported['board_revision'],operations=[operation]);await session.commit()
        assert replay==first
        state=await load_draft_projection(session,base);assert state.process.x==before+140
        assert (await session.get(Board,base.board_id)).revision==second['board_revision']
        assert len(await read_draft_chain(session,base=base))==2

@pytest.mark.parametrize('permission,status',[('none',404),('view',403)])
async def test_group_replay_requires_current_access_to_every_moved_object(client,auth,permission,status):
    from app.models import Project,ContentAccessGrant
    from fastapi import HTTPException
    from test_bpmn_draft_access_bulk import policy
    p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);operation=translate(state.process.payload['bpmn_semantic_key'])
        saved=await save_draft_operations(session,base=base,user_id=human,client_request_id='restricted-group-replay',expected_board_revision=imported['board_revision'],operations=[operation]);await session.commit()
        owner=(await session.get(Project,UUID(p['id']))).owner_id
        restricted=await policy(session,base.project_id,'model_object',state.nodes_by_key['End'].model_object_id,owner)
        if permission!='none':session.add(ContentAccessGrant(policy_id=restricted.id,user_id=human,permission=permission))
        await session.commit()
        with pytest.raises(HTTPException) as failure:
            await save_draft_operations(session,base=base,user_id=human,client_request_id='restricted-group-replay',expected_board_revision=imported['board_revision'],operations=[operation])
        assert failure.value.status_code==status
        await session.rollback()
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id)
        assert (await session.get(Board,base.board_id)).revision==saved['board_revision']
        assert len(await read_draft_chain(session,base=base))==1

async def test_manual_bend_override_after_group_move_persists_in_final_xml(client,auth):
    from app.bpmn.normative_authoring_contract import BpmnPublicSetDiEdgeRouteV1
    _p,_b,imported,base_id,human=await prepared(client,auth)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key'];edge=next(iter(state.edges_by_key.values()));edge_key=edge.style['bpmn_semantic_key']
        source=edge.source;target=edge.target
        route=BpmnPublicSetDiEdgeRouteV1(semantic_edge_key=edge_key,source_side=source['port'],target_side=target['port'],
            source_offset=source['offset'],target_offset=target['offset'],waypoints=[{'x':source['x']+150,'y':source['y']+50}])
        saved=await save(session,base,human,imported['board_revision'],[translate(key,120,80),route])
        state=await load_draft_projection(session,base);wanted=state.edges_by_key[edge_key].waypoints;assert state.edges_by_key[edge_key].style['manualRoute']
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        assert state.edges_by_key[edge_key].waypoints==wanted and state.edges_by_key[edge_key].style['manualRoute']

async def test_canonical_fallback_also_respects_locked_connectors(client,auth):
    project,board,imported=await _import_definition(client,auth)
    async with SessionLocal() as session:
        edge=await session.scalar(select(CanvasEdge).where(CanvasEdge.board_id==UUID(board['id'])));edge.style={**edge.style,'locked':True};await session.commit()
    _,authority=await _authority_page(client,auth,project,board,imported)
    response=await client.post(f"{_definition_path(project,imported)}/normative/operations",headers=auth,
        json=_mutation_payload(board=board,imported=imported,authority=authority,operations=[{'kind':'translate_di_aggregate','semantic_root_key':'Process','dx':80,'dy':60}]))
    assert response.status_code==422,response.text
    assert response.json()['detail']['code']=='bpmn_element_protected'


@pytest.mark.parametrize('mode',['name','translation'])
async def test_participant_inner_bounds_do_not_absorb_the_outer_process_header(client,auth,mode):
    from test_bpmn_normative_authoring_api import BOUNDARY_LANE_XML
    _p,_b,imported,base_id,human=await prepared(client,auth,second_editor=True,xml=BOUNDARY_LANE_XML)
    async with SessionLocal() as session:
        base=await session.get(BpmnDraftBase,base_id);state=await load_draft_projection(session,base);key=state.process.payload['bpmn_semantic_key']
        before={k:(n.x,n.y,n.width,n.height) for k,n in state.nodes_by_key.items()}
        original_xml=(await session.get(BpmnDefinition,base.definition_id)).canonical_xml
        operations=([translate(key,80,60)] if mode=='translation' else [BpmnPublicEditElementV1(semantic_node_key=key,node_type='bpmnContainer',name='Renamed process without moving it',subtype='')])
        saved=await save(session,base,human,imported['board_revision'],operations)
        result=await materialize_draft_base(session,base=base,user_id=human,expected_board_revision=saved['board_revision']);await session.commit();assert result['validated']
        state=await load_draft_projection(session,await session.get(BpmnDraftBase,UUID(result['base_id'])))
        dx,dy=(80,60) if mode=='translation' else (0,0)
        for k,n in state.nodes_by_key.items():assert (n.x,n.y,n.width,n.height)==(before[k][0]+dx,before[k][1]+dy,*before[k][2:])
        if mode=='name':assert coordinates((await session.get(BpmnDefinition,base.definition_id)).canonical_xml)==coordinates(original_xml)
