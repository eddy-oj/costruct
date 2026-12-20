"""Native connector creation and signed restoration; XML work waits for Validate."""
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import UUID

from lxml import etree
from sqlalchemy import select

from ..models import BpmnDraftBase, BpmnDraftEdit, CanvasEdge, ProjectVersion
from .draft_recovery_batch import _own_verified_rows
from .canvas_query import CanvasReadRow
from .draft_journal import EDGE_FIELDS, canonical_draft_json,canonical_draft_row, read_draft_snapshot, verify_draft_edit
from .draft_flow_deletion import require_removal_controls
from .schemas import BpmnDomainError

MODEL = 'http://www.omg.org/spec/BPMN/20100524/MODEL'
BPMNDI = 'http://www.omg.org/spec/BPMN/20100524/DI'
DI = 'http://www.omg.org/spec/DD/20100524/DI'
RESTORED_FROM = 'bpmn_draft_restored_from'


def conflict(message):
    return BpmnDomainError('bpmn_flow_client_identity_conflict', message)


def flow_recovery_snapshot(state):
    """Archive exact XML plus compact verified bindings once per baseline."""
    document = state.document
    authority = document.normative_document
    occurrences = {item.key:item for item in authority.occurrences}
    indexes = {item.key:index for index,item in enumerate(authority.occurrences)}
    bindings = {}
    for binding in document.normative_projection_bindings:
        bindings.setdefault((binding.native_kind,binding.native_key),[]).append(binding.occurrence_key)
    refs = {}
    for item in authority.occurrences:
        if item.text is not None and item.name.namespace == MODEL and item.name.local_name in {'incoming','outgoing'}:
            for target in item.text.resolved_occurrence_keys:
                refs.setdefault(target,[]).append({'index':indexes[item.key], 'direction':item.name.local_name})
    flows = {}
    for key,row in state.edges_by_key.items():
        flow,edge = bindings.get(('flow',key),()),bindings.get(('edge',key),())
        if len(flow) != 1 or len(edge) != 1:
            continue # Conversation links have a separate canonical contract.
        parent = occurrences[occurrences[flow[0]].parent_key]
        flows[str(row.id)] = {'key':key,'flow_index':indexes[flow[0]],'edge_index':indexes[edge[0]],
            'owner_xml_id':parent.xml_id, 'references':refs.get(flow[0],[])}
    node_targets={occurrence:str(row.id) for key,row in getattr(state,'nodes_by_key',{}).items()
        for occurrence in bindings.get(('node',key),())}
    children={}
    for item in authority.occurrences:children.setdefault(item.parent_key,[]).append(item)
    nodes={}
    for key,row in getattr(state,'nodes_by_key',{}).items():
        semantic,shape=bindings.get(('node',key),()) or bindings.get(('lane',key),()),bindings.get(('shape',key),())
        if len(semantic)!=1 or len(shape)!=1:continue
        parent=occurrences[occurrences[semantic[0]].parent_key]
        extras=[]
        for attr in occurrences[semantic[0]].attributes:
            if attr.name.local_name=='dataObjectRef':
                extras.extend({'index':indexes[target],'owner_xml_id':occurrences[occurrences[target].parent_key].xml_id}
                    for target in attr.value.resolved_occurrence_keys)
        nodes[str(row.id)]={'key':key,'node_index':indexes[semantic[0]],'shape_index':indexes[shape[0]],
            'owner_xml_id':parent.xml_id,'extras':extras}
        if occurrences[semantic[0]].name.local_name=='lane':
            partitions=[item.key for item in children.get(parent.parent_key,()) if item.name==parent.name]
            lane_refs=[item for item in children.get(semantic[0],()) if item.name.namespace==MODEL and item.name.local_name=='flowNodeRef']
            nodes[str(row.id)].update(owner_lane_set_ordinal=partitions.index(parent.key),
                lane_references=[{'ordinal':index,'targets':[node_targets[target] for target in item.text.resolved_occurrence_keys if target in node_targets] if item.text else []}
                    for index,item in enumerate(lane_refs)])
    return {'canonical_xml':state.definition.canonical_xml,'flows':flows,'nodes':nodes}


