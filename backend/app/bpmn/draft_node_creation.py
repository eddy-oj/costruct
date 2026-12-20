"""Typed native node creation. XML and full model validation wait for Validate."""
from copy import deepcopy
from uuid import UUID,uuid5,NAMESPACE_URL
from sqlalchemy import select
from ..models import CanvasNode,ModelObject
from .canvas_query import CanvasReadRow
from .draft_journal import NODE_FIELDS,canonical_draft_json,canonical_draft_row
from .schemas import BpmnDomainError

MODEL_FIELDS=('id','project_id','object_type','name','metadata_values')


def catalogue_id(node_id):
    return uuid5(NAMESPACE_URL,'bpmn-draft-node-catalogue:'+str(node_id))


def node_key(node_id):return 'Node_'+UUID(str(node_id)).hex


def conflict(message):return BpmnDomainError('bpmn_node_client_identity_conflict',message)


def controlled_parent_ids(parent,*,state,geometry,nodes=None,by_id=None):
    if by_id is None:
        by_id={str(row.id):row for row in (nodes if nodes is not None else state.nodes_by_key).values()};by_id[str(state.process.id)]=state.process
    current=parent;seen=set();objects=set()
    while current is not None and str(current.id) not in seen:
        seen.add(str(current.id))
        if current.locked or current.hidden:
            raise BpmnDomainError('bpmn_element_protected','Unlock and show the destination and its containers before adding an element')
        if current.model_object_id:objects.add(UUID(str(current.model_object_id)))
        row=geometry(current);current=by_id.get(str(row.get('parent_node_id')))
    return objects



class NodeCreationBatch:
    """One compiler's identity, order and parent-access planning inputs.

    Existing identity sets are freshly queried, never shared between requests.
    Parent checks are memoized only while compiling; the writer independently
    resolves current access for the complete target set before changing rows.
    """
    def __init__(self, nodes, existing_nodes, existing_models, names):
        self.existing_nodes=frozenset(existing_nodes)
        self.existing_models=frozenset(existing_models)
        self.names=names
        self.maximum_sort_order=max((row.sort_order for row in nodes.values()),default=-1)
        self.checked_live_parents=set()
        self.checked_deleted_parents=set()

    @property
    def next_sort_order(self):
        return self.maximum_sort_order+1

    def record_order(self, order):
        self.maximum_sort_order=max(self.maximum_sort_order,order)


async def prepare_node_creation_batch(session, *, operations, nodes, names):
    identities={op.client_node_id for op in operations if op.kind=='create_node'}
    models={catalogue_id(identity) for identity in identities}
    existing_nodes=await session.scalars(select(CanvasNode.id).where(CanvasNode.id.in_(identities)).order_by(CanvasNode.id).with_for_update())
    existing_models=await session.scalars(select(ModelObject.id).where(ModelObject.id.in_(models)).order_by(ModelObject.id).with_for_update())
    return NodeCreationBatch(nodes,existing_nodes,existing_models,names)


