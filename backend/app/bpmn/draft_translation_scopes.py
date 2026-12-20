"""Signed operation-time connector cohorts for deferred group movement."""
from .schemas import BpmnDomainError

FORMAT='costruct.bpmn.draft-translations.v1'


def verify_translation_scopes(edit):
    """Validate optional metadata after the complete edit HMAC is verified."""
    metadata=edit.receipt.get('translation_scopes')
    if metadata is None:return
    def invalid():
        return BpmnDomainError('bpmn_draft_authority_drift','The saved group-movement history is inconsistent')
    if (not isinstance(metadata,dict) or set(metadata)!={'format','operations'}
        or metadata['format']!=FORMAT or not isinstance(metadata['operations'],dict)):
        raise invalid()
    expected={str(index) for index,operation in enumerate(edit.operations) if operation.get('kind')=='translate_di_aggregate'}
    if set(metadata['operations'])!=expected:raise invalid()
    for index,scope in metadata['operations'].items():
        try:ordinal=int(index)
        except (ValueError,TypeError):raise invalid() from None
        if (not isinstance(index,str) or str(ordinal)!=index or not 0<=ordinal<len(edit.operations)
            or not isinstance(scope,dict) or set(scope)!={'root_key','edge_keys'}):raise invalid()
        operation=edit.operations[ordinal]
        if (operation.get('kind')!='translate_di_aggregate' or not isinstance(scope['root_key'],str)
            or scope['root_key']!=operation.get('semantic_root_key')
            or not isinstance(scope['edge_keys'],list)
            or any(not isinstance(key,str) or not key for key in scope['edge_keys'])
            or len(set(scope['edge_keys']))!=len(scope['edge_keys'])):raise invalid()


def translation_scopes_for_edit(edit):
    """Recover effective label cohorts from a fully verified signed record.

    New records retain exact operation-time scopes. Older records with no
    surviving touched connector have no label shift to replay. For legacy
    moves/scalar edits that cannot change membership or endpoints, receipt
    node views supply the complete moved hierarchy. Replay their coordinates
    to prove that hierarchy matches the signed native result before using it.
    """
    metadata=edit.receipt.get('translation_scopes')
    if metadata is not None:
        return {int(index):tuple(scope['edge_keys']) for index,scope in metadata['operations'].items()}
    translations={index:operation for index,operation in enumerate(edit.operations) if operation.get('kind')=='translate_di_aggregate'}
    if not translations:return {}
    edges=edit.receipt.get('changed_edges',[])
    if not edges:return {index:() for index in translations}
    safe={'translate_di_aggregate','edit_element','edit_flow_label','set_di_edge_route','move_di_shape'}
    if any(operation.get('kind') not in safe or (operation.get('kind')=='move_di_shape' and 'target_lane_key' in operation) for operation in edit.operations):return {}
    before=edit.before_rows.get('nodes',{});after=edit.after_rows.get('nodes',{})
    if not before or before.keys()!=after.keys() or any(before[key] is None or after[key] is None for key in after):return {}
    views={row['id']:row for row in edit.receipt.get('changed_nodes',[])}
    if set(views)!=set(after):return {}
    by_key={};children={};expected={}
    try:
        for identity,row in views.items():
            key=str((row.get('payload') or {}).get('bpmn_semantic_key') or identity)
            if key in by_key:return {}
            by_key[key]=identity
            children.setdefault(row.get('parent_node_id'),[]).append(identity)
            if 'parent_node_id' in before[identity] and before[identity]['parent_node_id']!=row.get('parent_node_id'):return {}
            expected[identity]={field:float(before[identity].get(field,row[field])) for field in ('x','y')}
        cohorts={}
        for operation in translations.values():
            key=operation['semantic_root_key']
            if key in cohorts:continue
            identity=by_key.get(key)
            if identity is None:return {}
            kind=before[identity].get('node_type',views[identity]['node_type'])
            if kind=='bpmnContainer':cohorts[key]=set(views);continue
            if kind not in {'bpmnPool','bpmnLane','bpmnSubProcess'}:return {}
            found={identity};pending=[identity]
            while pending:
                for child in children.get(pending.pop(),()):
                    if child not in found:found.add(child);pending.append(child)
            cohorts[key]=found
        for operation in edit.operations:
            if operation['kind']=='move_di_shape':
                identity=by_key.get(operation['semantic_node_key'])
                if identity is None:return {}
                expected[identity]={'x':float(operation['x']),'y':float(operation['y'])}
            elif operation['kind']=='translate_di_aggregate':
                for identity in cohorts[operation['semantic_root_key']]:
                    for field,delta in (('x',operation['dx']),('y',operation['dy'])):
                        expected[identity][field]+=float(delta)
        if any(expected[identity][field]!=row[field] for identity,row in views.items() for field in ('x','y')):return {}
    except (KeyError,TypeError,ValueError):return {}
    return {index:tuple(str((row.get('style') or {}).get('bpmn_semantic_key') or row['id']) for row in edges
        if str(row['source_node_id']) in cohorts[operation['semantic_root_key']] and str(row['target_node_id']) in cohorts[operation['semantic_root_key']])
        for index,operation in translations.items()}
