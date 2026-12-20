"""Scoped node restoration and exact semantic/DI archive recovery."""
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import UUID
from sqlalchemy import select
from ..models import BpmnDraftBase,BpmnDraftEdit,CanvasNode,ModelObject,ProjectVersion
from .draft_journal import NODE_FIELDS,canonical_draft_json,canonical_draft_row,verify_draft_edit,read_draft_snapshot
from .draft_node_creation import MODEL_FIELDS,conflict,controlled_parent_ids
from .draft_recovery_batch import _own_verified_rows
from .canvas_query import CanvasReadRow
from .schemas import BpmnDomainError

RESTORED_FROM='bpmn_draft_restored_from'


async def restore_node(session,operation,*,base,state,node_keys,node_by_id,model_rows,before,after,geometry,recovery=None):
    identity=str(operation.client_node_id)
    if identity in node_by_id and after.get('nodes',{}).get(identity,node_by_id[identity]) is not None:
        raise conflict('This element is already visible in the process')
    target=(recovery.nodes.get(identity) if recovery is not None else
        await session.scalar(select(CanvasNode).where(CanvasNode.id==operation.client_node_id).with_for_update().execution_options(populate_existing=True)))
    if target is None or target.board_id!=base.board_id or target.deleted_at is None:
        raise conflict('This identity has no recoverable node in this board')
    if recovery is not None:deletion=recovery.deletions.get(('nodes',identity))
    else:
        deletion=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.project_id==base.project_id,
            BpmnDraftEdit.definition_id==base.definition_id,BpmnDraftEdit.board_id==base.board_id,BpmnDraftEdit.process_id==base.process_id,
            BpmnDraftEdit.before_rows['nodes'][identity]['id'].as_string()==identity,
            BpmnDraftEdit.after_rows['nodes'][identity].as_string().is_(None)).order_by(BpmnDraftEdit.board_revision.desc()).limit(1).with_for_update())
    if deletion is None:raise conflict('This element has no signed deletion in this process')
    if recovery is None:verify_draft_edit(deletion)
    original=deletion.before_rows.get('nodes',{}).get(identity)
    if original is None or identity not in deletion.after_rows.get('nodes',{}) or deletion.after_rows['nodes'][identity] is not None:
        raise conflict('The recovery record does not identify this deletion')
    expected={**original,'revision':original['revision']+(1 if deletion.pending else 2)}
    if canonical_draft_row(target,NODE_FIELDS)!=canonical_draft_json(expected):
        raise conflict('The deleted element changed outside its signed recovery history')
    row=_own_verified_rows(original);key=row['payload']['bpmn_semantic_key']
    if row['node_type'] in {'bpmnContainer','bpmnPool'} or row['source_model_object_id']:
        raise BpmnDomainError('bpmn_draft_operation_unsupported','This linked or structural element needs its specialised restoration path')
    parent=node_by_id.get(str(row['parent_node_id']))
    if parent is None or geometry(parent) is None:raise BpmnDomainError('bpmn_element_not_found','Restore the containing element before restoring this node')
    controlled_parent_ids(parent,state=state,geometry=geometry,nodes=node_keys,by_id=node_by_id)
    model_id=UUID(row['model_object_id']) if row['model_object_id'] else None
    if model_id:
        model=(recovery.models.get(model_id) if recovery is not None else
            await session.scalar(select(ModelObject).where(ModelObject.id==model_id).with_for_update().execution_options(populate_existing=True)))
        if model is None or model.project_id!=base.project_id:raise conflict('The original catalogue item is no longer in this project')
        value=json.loads(canonical_draft_row(model,MODEL_FIELDS))
        if model.deleted_at is not None:
            saved=deletion.before_rows.get('model_objects',{}).get(str(model_id))
            if saved is None or deletion.after_rows.get('model_objects',{}).get(str(model_id),'missing') is not None or canonical_draft_json(value)!=canonical_draft_json(saved):
                raise conflict('The deleted catalogue item changed outside its recovery history')
            before.setdefault('model_objects',{})[str(model_id)]=None;after.setdefault('model_objects',{})[str(model_id)]=value
        model_rows[model_id]=CanvasReadRow({**value,'id':model_id,'project_id':base.project_id})
    row['revision']=target.revision+1;row['payload'][RESTORED_FROM]=str(deletion.id)
    before.setdefault('nodes',{})[identity]=None;after.setdefault('nodes',{})[identity]=row
    node_keys[key]=CanvasReadRow({**row,'id':target.id,'model_object_id':model_id,'parent_node_id':parent.id})
    node_by_id[identity]=node_keys[key]