async def create_node(session,operation,*,base,state,node_keys,node_by_id,model_rows,before,after,geometry,actor_id,new_model_ids=frozenset(),_batch=None):
    from ..content_access_bulk import require_model_object_edit_permissions
    from ..model_objects import unique_model_object_name
    from .service import _node_style,_node_label,_semantic_payload,BPMN_OPERATIONAL_PROFILE_ID
    from .service import BPMN_CANONICAL_NODE_PAYLOAD_KEYS
    supported={'bpmn_kind','bpmn_semantic_key','bpmn_process_container_id','bpmn_profile','bpmn_lane_id','bpmn_task_type','bpmn_gateway_type','bpmn_event_definition','bpmn_category_value'}
    if (set(operation.payload)&BPMN_CANONICAL_NODE_PAYLOAD_KEYS)-supported:
        raise BpmnDomainError('bpmn_draft_operation_unsupported','These new element settings need their dedicated draft compiler')
    annotations={key:value for key,value in operation.payload.items() if key not in BPMN_CANONICAL_NODE_PAYLOAD_KEYS}
    node_id=operation.client_node_id;model_id=catalogue_id(node_id);key=node_key(node_id)
    if key in node_keys or str(node_id) in node_by_id or str(model_id) in after.get('model_objects',{}):
        raise conflict('This node identity is already used in this draft')
    if _batch is None:
        existing=await session.scalar(select(CanvasNode.id).where(CanvasNode.id==node_id).with_for_update())
        existing_model=await session.scalar(select(ModelObject.id).where(ModelObject.id==model_id).with_for_update())
    else:
        existing=node_id if node_id in _batch.existing_nodes else None
        existing_model=model_id if model_id in _batch.existing_models else None
    if existing is not None or existing_model is not None:
        raise conflict('This node identity belongs to an existing or deleted item')
    parent=state.process if operation.parent_node_key is None else node_keys.get(operation.parent_node_key)
    if parent is None or parent.node_type not in {'bpmnContainer','bpmnLane','bpmnPool','bpmnSubProcess'}:
        raise BpmnDomainError('bpmn_target_container_not_found','Choose a container in this process for the new element')
    parent_ids=controlled_parent_ids(parent,state=state,geometry=geometry,nodes=node_keys,by_id=node_by_id)-set(new_model_ids)
    restored_ids={identity for identity in parent_ids if before.get('model_objects',{}).get(str(identity),'existing') is None
        and after.get('model_objects',{}).get(str(identity)) is not None}
    live_parents=parent_ids-restored_ids
    unchecked_live=live_parents if _batch is None else live_parents-_batch.checked_live_parents
    unchecked_deleted=restored_ids if _batch is None else restored_ids-_batch.checked_deleted_parents
    await require_model_object_edit_permissions(session,base.project_id,actor_id,unchecked_live)
    await require_model_object_edit_permissions(session,base.project_id,actor_id,unchecked_deleted,include_deleted=True)
    if _batch is not None:
        _batch.checked_live_parents.update(live_parents)
        _batch.checked_deleted_parents.update(restored_ids)
    parent_row=geometry(parent);is_lane=operation.node_type=='bpmnLane'
    lane_id=parent.id if parent.node_type=='bpmnLane' and not is_lane else None
    extra={}
    # Nested lanes inherit semantic scope through their ancestors. A lane is a
    # partition, never a flow node or a member of its parent lane.
    cursor=parent;seen=set();subprocess_key=None
    while cursor is not None and str(cursor.id) not in seen:
        seen.add(str(cursor.id));current=geometry(cursor)
        if cursor.node_type=='bpmnSubProcess':
            subprocess_key=(current.get('payload') or {}).get('bpmn_semantic_key');break
        cursor=node_by_id.get(str(current.get('parent_node_id')))
    if is_lane:
        extra.update(bpmn_role=None,bpmn_actor_binding=None,bpmn_lane_inferred=False,
            bpmn_parent_lane_key=(parent_row['payload'] or {})['bpmn_semantic_key'] if parent.node_type=='bpmnLane' else None,
            bpmn_owner_subprocess_key=subprocess_key if parent.node_type=='bpmnSubProcess' else None)
    elif subprocess_key:extra['bpmn_parent_subprocess_key']=subprocess_key
    subtype=operation.subtype
    if operation.node_type=='bpmnTask':extra['bpmn_task_type']=subtype or 'task'
    elif operation.node_type=='bpmnGateway':extra['bpmn_gateway_type']=subtype or 'exclusive'
    elif operation.node_type.endswith('Event'):extra['bpmn_event_definition']='' if subtype=='none' else subtype
    elif subtype:raise BpmnDomainError('bpmn_element_subtype_invalid','This element type has no subtype')
    if operation.node_type=='bpmnGroup':
        # A group is drawn over lanes; it belongs to its process, never a lane.
        if parent.node_type=='bpmnLane':
            raise BpmnDomainError('bpmn_group_parent_invalid','Place a group on its process or pool, not inside one lane')
        if operation.name.strip():extra['bpmn_category_value']=operation.name.strip()
    metadata={'bpmn_semantic_key':key,'bpmn_profile':BPMN_OPERATIONAL_PROFILE_ID,**extra}
    name=operation.name.strip();candidate=name;number=0
    planned={row['name'].casefold() for row in after.get('model_objects',{}).values() if row is not None and row['object_type']==operation.node_type}
    while True:
        allocated=(_batch.names.available(operation.node_type,candidate) if _batch is not None else
            await unique_model_object_name(session,project_id=base.project_id,object_type=operation.node_type,name=candidate))
        if allocated.casefold() not in planned:break
        number+=1;suffix=f' ({number})';candidate=(name or operation.node_type)[:300-len(suffix)]+suffix
    model=dict(id=str(model_id),project_id=str(base.project_id),object_type=operation.node_type,name=allocated,metadata_values=metadata)
    row=dict(id=str(node_id),model_object_id=str(model_id),source_model_object_id=None,board_id=str(base.board_id),
        node_type=operation.node_type,x=operation.x,y=operation.y,width=operation.width,height=operation.height,
        style={**_node_style(operation.node_type),**operation.style},label=_node_label(operation.node_type,name,operation.label_style),layer_index=parent.layer_index,lift=0,
        parent_node_id=str(parent.id),locked=False,hidden=False,payload=_semantic_payload(key=key,node_type=operation.node_type,
        process_id=base.process_id,lane_id=lane_id,existing=annotations,extra=extra),sort_order=(_batch.next_sort_order if _batch is not None else max((item.sort_order for item in node_keys.values()),default=-1)+1),revision=1)
    for section,identity,value in [('nodes',str(node_id),row),('model_objects',str(model_id),model)]:
        before.setdefault(section,{})[identity]=None;after.setdefault(section,{})[identity]=value
    node_keys[key]=CanvasReadRow({**row,'id':node_id,'model_object_id':model_id,'parent_node_id':parent.id})
    node_by_id[str(node_id)]=node_keys[key];model_rows[model_id]=CanvasReadRow({**model,'id':model_id,'project_id':base.project_id})
    if _batch is not None:_batch.record_order(row['sort_order'])