async def signed_deletion(session, *, base, edge_id, recovery=None):
    key = str(edge_id)
    if recovery is not None:edit=recovery.deletions.get(('edges',key))
    else:
        edit = await session.scalar(select(BpmnDraftEdit).where(
            BpmnDraftEdit.project_id == base.project_id, BpmnDraftEdit.definition_id == base.definition_id,
            BpmnDraftEdit.board_id == base.board_id, BpmnDraftEdit.process_id == base.process_id,
            BpmnDraftEdit.before_rows['edges'][key]['id'].as_string() == key,
            BpmnDraftEdit.after_rows['edges'][key].as_string().is_(None),
        ).order_by(BpmnDraftEdit.board_revision.desc()).limit(1).with_for_update())
    if edit is None:
        raise conflict('This connector identity has no matching recoverable deletion')
    if recovery is None:verify_draft_edit(edit)
    if edit.before_rows.get('edges',{}).get(key) is None or key not in edit.after_rows.get('edges',{}) or edit.after_rows['edges'][key] is not None:
        raise conflict('The connector recovery record does not describe its deletion')
    return edit


class FlowCreationIndex:
    """Request-local identities and append order, including earlier intents."""
    def __init__(self, edges):
        self.ids=set()
        self.maximum_sort_order=None
        for row in edges.values():
            self.record(str(row.id),row.sort_order)

    @property
    def next_sort_order(self):
        return 0 if self.maximum_sort_order is None else self.maximum_sort_order+1

    def record(self, identity, sort_order):
        self.ids.add(identity)
        self.maximum_sort_order=(sort_order if self.maximum_sort_order is None
            else max(self.maximum_sort_order,sort_order))


async def create_flow(session, operation, *, base, state, node, edges, before, after, route, recovery=None,nodes_by_id=None,identity_index=None):
    key_id = str(operation.client_edge_id)
    if (key_id in identity_index.ids if identity_index is not None
        else any(str(row.id) == key_id for row in edges.values())):
        raise conflict('This connector identity is already visible on the board')
    source, target = node(operation.source_node_key),node(operation.target_node_key)
    if source.id == target.id:
        raise BpmnDomainError('bpmn_flow_creation_invalid','Connect two different process elements')
    old=(recovery.edges.get(key_id) if recovery is not None else
        await session.scalar(select(CanvasEdge).where(CanvasEdge.id == operation.client_edge_id)
            .with_for_update().execution_options(populate_existing=True)))
    if old is not None:
        if old.board_id != base.board_id or old.deleted_at is None or not (old.style or {}).get('bpmnFlow'):
            raise conflict('This connector identity belongs to a different or existing item')
        deletion = await signed_deletion(session,base=base,edge_id=old.id,recovery=recovery)
        original = deletion.before_rows['edges'][key_id]
        expected = {**original,'revision':original['revision']+(1 if deletion.pending else 2)}
        if canonical_draft_row(old,EDGE_FIELDS) != canonical_draft_json(expected):
            raise conflict('The deleted connector changed outside its saved recovery history')
        row = _own_verified_rows(original)
        if row['style'].get('locked') or row['style'].get('hidden'):
            raise BpmnDomainError('bpmn_element_protected','Unlock and show the connector before restoring it')
        if row['style'].get('bpmnFlowKind') != operation.flow_kind:
            raise conflict('Restore this connector with its original flow type')
        row['style'][RESTORED_FROM] = str(deletion.id)
        row['revision'] = old.revision + 1
        semantic_key = row['style']['bpmn_semantic_key']
    else:
        from .service import _flow_style
        semantic_key = 'Flow_'+operation.client_edge_id.hex
        if semantic_key in edges:
            raise conflict('This connector semantic identity is already used')
        style = _flow_style(SimpleNamespace(key=semantic_key,flow_kind=operation.flow_kind,
            condition='',condition_language='',is_default=False,association_direction='none',activity_item_key=None))
        row = dict(id=key_id,board_id=str(base.board_id),model_object_id=None,
            source_node_id=str(source.id),target_node_id=str(target.id),source={},target={},waypoints=[],routing='smoothstep',
            style=style,label=operation.label,directed=operation.flow_kind!='association',rewirable=True,
            sort_order=(identity_index.next_sort_order if identity_index is not None else
                max((item.sort_order for item in edges.values()),default=-1)+1),revision=1)
    row.update(source_node_id=str(source.id),target_node_id=str(target.id),label=operation.label)
    require_removal_controls(CanvasReadRow(row),state=state,after=after,nodes_by_id=nodes_by_id)
    before.setdefault('edges',{})[key_id] = None
    after.setdefault('edges',{})[key_id] = row
    edges[semantic_key] = CanvasReadRow({**row,'id':operation.client_edge_id})
    if identity_index is not None:identity_index.record(key_id,row['sort_order'])
    route(SimpleNamespace(semantic_edge_key=semantic_key,source_side=operation.source_side,source_offset=operation.source_offset,
        target_side=operation.target_side,target_offset=operation.target_offset,waypoints=operation.waypoints),manual=bool(operation.waypoints))