def serialize_node_fragments(archives,desired):
    from lxml import etree
    return {key:{'key':desired['nodes'][key]['payload']['bpmn_semantic_key'],
        'node_xml':etree.tostring(value['node'],encoding='unicode'),'shape_xml':etree.tostring(value['shape'],encoding='unicode'),
        'xml_id':value['node'].get('id'),'owner_xml_id':value['owner_xml_id'],'owner_lane_set_ordinal':value.get('owner_lane_set_ordinal'),'lane_references':value.get('lane_references',[]),'nested_semantic_xml_ids':value.get('nested_semantic_xml_ids',[]),'extras':[{'xml':etree.tostring(item['node'],encoding='unicode'),'owner_xml_id':item['owner_xml_id']} for item in value.get('extras',[])]} for key,value in archives.items()}


def decode_node_fragment(fragment,key):
    from .normative_codec import safe_bpmn_xml_root
    if fragment.get('key')!=key:raise conflict('The saved node fragment belongs to another identity')
    node=safe_bpmn_xml_root(fragment['node_xml']);shape=safe_bpmn_xml_root(fragment['shape_xml'])
    if node.get('id')!=fragment.get('xml_id') or not node.tag.startswith('{http://www.omg.org/spec/BPMN/20100524/MODEL}') or shape.tag!='{http://www.omg.org/spec/BPMN/20100524/DI}BPMNShape' or shape.get('bpmnElement','').split(':')[-1]!=node.get('id'):
        raise conflict('The saved node fragment has an invalid semantic/DI identity')
    return {'node':node,'shape':shape,'owner_xml_id':fragment['owner_xml_id'],'owner_lane_set_ordinal':fragment.get('owner_lane_set_ordinal'),'lane_references':fragment.get('lane_references',[]),'nested_semantic_xml_ids':fragment.get('nested_semantic_xml_ids',[]),
        'extras':[{'node':safe_bpmn_xml_root(item['xml']),'owner_xml_id':item['owner_xml_id']} for item in fragment.get('extras',[])]}