async def write_created_row(session,*,section,key,replacement,fields,base,created_ids,wanted_nodes,loaded_targets,history_replay=False,existing_model_ids=(),_transfer_owned_values=False):
    """Only a typed compiler or private signed history capability reaches here."""
    from sqlalchemy.types import Uuid
    if (key not in created_ids.get(section,set()) or replacement is None or set(replacement)!=set(fields)
        or replacement['id']!=key):raise conflict('The new node changed its scoped identity or field contract')
    model=CanvasNode if section=='nodes' else ModelObject
    scope='board_id' if section=='nodes' else 'project_id'
    if replacement[scope]!=str(getattr(base,scope)):raise conflict('The new item belongs to another scope')
    if section=='nodes':
        if (replacement['locked'] or replacement['hidden'] or replacement['source_model_object_id'] is not None
            or str(replacement['parent_node_id']) not in wanted_nodes
            or (replacement['model_object_id'] and replacement['model_object_id'] not in created_ids.get('model_objects',set())|set(existing_model_ids))):
            raise conflict('The new node has invalid controls, ownership or catalogue identity')
    target=loaded_targets.get(section,{}).get(key)
    if section not in loaded_targets:target=await session.get(model,UUID(key))
    if target is not None:
        if str(getattr(target,scope))!=replacement[scope]:
            raise conflict('The new item identity belongs to another scope')
        if target.deleted_at is None:
            if (not history_replay or section!='model_objects'
                or canonical_draft_row(target,fields)!=canonical_draft_json(replacement)):
                raise conflict('The new item identity is already used by a different saved row')
        if section=='nodes' and ((target.payload or {}).get('bpmn_semantic_key')!=replacement['payload'].get('bpmn_semantic_key') or (str(target.model_object_id) if target.model_object_id else None)!=replacement['model_object_id']):
            raise conflict('The saved node identity belongs to another item')
    else:target=model(id=UUID(key));session.add(target)
    for field,value in replacement.items():
        if value is not None and isinstance(model.__table__.c[field].type,Uuid):value=UUID(str(value))
        setattr(target,field,value if _transfer_owned_values else deepcopy(value))
    target.deleted_at=None