def serialize_flow_fragments(archives,desired):
    return {key:{'key':desired['edges'][key]['style']['bpmn_semantic_key'],
        'flow_xml':etree.tostring(value['flow'],encoding='unicode'),
        'edge_xml':etree.tostring(value['edge'],encoding='unicode'),
        'owner_xml_id':value['owner_xml_id'],'references':list(value['references'])} for key,value in archives.items()}


def _decode_flow_fragment(fragment,semantic_key):
    from .normative_codec import safe_bpmn_xml_root
    if fragment.get('key')!=semantic_key:raise conflict('The saved connector fragment belongs to another identity')
    flow=safe_bpmn_xml_root(fragment['flow_xml']);edge=safe_bpmn_xml_root(fragment['edge_xml'])
    if flow.tag not in {f'{{{MODEL}}}sequenceFlow',f'{{{MODEL}}}messageFlow',f'{{{MODEL}}}association'} or edge.tag!=f'{{{BPMNDI}}}BPMNEdge':
        raise conflict('The saved connector fragment has an invalid element contract')
    references=fragment['references']
    if not isinstance(references,list) or any(value not in {'incoming','outgoing'} for value in references):
        raise conflict('The saved connector fragment has invalid references')
    return {'flow':flow,'edge':edge,'owner_xml_id':fragment['owner_xml_id'],'references':references}


