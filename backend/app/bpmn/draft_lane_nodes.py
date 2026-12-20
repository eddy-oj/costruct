"""Create a lane partition without rewriting existing semantic elements."""
from lxml import etree

MODEL='http://www.omg.org/spec/BPMN/20100524/MODEL'


def lane_set(owner, semantic_key, *, owner_xml_id=None, owner_lane_set_ordinal=None):
    """Return the existing partition or insert one at its BPMN schema position."""
    child_lane=owner.tag==f'{{{MODEL}}}lane'
    tag=f'{{{MODEL}}}'+('childLaneSet' if child_lane else 'laneSet')
    partitions=owner.findall(tag)
    if owner_xml_id is not None:
        exact=next((item for item in partitions if item.get('id')==owner_xml_id),None)
        if exact is not None:return exact
    if owner_lane_set_ordinal is not None and owner_lane_set_ordinal<len(partitions):return partitions[owner_lane_set_ordinal]
    if owner_xml_id is None and owner_lane_set_ordinal is None and partitions:return partitions[0]
    root=owner.getroottree().getroot()
    used={node.get('id') for node in root.iter() if node.get('id')}
    if owner_xml_id is not None and owner_xml_id in used:
        from .schemas import BpmnDomainError
        raise BpmnDomainError('bpmn_element_binding_invalid','The original lane partition identity belongs to a different owner')
    identity=owner_xml_id or 'LaneSet_'+semantic_key;number=1
    while identity in used:
        identity='LaneSet_'+semantic_key+'_'+str(number);number+=1
    partition=etree.Element(tag,id=identity)
    if child_lane:owner.append(partition)
    else:
        # tProcess/tSubProcess place laneSet after activity/process settings,
        # before flowElements. Keep unknown extensions in their original place.
        prefix={'documentation','extensionElements','supportedInterfaceRef','ioSpecification',
            'ioBinding','auditing','monitoring','property','laneSet'}
        at=0
        for child in owner:
            if not isinstance(child.tag,str) or etree.QName(child).namespace!=MODEL or etree.QName(child).localname not in prefix:break
            at+=1
        owner.insert(at,partition)
    return partition


def append_lane_reference(lane,semantic_id,native_id,lane_native_id,draft):
    archive=draft.archived_nodes.get(lane_native_id,{})
    for reference in archive.get('lane_references',[]):
        if native_id in reference['targets'] and all(target in draft.final_rows['nodes'] for target in reference['targets']):return
    reference=etree.Element(f'{{{MODEL}}}flowNodeRef');reference.text=semantic_id
    children=lane.find(f'{{{MODEL}}}childLaneSet')
    lane.insert(lane.index(children) if children is not None else len(lane),reference)