def materialize_created_nodes(draft,state,root,element,only_ids=None):
    """Build only new semantic/DI elements from the final signed native rows."""
    import hashlib,json
    from lxml import etree
    from .element_edit import _TASK_TAGS,_GATEWAY_TAGS,_ELEMENT_TAGS,_EVENT_DEFINITIONS
    from .xml_codec import COSTRUCT_NS as EXTENSION_NS
    MODEL='http://www.omg.org/spec/BPMN/20100524/MODEL';DI='http://www.omg.org/spec/BPMN/20100524/DI';DC='http://www.omg.org/spec/DD/20100524/DC'
    result={};rows=draft.final_rows
    pending={key:rows['nodes'][identity] for key,identity in rows['node_keys'].items() if key not in state.nodes_by_key and identity not in draft.archived_nodes and (only_ids is None or identity in only_ids)}
    if not pending:return result
    by_native={identity:key for key,identity in rows['node_keys'].items()}
    used={item.get('id') for item in root.iter() if item.get('id')}
    while pending:
        advanced=False
        for key,row in list(pending.items()):
            if key!=node_key(row['id']):raise conflict('The new node semantic identity changed')
            parent_key=by_native.get(str(row['parent_node_id']))
            if parent_key in pending:continue
            parent_row=rows['nodes'].get(str(row['parent_node_id']))
            if parent_row is None:raise conflict('The new node parent is missing')
            parent_kind=parent_row['node_type']
            if parent_kind=='bpmnContainer':owner=element('process',state.document.process.key)
            elif parent_kind=='bpmnSubProcess':
                owner=result.get(('node',parent_key))
                if owner is None:owner=element('node',parent_key)
            elif parent_kind=='bpmnLane':
                lane=result.get(('lane',parent_key))
                if lane is None:lane=element('lane',parent_key)
                owner=lane
                while owner is not None and owner.tag not in {f'{{{MODEL}}}process',f'{{{MODEL}}}subProcess'}:owner=owner.getparent()
            elif parent_kind=='bpmnPool':
                participant=element('participant',parent_key);owner=next((item for item in root.iter() if item.get('id')==participant.get('processRef')),None)
            else:owner=None
            if owner is None:raise BpmnDomainError('bpmn_element_conversion_invalid','The new element needs a process or subprocess owner')
            kind=row['node_type'];payload=row['payload'];name=row['label'].get('text','').strip()
            if kind=='bpmnGroup':name=str(payload.get('bpmn_category_value') or name).strip()
            if not name and kind!='bpmnAnnotation':raise BpmnDomainError('bpmn_element_name_required','Enter a name for this BPMN element')
            if len(name)>200:raise BpmnDomainError('bpmn_element_name_too_long','BPMN names can contain at most 200 characters')
            if kind=='bpmnTask':
                tag=payload.get('bpmn_task_type') or 'task'
                if tag not in _TASK_TAGS:raise BpmnDomainError('bpmn_task_type_invalid','Choose a supported BPMN task type')
            elif kind=='bpmnGateway':
                tag=_GATEWAY_TAGS.get(payload.get('bpmn_gateway_type') or 'exclusive')
                if tag is None:raise BpmnDomainError('bpmn_gateway_type_invalid','Choose a supported BPMN gateway type')
            elif kind=='bpmnLane':tag='lane'
            elif kind=='bpmnGroup':tag='group'
            else:tag=_ELEMENT_TAGS.get(kind)
            if tag is None:raise BpmnDomainError('bpmn_element_conversion_invalid','This new element needs its specialised XML creation path')
            shape_id='Shape_'+UUID(row['id']).hex
            if key in used or shape_id in used:raise conflict('The new node XML identity is already used')
            native=etree.Element(f'{{{MODEL}}}{tag}',id=key)
            if kind=='bpmnAnnotation':etree.SubElement(native,f'{{{MODEL}}}text').text=name
            elif kind!='bpmnGroup':native.set('name',name)
            subtype=payload.get('bpmn_event_definition')
            if kind.endswith('Event') and subtype not in (None,'','none'):
                event_tag=_EVENT_DEFINITIONS.get(subtype)
                if event_tag is None:raise BpmnDomainError('bpmn_event_definition_invalid','Choose a supported event definition')
                etree.SubElement(native,f'{{{MODEL}}}{event_tag}',id=key+'_definition')
            binding=payload.get('bpmn_agent_activity_binding')
            if binding is not None:
                if kind not in {'bpmnTask','bpmnSubProcess','bpmnCallActivity'}:raise BpmnDomainError('bpmn_agent_activity_binding_invalid','AI participation belongs to a task or subprocess')
                encoded=json.dumps(binding,sort_keys=True,separators=(',',':'),ensure_ascii=False)
                extension=etree.Element(f'{{{MODEL}}}extensionElements');native.insert(0,extension)
                etree.SubElement(extension,f'{{{EXTENSION_NS}}}agentActivityBinding',encoding='canonical-json',schemaVersion=str(binding['schema_version']),sha256=hashlib.sha256(encoded.encode()).hexdigest()).text=encoded
            later={'textAnnotation','group','association','resourceRole','performer','humanPerformer','potentialOwner','correlationSubscription','supports'}
            at=next((index for index,child in enumerate(owner) if isinstance(child.tag,str) and etree.QName(child).namespace==MODEL and etree.QName(child).localname in later),len(owner))
            if kind=='bpmnDataObject':
                backing='Data_'+UUID(row['id']).hex
                if backing in used:raise conflict('The new data definition identity is already used')
                owner.insert(at,etree.Element(f'{{{MODEL}}}dataObject',id=backing,name=name));at+=1;used.add(backing);native.set('dataObjectRef',backing)
            if kind=='bpmnLane':
                from .draft_lane_nodes import lane_set
                parent_lane=result.get(('lane',parent_key)) if parent_kind=='bpmnLane' else None
                if parent_kind=='bpmnLane' and parent_lane is None:parent_lane=element('lane',parent_key)
                lane_set(parent_lane if parent_lane is not None else owner,key).append(native)
            else:owner.insert(at,native)
            if kind=='bpmnGroup':
                # Groups have no name attribute; the stage name is one value
                # in the shared definitions-level category.
                from .group_categories import create_group_stage
                used.add(create_group_stage(native,name).get('id'))
            if kind=='bpmnLane' and payload.get('bpmn_actor_binding') is not None:
                from .schemas import BpmnLaneActorBindingV1
                from .element_edit import write_lane_actor_binding_xml
                write_lane_actor_binding_xml(root,key,BpmnLaneActorBindingV1.model_validate(payload['bpmn_actor_binding']))
            if parent_kind=='bpmnLane' and kind not in {'bpmnDataObject','bpmnAnnotation','bpmnGroup','bpmnLane'}:
                lane=result.get(('lane',parent_key))
                if lane is None:lane=element('lane',parent_key)
                reference=etree.Element(f'{{{MODEL}}}flowNodeRef');reference.text=key
                children=lane.find(f'{{{MODEL}}}childLaneSet');lane.insert(lane.index(children) if children is not None else len(lane),reference)
            shape=etree.Element(f'{{{DI}}}BPMNShape',id=shape_id,bpmnElement=key)
            if kind=='bpmnSubProcess':shape.set('isExpanded','true')
            etree.SubElement(shape,f'{{{DC}}}Bounds',**{field:str(row[field]) for field in ('x','y','width','height')})
            element('plane',state.document.process.key).append(shape)
            result[('lane' if kind=='bpmnLane' else 'node',key)]=native;result[('shape',key)]=shape;used.update((key,shape_id));pending.pop(key);advanced=True
        if not advanced:raise conflict('The new elements have a circular or unavailable parent')
    return result