async def flow_archives(session, *, base, desired, created_ids):
    """Resolve signed restore chains or embedded history fragments at Validate."""
    from .draft_recovery_batch import verified_origin
    result={};sources={};parsed_sources={};current_snapshot=None;verified_origins={};origin_targets={'edges':set(created_ids)}
    async def source_snapshot(source_base):
        if source_base.id not in sources:
            sources[source_base.id]=await read_draft_snapshot(session,source_base)
        return sources[source_base.id]
    async def archive_for(source_base,snapshot):
        archive=snapshot.get('flow_recovery')
        if archive is None:
            from ..project_versions import reconstruct_version_state
            from .schemas import BpmnProcessDocument
            from .agent_classification import classification_only_semantic_document
            version=await session.get(ProjectVersion,source_base.validated_version_id) if source_base.validated_version_id else None
            if version is None or version.project_id!=base.project_id:
                raise BpmnDomainError('bpmn_flow_restore_source_missing','The earlier validated connector definition is unavailable')
            saved=(await reconstruct_version_state(session,version)).get('sections',{}).get('bpmn_definitions',{}).get(str(base.definition_id))
            if not saved:raise BpmnDomainError('bpmn_flow_restore_source_missing','The earlier validated connector definition is unavailable')
            document=BpmnProcessDocument.model_validate(classification_only_semantic_document(saved['semantic_document']))
            archive=flow_recovery_snapshot(SimpleNamespace(document=document,definition=SimpleNamespace(canonical_xml=saved['canonical_xml']),
                edges_by_key={key:SimpleNamespace(id=value) for key,value in snapshot['edge_keys'].items()}))
            snapshot['flow_recovery']=archive # Request-owned decoded snapshot only.
        return archive
    for native_id,row in desired['edges'].items():
        if native_id not in created_ids:continue
        value=(row.get('style') or {}).get(RESTORED_FROM)
        if not value:continue
        semantic_key=row['style'].get('bpmn_semantic_key')
        if current_snapshot is None:current_snapshot=await source_snapshot(base)
        embedded=current_snapshot.get('recovery_flow_fragments',{}).get(native_id)
        if embedded:
            result[native_id]=_decode_flow_fragment(embedded,semantic_key)
            continue
        seen=set()
        while value:
            try:edit_id=UUID(value)
            except (ValueError,TypeError):raise conflict('The connector recovery identity is invalid') from None
            if edit_id in seen:raise conflict('The connector recovery sequence contains a cycle')
            seen.add(edit_id)
            edit=await verified_origin(session,base,edit_id,origin_targets,verified_origins)
            if edit is None or (edit.project_id,edit.definition_id,edit.board_id,edit.process_id)!=(base.project_id,base.definition_id,base.board_id,base.process_id):
                raise conflict('The connector recovery history belongs to another process')
            previous=edit.before_rows.get('edges',{}).get(native_id)
            if edit.after_rows.get('edges',{}).get(native_id,'missing') is not None or previous is None or previous.get('style',{}).get('bpmn_semantic_key')!=semantic_key:
                raise conflict('The connector recovery history does not contain this identity')
            source_base=await session.get(BpmnDraftBase,edit.base_id)
            snapshot=await source_snapshot(source_base)
            embedded=snapshot.get('recovery_flow_fragments',{}).get(native_id)
            if embedded:
                result[native_id]=_decode_flow_fragment(embedded,semantic_key)
                break
            archive=await archive_for(source_base,snapshot)
            spec=archive['flows'].get(native_id)
            if spec:
                if spec['key']!=semantic_key:raise conflict('The connector archive belongs to another semantic identity')
                from .normative_codec import safe_bpmn_xml_root
                if source_base.id not in parsed_sources:
                    parsed_sources[source_base.id]=list(safe_bpmn_xml_root(archive['canonical_xml']).iter())
                items=parsed_sources[source_base.id]
                result[native_id]={'flow':deepcopy(items[spec['flow_index']]),'edge':deepcopy(items[spec['edge_index']]),
                    'owner_xml_id':spec['owner_xml_id'],'references':[entry['direction'] for entry in spec['references']]}
                break
            value=previous.get('style',{}).get(RESTORED_FROM)
            if not value and semantic_key!='Flow_'+UUID(native_id).hex:
                raise BpmnDomainError('bpmn_flow_restore_source_missing','The exact earlier connector definition is unavailable')
    return result


