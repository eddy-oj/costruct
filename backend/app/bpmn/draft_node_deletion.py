"""Native ordinary node retirement, preserving shared catalogue references."""
from uuid import UUID
from sqlalchemy import select,or_
from ..models import CanvasNode,CanvasEdge
from .draft_journal import NODE_FIELDS,EDGE_FIELDS
from .draft_node_creation import MODEL_FIELDS,controlled_parent_ids
from .draft_flow_deletion import require_removal_controls
from .schemas import BpmnDomainError


async def remove_node(session,operation,*,state,node_keys,edges,model_rows,after,touch,geometry):
    root=node_keys.get(operation.semantic_element_key)
    if root is None:raise BpmnDomainError('bpmn_element_not_found','This BPMN element no longer exists')
    if str(root.id) in after.get('nodes',{}) and after['nodes'][str(root.id)] is None:return
    if root.node_type in {'bpmnContainer','bpmnPool'}:
        raise BpmnDomainError('bpmn_draft_operation_unsupported','This structural container needs its subtree removal and restoration path')
    removed={str(root.id):root}
    # A subprocess owns its complete rendered subtree, including nested
    # subprocesses and attached boundary events. Inspect controls before any
    # row is retired; an unrelated unfinished title is not a deletion gate.
    pending=[str(root.id)]
    children={}
    for row in node_keys.values():
        current=geometry(row)
        if current is not None:children.setdefault(str(current.get('parent_node_id')),[]).append(row)
    while pending:
        for row in children.get(pending.pop(),()):
            if str(row.id) in removed:continue
            if root.node_type not in {'bpmnSubProcess','bpmnLane'} and row.node_type!='bpmnBoundaryEvent':
                raise BpmnDomainError('bpmn_draft_operation_unsupported','This element has structural children which need subtree recovery')
            if row.node_type in {'bpmnContainer','bpmnPool'}:
                raise BpmnDomainError('bpmn_draft_operation_unsupported','These internal partitions need their structural recovery path')
            removed[str(row.id)]=row;pending.append(str(row.id))
    controls_by_id={str(row.id):row for row in node_keys.values()};controls_by_id[str(state.process.id)]=state.process
    for row in removed.values():
        if row.source_model_object_id:
            raise BpmnDomainError('bpmn_draft_operation_unsupported','This linked element needs its specialised removal and restoration path')
        controlled_parent_ids(row,state=state,geometry=geometry,nodes=node_keys,by_id=controls_by_id)
    edge_ids=set()
    for edge in edges.values():
        current=after.get('edges',{}).get(str(edge.id),edge)
        if current is None:continue
        if any(str(current[field]) in removed for field in ('source_node_id','target_node_id')):
            require_removal_controls(edge,state=state,after=after,nodes_by_id=controls_by_id)
            touch('edges',edge,EDGE_FIELDS);after['edges'][str(edge.id)]=None;edge_ids.add(edge.id)
    for key,row in removed.items():touch('nodes',row,NODE_FIELDS);after['nodes'][key]=None
    model_ids={UUID(str(row.model_object_id)) for row in removed.values() if row.model_object_id}
    if not model_ids:return
    all_removed={UUID(key) for key,row in after.get('nodes',{}).items() if row is None}
    all_edges={UUID(key) for key,row in after.get('edges',{}).items() if row is None}
    # A reusable item may already be placed or used as a source on another board.
    from ..model_object_references import referenced_model_object_ids
    referenced=await referenced_model_object_ids(session,model_ids,excluded_node_ids=all_removed,excluded_edge_ids=all_edges)
    for model_id in model_ids-referenced:
        model=model_rows[model_id];touch('model_objects',model,MODEL_FIELDS);after['model_objects'][str(model_id)]=None


def materialize_removed_nodes(draft,state,element,occurrences,xml_by_occurrence,bindings):
    removed=set(state.nodes_by_key)-set(draft.final_rows['node_keys'])
    if not removed:return
    roots=set()
    for key in removed:
        for kind in ('lane' if state.nodes_by_key[key].node_type=='bpmnLane' else 'node','shape'):
            matches=bindings.get((kind,key),())
            if len(matches)!=1:raise BpmnDomainError('bpmn_element_binding_invalid','A removed element has lost its exact XML identity')
            element(kind,key);roots.add(matches[0].occurrence_key)
    groups=[xml_by_occurrence[key] for key in roots if xml_by_occurrence[key].tag=='{http://www.omg.org/spec/BPMN/20100524/MODEL}group']
    if groups:
        # A removed group's stage value, and a category it empties, go with it.
        from .group_categories import orphaned_category_elements
        deleted={id(item) for key in roots for item in xml_by_occurrence[key].iter()}
        by_element={id(value):key for key,value in xml_by_occurrence.items()}
        for item in orphaned_category_elements(groups,deleted):
            if id(item) in by_element:roots.add(by_element[id(item)])
    # The same reference cleanup is used for exact flow/node occurrence removal.
    from .draft_flow_deletion import remove_bound_occurrences
    remove_bound_occurrences(roots,occurrences,xml_by_occurrence)


async def preserve_deleted_nodes(session,draft):
    """Keep signed last images for Undo after canonical validation."""
    from copy import deepcopy
    from sqlalchemy.types import Uuid
    from ..models import ModelObject
    for section,model in [('nodes',CanvasNode),('model_objects',ModelObject)]:
        for key,original in draft.final_rows.get('removed_'+section,{}).items():
            row=await session.get(model,UUID(key))
            if row is None or row.deleted_at is None:
                raise BpmnDomainError('bpmn_draft_authority_drift','A removed element lost its recoverable row')
            for field,value in original.items():
                if field=='revision':value=original['revision']+2
                if value is not None and isinstance(model.__table__.c[field].type,Uuid):value=UUID(str(value))
                setattr(row,field,deepcopy(value))