async def revive_created_nodes(session,*,state,rows,project_id,board_id,recoverable_node_ids=frozenset()):
    """Reuse only rows reversed inside this canonical validation transaction."""
    from sqlalchemy.types import Uuid
    for key,wanted in rows.get('live_catalogue_rows',{}).items():
        item=await session.get(ModelObject,UUID(key))
        if item is None or item.project_id!=project_id:raise conflict('A shared catalogue item lost its owning project')
        for field,value in wanted.items():
            if value is not None and isinstance(item.__table__.c[field].type,Uuid):value=UUID(str(value))
            setattr(item,field,deepcopy(value))
        item.deleted_at=None
    ids={identity:key for key,identity in rows['node_keys'].items() if key not in state.nodes_by_key}
    for identity,key in ids.items():
        desired=rows['nodes'][identity];model_id=UUID(desired['model_object_id']) if desired['model_object_id'] else None
        node=await session.get(CanvasNode,UUID(identity));catalogue=await session.get(ModelObject,model_id) if model_id else None
        recovered=UUID(identity) in recoverable_node_ids
        if (node is None or node.deleted_at is None or node.board_id!=board_id or node.model_object_id!=model_id
            or (node.payload or {}).get('bpmn_semantic_key')!=key
            or (model_id and (catalogue is None or catalogue.project_id!=project_id))
            or (not recovered and (key!=node_key(identity) or model_id!=catalogue_id(node.id)))):
            raise conflict('The node lost its reserved native or catalogue identity')
        if recovered and catalogue is not None and rows['model_objects'][str(model_id)]['object_type']!=desired['node_type']:
            raise BpmnDomainError('bpmn_element_conversion_invalid','The shared catalogue item changed type; match this element to its current type before validating')
        pairs=([(catalogue,rows['model_objects'][str(model_id)])] if catalogue is not None else [])+[(node,desired)]
        for target,values in pairs:
            for field,value in values.items():
                if value is not None and isinstance(target.__table__.c[field].type,Uuid):value=UUID(str(value))
                setattr(target,field,deepcopy(value))
            target.deleted_at=None
        state.nodes_by_key[key]=node;state.model_objects_by_id[model_id]=catalogue


def ordered_node_write_items(after,created_ids,loaded_targets):
    """Flush new parent cohorts before inserting children with immediate FKs."""
    new={key:row for key,row in after.items() if row is not None and key in created_ids
        and key not in loaded_targets.get('nodes',{})}
    existing=[(key,row) for key,row in after.items() if key not in new]
    items=[];flush_before=set();first=True
    while new:
        ready=sorted(key for key,row in new.items() if str(row.get('parent_node_id')) not in new)
        if not ready:raise conflict('The new element hierarchy contains a circular parent')
        if not first:flush_before.add(ready[0])
        for key in ready:items.append((key,new.pop(key)))
        first=False
    # An existing child can move into a newly inserted parent in this batch.
    # Flush all new parents before updates to those existing children autoflush.
    if items and existing:flush_before.add(existing[0][0])
    items.extend(existing)
    return items,flush_before