async def node_archives(session,*,base,desired,created_ids):
    from .draft_recovery_batch import verified_origin
    result={};snapshots={};trees={};verified_origins={};origin_targets={'nodes':set(created_ids)}
    async def snapshot(source):
        if source is None:raise conflict('The original node baseline is unavailable')
        if source.id not in snapshots:snapshots[source.id]=await read_draft_snapshot(session,source)
        return snapshots[source.id]
    current=await snapshot(base) if created_ids else {}
    for identity,row in desired['nodes'].items():
        if identity not in created_ids:continue
        key=row['payload']['bpmn_semantic_key'];embedded=current.get('recovery_node_fragments',{}).get(identity)
        if embedded:result[identity]=decode_node_fragment(embedded,key);continue
        value=desired.get('node_restore_sources',{}).get(identity,row['payload'].get(RESTORED_FROM))
        if not value:continue
        seen=set()
        while value:
            try:edit_id=UUID(value)
            except (ValueError,TypeError):raise conflict('The node recovery identity is invalid') from None
            if edit_id in seen:raise conflict('The node recovery sequence contains a cycle')
            seen.add(edit_id);edit=await verified_origin(session,base,edit_id,origin_targets,verified_origins)
            if edit is None or (edit.project_id,edit.definition_id,edit.board_id,edit.process_id)!=(base.project_id,base.definition_id,base.board_id,base.process_id):raise conflict('The node history belongs to another process')
            previous=edit.before_rows.get('nodes',{}).get(identity)
            if previous is None or edit.after_rows.get('nodes',{}).get(identity,'missing') is not None or previous['payload'].get('bpmn_semantic_key')!=key:raise conflict('The node history does not contain this deletion')
            source=await session.get(BpmnDraftBase,edit.base_id);saved=await snapshot(source)
            embedded=saved.get('recovery_node_fragments',{}).get(identity)
            if embedded:result[identity]=decode_node_fragment(embedded,key);break
            archive=saved.get('flow_recovery',{})
            if 'nodes' not in archive or (row['node_type']=='bpmnLane' and identity not in archive['nodes'] and key!='Node_'+UUID(identity).hex):
                from ..project_versions import reconstruct_version_state
                from .schemas import BpmnProcessDocument
                from . import agent_classification
                from .draft_flow_creation import flow_recovery_snapshot
                version=await session.get(ProjectVersion,source.validated_version_id) if source.validated_version_id else None
                if version is None or version.project_id!=base.project_id:raise conflict('The earlier node definition is unavailable')
                definition=(await reconstruct_version_state(session,version)).get('sections',{}).get('bpmn_definitions',{}).get(str(base.definition_id))
                if not definition:raise conflict('The earlier node definition is unavailable')
                normalize=getattr(agent_classification,'classification_only_semantic_document',lambda value:value)
                document=BpmnProcessDocument.model_validate(normalize(definition['semantic_document']))
                archive=flow_recovery_snapshot(SimpleNamespace(document=document,definition=SimpleNamespace(canonical_xml=definition['canonical_xml']),edges_by_key={},nodes_by_key={key:SimpleNamespace(id=value) for key,value in saved['node_keys'].items()}));saved['flow_recovery']=archive
            spec=archive['nodes'].get(identity)
            if spec:
                if spec['key']!=key:raise conflict('The original node semantic identity changed')
                from .normative_codec import safe_bpmn_xml_root
                if source.id not in trees:trees[source.id]=list(safe_bpmn_xml_root(archive['canonical_xml']).iter())
                items=trees[source.id];result[identity]={'node':deepcopy(items[spec['node_index']]),'shape':deepcopy(items[spec['shape_index']]),'owner_xml_id':spec['owner_xml_id'],'owner_lane_set_ordinal':spec.get('owner_lane_set_ordinal'),'lane_references':deepcopy(spec.get('lane_references',[])),
                    'extras':[{'node':deepcopy(items[item['index']]),'owner_xml_id':item['owner_xml_id']} for item in spec.get('extras',[])]}
                # Subprocess XML embeds its children and flows, but their own
                # signed restores determine which ones are brought back.
                bound_ids={items[value[field]].get('id') for section,field in [('nodes','node_index'),('flows','flow_index')]
                    for value in archive.get(section,{}).values()}
                result[identity]['nested_semantic_xml_ids']=[item.get('id') for item in items[spec['node_index']].iterdescendants()
                    if item.get('id') in bound_ids]
                break
            # A generic visual payload replacement may omit private metadata.
            # Follow the signed creation image, never an unsigned live pointer.
            prior=await session.scalar(select(BpmnDraftEdit).where(BpmnDraftEdit.base_id==source.id,
                BpmnDraftEdit.board_revision<edit.board_revision,
                BpmnDraftEdit.after_rows['nodes'][identity]['id'].as_string()==identity,
                BpmnDraftEdit.before_rows['nodes'][identity].as_string().is_(None)).order_by(BpmnDraftEdit.board_revision.desc()).limit(1))
            if prior is not None:
                verify_draft_edit(prior);value=prior.after_rows['nodes'][identity].get('payload',{}).get(RESTORED_FROM)
            else:value=previous['payload'].get(RESTORED_FROM)
            if not value and key!='Node_'+UUID(identity).hex:raise conflict('The exact original node XML is unavailable')
    return result


