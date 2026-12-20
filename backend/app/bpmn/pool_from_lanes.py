"""Atomic, identity-preserving participant creation from existing lanes."""
from __future__ import annotations
from uuid import uuid4
from lxml import etree
from .normative_authoring_contract import BpmnPublicCreatePoolFromLanesV1
from .normative_codec import normative_import_catalog, parse_bpmn_normative_document, safe_bpmn_xml_root, serialize_bpmn_normative_document
from .schemas import BpmnDomainError, BpmnProcessDocument
from .xsd_registry import BPMN_MODEL_NS, clark

DI = 'http://www.omg.org/spec/BPMN/20100524/DI'
DC = 'http://www.omg.org/spec/DD/20100524/DC'
DD = 'http://www.omg.org/spec/DD/20100524/DI'

def create_pool_from_lanes(document: BpmnProcessDocument, operation: BpmnPublicCreatePoolFromLanesV1):
    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError('bpmn_normative_authority_missing', 'This process has no canonical authority')
    catalog = normative_import_catalog(authority)
    root = safe_bpmn_xml_root(serialize_bpmn_normative_document(authority, import_catalog=catalog))
    by_id = {e.get('id'): e for e in root.iter() if e.get('id')}
    occurrences = {o.key: o for o in authority.occurrences}
    bindings = {(b.native_kind, b.native_key): occurrences[b.occurrence_key].xml_id for b in document.normative_projection_bindings if b.occurrence_key in occurrences}
    def xml_id(key):
        for kind in ('lane', 'node', 'pool', 'participant', 'process', 'flow'):
            if bindings.get((kind, key)): return bindings[kind, key]
        if key == operation.pool_key: return key
        raise BpmnDomainError('bpmn_pool_binding_invalid', f'Cannot identify BPMN element {key}')
    def tag(name): return clark(BPMN_MODEL_NS, name)
    def fresh(prefix):
        value = prefix + '_' + uuid4().hex
        return value
    def ancestor(element, name):
        while element is not None and element.tag != tag(name): element = element.getparent()
        return element
    selected = list(dict.fromkeys(operation.semantic_lane_keys))
    lane_specs = {lane.key: lane for lane in document.lanes}
    if any(key not in lane_specs for key in selected):
        raise BpmnDomainError('bpmn_lane_not_found', 'Choose lanes from this process')
    # Nested lanes move with their selected parent, never twice.
    selected_set = set(selected)
    def ancestor_selected(key):
        parent = lane_specs[key].parent_lane_key
        seen = set()
        while parent and parent not in seen:
            if parent in selected_set: return True
            seen.add(parent)
            parent = lane_specs[parent].parent_lane_key if parent in lane_specs else None
        return False
    selected = [key for key in selected if not ancestor_selected(key)]
    lanes = [by_id[xml_id(key)] for key in selected]
    if operation.pool_key in by_id:
        raise BpmnDomainError('bpmn_pool_identity_exists', 'This pool identity already exists')
    primary = by_id[xml_id(document.process.key)]
    if primary.tag != tag('process'):
        primary = by_id.get(primary.get('processRef'))
    if primary is None:
        raise BpmnDomainError('bpmn_pool_process_missing', 'The owning process could not be identified')
    plane_id = bindings.get(('plane', document.process.key))
    plane = by_id.get(plane_id)
    if plane is None:
        raise BpmnDomainError('bpmn_pool_diagram_missing', 'The active BPMN plane could not be identified')
    collaboration = by_id.get(plane.get('bpmnElement'))
    original_participant = by_id.get(document.process.primary_participant_id)
    if collaboration is None or collaboration.tag != tag('collaboration'):
        collaboration = etree.Element(tag('collaboration'), id=fresh('Collaboration'), name=document.process.name)
        root.insert(list(root).index(primary), collaboration)
        original_participant = etree.SubElement(collaboration, tag('participant'), id=fresh('Participant'), name=primary.get('name') or document.process.name, processRef=primary.get('id'))
        plane.set('bpmnElement', collaboration.get('id'))
    process_id = fresh('Process')
    process = etree.Element(tag('process'), id=process_id, name=operation.name, isExecutable='false')
    # Root elements precede BPMNDiagram entries.
    root.insert(list(root).index(primary) + 1, process)
    participant = etree.Element(tag('participant'), id=operation.pool_key, name=operation.name, processRef=process_id)
    first_flow = next((i for i,e in enumerate(collaboration) if e.tag != tag('participant') and e.tag not in {tag('documentation'), tag('extensionElements')}),len(collaboration))
    collaboration.insert(first_flow, participant)
    lane_set = etree.SubElement(process, tag('laneSet'), id=fresh('LaneSet')) if lanes else None
    moved_ids = set()
    old_processes = set()
    for lane in lanes:
        old_processes.add(ancestor(lane, 'process'))
        moved_ids.update((ref.text or '').split(':')[-1] for ref in lane.iter(tag('flowNodeRef')))
    # Include every represented item belonging to these lane subtrees, including
    # annotations, data references and boundary-event attachments.
    adopted_keys = set(selected)
    changed = True
    while changed:
        changed = False
        for lane in document.lanes:
            if lane.parent_lane_key in adopted_keys and lane.key not in adopted_keys: adopted_keys.add(lane.key); changed = True
    for node in document.nodes:
        if node.lane_key in adopted_keys: moved_ids.add(xml_id(node.key))
    for element in list(root.iter()):
        if element.get('attachedToRef','').split(':')[-1] in moved_ids: moved_ids.add(element.get('id'))
    moving = [by_id[i] for i in moved_ids if i in by_id]
    # Only process children move directly; nested subprocess contents stay nested.
    for element in moving:
        owner = ancestor(element, 'process')
        if owner not in old_processes: continue
        cursor = element.getparent()
        nested_in_moving = False
        while cursor is not None and cursor is not owner:
            if cursor.get('id') in moved_ids: nested_in_moving = True
            cursor = cursor.getparent()
        if not nested_in_moving:
            process.append(element)
            reference = element.get('dataObjectRef')
            if reference and reference in by_id and by_id[reference].getparent() is owner: process.append(by_id[reference])
    for lane in lanes: lane_set.append(lane)
    # Remove now-empty laneSet shells; source participants/processes are retained.
    for owner in old_processes:
        for shell in [*owner.iter(tag('laneSet')), *owner.iter(tag('childLaneSet'))]:
            if not list(shell): shell.getparent().remove(shell)
    def owner_id(ref):
        e = by_id.get((ref or '').split(':')[-1])
        owner = ancestor(e, 'process')
        return owner.get('id') if owner is not None else None
    for flow in list(root.iter(tag('sequenceFlow'))):
        source_owner, target_owner = owner_id(flow.get('sourceRef')), owner_id(flow.get('targetRef'))
        if process_id not in (source_owner, target_owner): continue
        if source_owner == target_owner:
            if ancestor(flow, 'process') is not process: process.append(flow)
            continue
        flow_id = flow.get('id')
        source = by_id.get((flow.get('sourceRef') or '').split(':')[-1])
        if any(c.tag not in {tag('documentation'),tag('extensionElements')} for c in flow) or any(k not in {'id','name','sourceRef','targetRef'} and not k.startswith('{') for k in flow.attrib) or (source is not None and source.get('default') == flow_id):
            raise BpmnDomainError('bpmn_sequence_properties_incompatible', f'Connector {flow.get("name") or flow_id} has sequence-only properties; remove or reassign them before moving lanes')
        flow.tag = tag('messageFlow')
        collaboration.append(flow)
        for ref in list(root.iter()):
            if ref.tag in {tag('incoming'),tag('outgoing')} and (ref.text or '').split(':')[-1] == flow_id: ref.getparent().remove(ref)
    # Process-level associations follow their endpoints or the collaboration.
    for flow in list(root.iter(tag('association'))):
        a,b=owner_id(flow.get('sourceRef')),owner_id(flow.get('targetRef'))
        if process_id in (a,b): (process if a==b else collaboration).append(flow)
    shapes = {s.get('bpmnElement').split(':')[-1]:s for s in plane.findall(clark(DI,'BPMNShape'))}
    offsets = {}
    for geometry in operation.shapes:
        identity = xml_id(geometry.semantic_node_key)
        if geometry.semantic_node_key == document.process.key: continue  # inferred canvas envelope
        shape = shapes.get(identity)
        if shape is None:
            if identity != operation.pool_key: raise BpmnDomainError('bpmn_pool_shape_missing', f'No diagram shape for {identity}')
            shape = etree.SubElement(plane,clark(DI,'BPMNShape'),id=fresh('Shape'),bpmnElement=identity,isHorizontal='true')
            shapes[identity]=shape
        bounds=shape.find(clark(DC,'Bounds'))
        if bounds is None: bounds=etree.SubElement(shape,clark(DC,'Bounds'))
        old_x,old_y=float(bounds.get('x',geometry.x)),float(bounds.get('y',geometry.y))
        offsets[identity]=(geometry.x-old_x,geometry.y-old_y)
        for field in ('x','y','width','height'): bounds.set(field,str(getattr(geometry,field)))
        for label_bounds in shape.findall('.//'+clark(DI,'BPMNLabel')+'/'+clark(DC,'Bounds')):
            label_bounds.set('x',str(float(label_bounds.get('x'))+geometry.x-old_x)); label_bounds.set('y',str(float(label_bounds.get('y'))+geometry.y-old_y))
    if operation.pool_key not in shapes:
        raise BpmnDomainError('bpmn_pool_geometry_required', 'Supply the new pool diagram bounds')
    if original_participant is not None:
        remaining=[]
        for identity,shape in shapes.items():
            if owner_id(identity)==primary.get('id'):
                b=shape.find(clark(DC,'Bounds'))
                if b is not None: remaining.append(tuple(float(b.get(k)) for k in ('x','y','width','height')))
        pool_bounds=shapes[operation.pool_key].find(clark(DC,'Bounds'))
        x=min((b[0] for b in remaining),default=float(pool_bounds.get('x')))-12
        y=min((b[1] for b in remaining),default=float(pool_bounds.get('y'))+float(pool_bounds.get('height'))+96)-60
        width=max(400,max((b[0]+b[2] for b in remaining),default=x+400)-x+12)
        height=max(180,max((b[1]+b[3] for b in remaining),default=y+180)-y+12)
        s=shapes.get(original_participant.get('id'))
        if s is None: s=etree.SubElement(plane,clark(DI,'BPMNShape'),id=fresh('Shape'),bpmnElement=original_participant.get('id'),isHorizontal='true')
        bounds=s.find(clark(DC,'Bounds'))
        if bounds is None: bounds=etree.SubElement(s,clark(DC,'Bounds'))
        for key,value in dict(x=x,y=y,width=width,height=height).items(): bounds.set(key,str(value))
    for edge in plane.findall(clark(DI,'BPMNEdge')):
        flow=by_id.get(edge.get('bpmnElement','').split(':')[-1])
        if flow is None: continue
        a=offsets.get(flow.get('sourceRef'),(0,0)); b=offsets.get(flow.get('targetRef'),(0,0))
        points=edge.findall(clark(DD,'waypoint'))
        translated=[]
        for i,point in enumerate(points):
            w=i/max(1,len(points)-1)
            translated.append((float(point.get('x'))+a[0]*(1-w)+b[0]*w, float(point.get('y'))+a[1]*(1-w)+b[1]*w))
        routed=[]
        for point in translated:
            if routed and abs(routed[-1][0]-point[0]) > .01 and abs(routed[-1][1]-point[1]) > .01:
                routed.append((point[0],routed[-1][1]))
            routed.append(point)
        if routed != [(float(p.get('x')),float(p.get('y'))) for p in points]:
            for p in points: edge.remove(p)
            for i,(x,y) in enumerate(routed): edge.insert(i,etree.Element(clark(DD,'waypoint'),x=str(x),y=str(y)))
    return parse_bpmn_normative_document(etree.tostring(root,encoding='UTF-8'),import_catalog=catalog)