def materialize_created_flows(draft, state, root, element):
    result = {}
    rows = draft.final_rows
    nodes = {identity:key for key,identity in rows["node_keys"].items()}
    by_id = {item.get('id'):item for item in root.iter() if item.get('id')}
    def endpoint(native_id):
        key = nodes.get(str(native_id))
        if key is None:raise BpmnDomainError('bpmn_flow_endpoint_missing','A restored connector needs two current elements')
        for kind in ('node','participant'):
            try:return element(kind,key)
            except BpmnDomainError:pass
        raise BpmnDomainError('bpmn_element_binding_invalid','A connector endpoint has lost its exact identity')
    def owner_of(node):
        while node is not None and node.tag not in {f'{{{MODEL}}}process',f'{{{MODEL}}}subProcess'}:node=node.getparent()
        return node
    for key,native_id in rows['edge_keys'].items():
        if key in state.edges_by_key:
            continue
        row = rows['edges'][native_id];source=endpoint(row['source_node_id']);target=endpoint(row['target_node_id'])
        archive = draft.archived_flows.get(native_id)
        kind = row['style']['bpmnFlowKind']
        if archive:
            flow,edge = deepcopy(archive['flow']),deepcopy(archive['edge'])
            owner = by_id.get(archive['owner_xml_id'])
            if owner is None:
                raise BpmnDomainError('bpmn_element_conversion_invalid','The original connector container is missing; restore or reconnect its scope before validating')
        else:
            flow_id='Flow_'+UUID(native_id).hex
            if key != flow_id:
                raise BpmnDomainError('bpmn_flow_restore_source_missing','The exact earlier connector definition is unavailable')
            name={'sequence':'sequenceFlow','message':'messageFlow','association':'association'}[kind]
            flow=etree.Element(f'{{{MODEL}}}{name}',id=flow_id)
            if kind=='association':flow.set('associationDirection','None')
            edge=etree.Element(f'{{{BPMNDI}}}BPMNEdge',id='Edge_'+UUID(native_id).hex,bpmnElement=flow_id)
            etree.SubElement(edge,f'{{{DI}}}waypoint',x='0',y='0');etree.SubElement(edge,f'{{{DI}}}waypoint',x='1',y='0')
            owner = owner_of(source)
            if kind=='message' or owner is not owner_of(target):
                owner=next((item for item in root if item.tag==f'{{{MODEL}}}collaboration'),None)
            if owner is None:raise BpmnDomainError('bpmn_element_conversion_invalid','The connector needs an available process or collaboration')
        if flow.get('id') in by_id or (edge.get('id') is not None and edge.get('id') in by_id):
            raise conflict('A restored connector XML identity is already used')
        flow.set('sourceRef',source.get('id'));flow.set('targetRef',target.get('id'))
        if row['label']:flow.set('name',row['label'])
        else:flow.attrib.pop('name',None)
        # Keep the BPMN schema's flow/artifact ordering when a process or
        # collaboration already contains notes, resources or conversations.
        local = etree.QName(flow).localname
        artifacts = {'association','textAnnotation','group'}
        later = {'resourceRole','performer','humanPerformer','potentialOwner','correlationSubscription','supports'}
        if owner.tag == f'{{{MODEL}}}collaboration':
            later = {'conversation','subConversation','callConversation','conversationAssociation','participantAssociation','messageFlowAssociation','correlationKey','choreographyRef','conversationLink'}
            if local=='messageFlow':later |= artifacts
        elif local=='sequenceFlow':later |= artifacts
        at = next((index for index,child in enumerate(owner) if isinstance(child.tag,str) and etree.QName(child).namespace==MODEL and etree.QName(child).localname in later),len(owner))
        owner.insert(at,flow)
        plane=element('plane',state.document.process.key);plane.append(edge)
        result[('flow',key)] = flow;result[('edge',key)] = edge
        by_id[flow.get('id')]=flow
        if edge.get('id') is not None:by_id[edge.get('id')]=edge
        if row['style'].get('bpmnDefaultFlow'):
            if source.get('default') not in (None,flow.get('id')):
                from .schemas import BpmnValidationFinding,BpmnValidationReport
                message='The restored source already has a default connector; choose one default before validating'
                report=BpmnValidationReport(phase='pre_apply',valid=False,error_count=0,warning_count=1,findings=[BpmnValidationFinding(code='bpmn_default_flow_conflict',severity='warning',message=message,element_refs=[nodes[str(row['source_node_id'])],key],suggested_fix='Choose one default connector for the highlighted element, then validate again')])
                raise BpmnDomainError('bpmn_element_conversion_invalid',message,report=report)
            source.set('default',flow.get('id'))
        for direction in (archive or {}).get('references',[]):
            owner_node=target if direction=='incoming' else source
            ref=etree.Element(f'{{{MODEL}}}{direction}');ref.text=flow.get('id')
            leading={'documentation','extensionElements','auditing','monitoring','categoryValueRef','incoming'}
            if direction=='outgoing':leading.add('outgoing')
            at=0
            while at<len(owner_node) and etree.QName(owner_node[at]).namespace==MODEL and etree.QName(owner_node[at]).localname in leading:at+=1
            owner_node.insert(at,ref)
    return result


async def preserve_deleted_flows(session, draft):
    """Retain the signed last draft image in tombstones before history capture."""
    from sqlalchemy.types import Uuid
    for key,original in draft.final_rows.get('removed_edges',{}).items():
        row = await session.get(CanvasEdge,UUID(key))
        if row is None or row.deleted_at is None:
            raise conflict('A removed connector lost its recoverable row')
        for field,value in original.items():
            if field=='revision':value=original['revision']+2
            if value is not None and isinstance(CanvasEdge.__table__.c[field].type,Uuid):value=UUID(str(value))
            setattr(row,field,deepcopy(value))