def materialize_restored_nodes(draft,state,root,element,only_ids=None):
    from lxml import etree
    MODEL='http://www.omg.org/spec/BPMN/20100524/MODEL';DI='http://www.omg.org/spec/BPMN/20100524/DI'
    result={};rows=draft.final_rows;by_native={identity:key for key,identity in rows['node_keys'].items()}
    by_id={item.get('id'):item for item in root.iter() if item.get('id')}
    pending={identity:key for key,identity in rows['node_keys'].items() if key not in state.nodes_by_key and identity in draft.archived_nodes and (only_ids is None or identity in only_ids)}
    while pending:
        advanced=False
        for identity,key in list(pending.items()):
            row=rows['nodes'][identity];parent_key=by_native.get(str(row['parent_node_id']))
            if str(row['parent_node_id']) in pending:continue
            archive=draft.archived_nodes[identity];native=deepcopy(archive['node']);shape=deepcopy(archive['shape'])
            nested=set(archive.get('nested_semantic_xml_ids',()))
            for child in list(native.iterdescendants()):
                if child.get('id') in nested and child.getparent() is not None:child.getparent().remove(child)
            if native.get('id') in by_id or (shape.get('id') and shape.get('id') in by_id):raise conflict('The restored node XML identity is already used')
            parent=rows['nodes'].get(str(row['parent_node_id']))
            if parent is None:raise conflict('The restored node parent is unavailable')
            if parent['node_type']=='bpmnContainer':owner=element('process',state.document.process.key)
            else:
                kind='lane' if parent['node_type']=='bpmnLane' else 'participant' if parent['node_type']=='bpmnPool' else 'node'
                owner=result.get((kind,parent_key))
                if owner is None:owner=element(kind,parent_key)
                if parent['node_type']=='bpmnPool':owner=by_id.get(owner.get('processRef'))
                while owner is not None and owner.tag not in {f'{{{MODEL}}}process',f'{{{MODEL}}}subProcess'}:owner=owner.getparent()
            if owner is None:raise conflict('The restored node needs an available semantic owner')
            for child in list(native):
                if child.tag in {f'{{{MODEL}}}incoming',f'{{{MODEL}}}outgoing'}:native.remove(child)
            # Missing original flows may be restored separately; only their
            # signed restoration reintroduces incoming/outgoing/default links.
            native.attrib.pop('default',None)
            for extra in archive.get('extras',[]):
                item=deepcopy(extra['node'])
                if item.get('id') not in by_id:
                    owner.append(item);by_id[item.get('id')]=item
            later={'textAnnotation','group','association','resourceRole','performer','humanPerformer','potentialOwner','correlationSubscription','supports'}
            at=next((index for index,child in enumerate(owner) if isinstance(child.tag,str) and etree.QName(child).namespace==MODEL and etree.QName(child).localname in later),len(owner))
            if row['node_type']=='bpmnLane':
                from .draft_lane_nodes import lane_set
                parent_lane=element('lane',parent_key) if parent['node_type']=='bpmnLane' else None
                partition=lane_set(parent_lane if parent_lane is not None else owner,key,
                    owner_xml_id=archive['owner_xml_id'],owner_lane_set_ordinal=archive.get('owner_lane_set_ordinal'))
                # Keep exact QName spelling for surviving references. A partial
                # Undo must not bring references to deleted children back.
                refs=native.findall(f'{{{MODEL}}}flowNodeRef')
                for reference in archive.get('lane_references',[]):
                    targets=reference['targets']
                    if targets and any(target not in rows['nodes'] for target in targets):
                        native.remove(refs[reference['ordinal']])
                partition.append(native)
            else:owner.insert(at,native)
            if row['node_type']=='bpmnGroup':
                # Deleting a group removed its own stage value. Recreate one
                # when the restored group no longer resolves to a value.
                from .group_categories import create_group_stage,group_category_value
                if group_category_value(native) is None:
                    stage=create_group_stage(native,str((row.get('payload') or {}).get('bpmn_category_value') or row['label'].get('text','')).strip())
                    by_id[stage.get('id')]=stage
            lane_id=(row.get('payload') or {}).get('bpmn_lane_id')
            if lane_id and row['node_type'] not in {'bpmnAnnotation','bpmnDataObject','bpmnGroup','bpmnLane'}:
                from .draft_lane_nodes import append_lane_reference
                lane=result.get(('lane',by_native[str(lane_id)]))
                if lane is None:lane=element('lane',by_native[str(lane_id)])
                append_lane_reference(lane,native.get('id'),identity,str(lane_id),draft)
            element('plane',state.document.process.key).append(shape)
            result[('lane' if row['node_type']=='bpmnLane' else 'node',key)]=native;result[('shape',key)]=shape
            for item in [*native.iter(),*shape.iter()]:
                if item.get('id'):by_id[item.get('id')]=item
            pending.pop(identity);advanced=True
        if not advanced:raise conflict('Restore the containing elements before restoring their children')
    return result


def recovered_edit_document(state,root,element):
    """Lift real restored XML for the existing conservative element editor."""
    from lxml import etree
    from .verified_xml import VerifiedNormativeXml
    from .normative_codec import normative_import_catalog
    from .standard_import import project_bpmn_normative_document
    xml=etree.tostring(root,encoding='UTF-8',xml_declaration=True).decode('utf-8')
    parsed=VerifiedNormativeXml.parse(xml,import_catalog=normative_import_catalog(state.document.normative_document))
    mapping=dict(zip(root.iter(),parsed.document.occurrences))
    process=element('process',state.document.process.key);diagram=element('plane',state.document.process.key).getparent()
    return project_bpmn_normative_document(parsed.document,selected_process_occurrence_key=mapping[process].key,
        selected_diagram_occurrence_key=mapping[diagram].key,verified_serialized_xml=xml).document


