"""Reconnect existing flows through scoped drafts and exact XML identities."""
from lxml import etree
from .draft_journal import EDGE_FIELDS
from .schemas import BpmnDomainError, BpmnValidationFinding, BpmnValidationReport

MODEL = "http://www.omg.org/spec/BPMN/20100524/MODEL"


def rewire_flow(operation, *, edge, node, node_by_id, geometry, after, touch, route):
    item = edge(operation.semantic_edge_key)
    if (item.style or {}).get("bpmnFlowKind") not in {"sequence", "association"}:
        raise BpmnDomainError("bpmn_flow_reconnection_unsupported", "Reconnect a sequence or association connector")
    source, target = node(operation.source_node_key), node(operation.target_node_key)
    if source.id == target.id:
        raise BpmnDomainError("bpmn_flow_reconnection_invalid", "Connect two different process elements")
    for endpoint in (source, target):
        if endpoint.node_type in {"bpmnContainer", "bpmnPool", "bpmnLane"}:
            raise BpmnDomainError("bpmn_flow_reconnection_invalid", "Connect process elements inside their container")
        cursor, seen = endpoint, set()
        while cursor is not None and cursor.id not in seen:
            seen.add(cursor.id)
            if cursor.locked or cursor.hidden:
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the connector endpoints and their containers before reconnecting")
            cursor = node_by_id.get(str(geometry(cursor).get("parent_node_id")))
    replacement = touch("edges", item, EDGE_FIELDS)
    replacement.update(source_node_id=str(source.id), target_node_id=str(target.id))
    route(operation, manual=bool(operation.waypoints))


def materialize_reconnections(draft, state, element, occurrences, xml_by_occurrence, bindings):
    rows=draft.final_rows
    nodes = {identity:key for key,identity in rows["node_keys"].items()}
    rewired=[]
    for key,old in state.edges_by_key.items():
        native_id=rows['edge_keys'].get(key)
        if native_id not in draft.touched['edges']:
            continue
        row=rows['edges'][native_id]
        if (str(old.source_node_id),str(old.target_node_id)) == (str(row['source_node_id']),str(row['target_node_id'])):
            continue
        source_key,target_key=nodes.get(str(row['source_node_id'])),nodes.get(str(row['target_node_id']))
        if source_key is None or target_key is None:
            raise BpmnDomainError('bpmn_element_binding_invalid','The reconnected elements no longer belong to this process')
        flow=element('flow',key);source=element('node',source_key);target=element('node',target_key)
        flow.set('sourceRef',source.get('id'));flow.set('targetRef',target.get('id'))
        rewired.append((key,old,source,target,flow))
    if not rewired:
        return
    # Incoming/outgoing references are optional, but existing ones must follow
    # their flow. Identify them by resolved occurrence, never by a guessed ID.
    refs={}
    for occurrence in occurrences.values():
        if (occurrence.name.namespace==MODEL and occurrence.name.local_name in {'incoming','outgoing'}
            and occurrence.text is not None):
            for key in occurrence.text.resolved_occurrence_keys:
                refs.setdefault(key,[]).append((occurrence.name.local_name,xml_by_occurrence[occurrence.key]))
    defaults=[]
    for key,old,source,target,flow in rewired:
        flow_bindings=bindings.get(('flow',key),[])
        if len(flow_bindings)!=1:
            raise BpmnDomainError('bpmn_flow_binding_invalid','The reconnected flow has lost its canonical identity')
        occurrence_key=flow_bindings[0].occurrence_key
        directions=set()
        for direction,ref in refs.get(occurrence_key,()):
            directions.add(direction);parent=ref.getparent()
            if parent is not None:parent.remove(ref)
        for direction,owner in (('incoming',target),('outgoing',source)):
            if direction not in directions:continue
            reference=etree.Element(f'{{{MODEL}}}{direction}');reference.text=flow.get('id')
            leading={'documentation','extensionElements','auditing','monitoring','categoryValueRef','incoming'}
            if direction=='outgoing':leading.add('outgoing')
            at=0
            while at<len(owner) and etree.QName(owner[at]).namespace==MODEL and etree.QName(owner[at]).localname in leading:at+=1
            owner.insert(at,reference)
        old_source=state.nodes_by_key.get(nodes.get(str(old.source_node_id)))
        if old_source is not None and str(old.source_node_id)!=str(rows['edges'][rows['edge_keys'][key]]['source_node_id']) and (old.style or {}).get('bpmnDefaultFlow'):
            previous=element('node',nodes[str(old.source_node_id)])
            previous.attrib.pop('default',None)
            defaults.append((source,flow.get('id'),nodes[str(rows['edges'][rows['edge_keys'][key]]['source_node_id'])],key))
    # Remove all moved defaults before assigning their final owners. Swapping
    # two default branches must not depend on row iteration order.
    for source,flow_id,source_key,flow_key in defaults:

        if source.get('default') is not None:
            message='The destination already has a default connector; choose one default before validating'
            report=BpmnValidationReport(phase='pre_apply',valid=False,error_count=0,warning_count=1,findings=[BpmnValidationFinding(code='bpmn_default_flow_conflict',severity='warning',message=message,element_refs=[source_key,flow_key],suggested_fix='Choose one default connector for the highlighted element, then validate again')])
            raise BpmnDomainError('bpmn_element_conversion_invalid',message,report=report)
        source.set('default',flow_id)