async def preserve_draft_appearance(session,draft):
    """Canonical writes keep later appearance/business edits outside the graph."""
    from .service import BPMN_CANONICAL_NODE_PAYLOAD_KEYS,BPMN_CANONICAL_EDGE_STYLE_KEYS
    from ..models import CanvasEdge
    for section,model in [('nodes',CanvasNode),('edges',CanvasEdge)]:
        for identity,wanted in draft.final_rows[section].items():
            if identity not in draft.touched[section]:continue
            target=await session.get(model,UUID(identity))
            if target is None or target.deleted_at is not None:continue
            if section=='nodes':
                target.style=deepcopy(wanted['style'])
                target.label={**deepcopy(wanted['label']),'text':target.label.get('text','')}
                target.payload={**{k:deepcopy(v) for k,v in wanted['payload'].items() if k not in BPMN_CANONICAL_NODE_PAYLOAD_KEYS},
                    **{k:v for k,v in target.payload.items() if k in BPMN_CANONICAL_NODE_PAYLOAD_KEYS}}
            else:
                target.style={**{k:deepcopy(v) for k,v in wanted['style'].items() if k not in BPMN_CANONICAL_EDGE_STYLE_KEYS},
                    **{k:v for k,v in target.style.items() if k in BPMN_CANONICAL_EDGE_STYLE_KEYS}}
    for identity,wanted in draft.final_rows['model_objects'].items():
        if identity not in draft.touched['model_objects']:continue
        target=await session.get(ModelObject,UUID(identity))
        if target is not None and target.deleted_at is None:
            target.metadata_values={**{k:deepcopy(v) for k,v in wanted['metadata_values'].items() if k not in BPMN_CANONICAL_NODE_PAYLOAD_KEYS},
                **{k:v for k,v in target.metadata_values.items() if k in BPMN_CANONICAL_NODE_PAYLOAD_KEYS}}


def finish_restored_edits(draft,document,root,element):
    from lxml import etree
    from .element_edit import edit_normative_element
    from .normative_authoring_contract import BpmnPublicEditElementV1
    MODEL='http://www.omg.org/spec/BPMN/20100524/MODEL'
    specs={node.key:node for node in document.nodes};lanes={lane.key:lane for lane in document.lanes}
    for key,identity in draft.final_rows['node_keys'].items():
        if identity not in draft.archived_nodes:continue
        # Existing canonical nodes were already edited by the ordinary path.
        row=draft.final_rows['nodes'][identity];spec=specs.get(key)
        if spec is None and row['node_type']!='bpmnLane':raise conflict('The restored node has no semantic projection')
        name=row['label'].get('text','').strip();kind=row['node_type'];payload=row['payload']
        if kind=='bpmnGroup':name=str(payload.get('bpmn_category_value') or name).strip()
        if not name and kind!='bpmnAnnotation':raise BpmnDomainError('bpmn_element_name_required','Enter a name for this BPMN element')
        if len(name)>200:raise BpmnDomainError('bpmn_element_name_too_long','BPMN names can contain at most 200 characters')
        if kind=='bpmnLane':
            from .element_edit import write_lane_actor_binding_xml
            from .schemas import BpmnLaneActorBindingV1
            lane=lanes.get(key)
            if lane is None:raise conflict('The restored lane has no semantic projection')
            xml=element('lane',key);xml.set('name',name);binding=payload.get('bpmn_actor_binding')
            write_lane_actor_binding_xml(root,xml.get('id'),BpmnLaneActorBindingV1.model_validate(binding) if binding is not None else None,lane.actor_binding)
            continue
        subtype=payload.get('bpmn_task_type') or 'task' if kind=='bpmnTask' else payload.get('bpmn_gateway_type') or 'exclusive' if kind=='bpmnGateway' else payload.get('bpmn_event_definition') or '' if kind.endswith('Event') else ''
        old=spec.task_type or 'task' if spec.node_type=='bpmnTask' else spec.gateway_type or 'exclusive' if spec.node_type=='bpmnGateway' else spec.event_definition or '' if spec.node_type.endswith('Event') else ''
        subtype='' if subtype=='none' else subtype;old='' if old=='none' else old
        binding=payload.get('bpmn_agent_activity_binding');original=spec.agent_binding.model_dump(mode='json') if spec.agent_binding else None
        if kind==spec.node_type and subtype==old and binding==original:
            xml=element('node',key)
            if kind=='bpmnAnnotation':
                text=xml.find(f'{{{MODEL}}}text')
                if text is None:text=etree.SubElement(xml,f'{{{MODEL}}}text')
                text.text=name
            elif kind=='bpmnGroup':
                from .group_categories import set_group_stage_name
                set_group_stage_name(xml,name)
            else:xml.set('name',name)
        else:
            kwargs={'agent_binding':binding} if binding!=original else {}
            edit_normative_element(document,BpmnPublicEditElementV1(semantic_node_key=key,node_type=kind,name=name,subtype=subtype,**kwargs),_root=root)
