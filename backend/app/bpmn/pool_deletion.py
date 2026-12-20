"""Identity-preserving deletion of a BPMN participant pool."""
from __future__ import annotations

from uuid import uuid4

from lxml import etree

from .normative_authoring_contract import BpmnPublicDeletePoolV1
from .normative_codec import (
    normative_import_catalog,
    parse_bpmn_normative_document,
    safe_bpmn_xml_root,
    serialize_bpmn_normative_document,
)
from .schemas import BpmnDomainError, BpmnProcessDocument
from .xsd_registry import BPMN_MODEL_NS, clark

DI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DD = "http://www.omg.org/spec/DD/20100524/DI"


def delete_normative_pool(
    document: BpmnProcessDocument,
    operation: BpmnPublicDeletePoolV1,
):
    authority = document.normative_document
    if authority is None:
        raise BpmnDomainError("bpmn_normative_authority_missing", "This process has no canonical authority")
    pool = next((item for item in document.pools if item.key == operation.semantic_pool_key), None)
    if pool is None:
        raise BpmnDomainError("bpmn_pool_not_found", "The BPMN pool no longer exists")

    catalog = normative_import_catalog(authority)
    root = safe_bpmn_xml_root(serialize_bpmn_normative_document(authority, import_catalog=catalog))
    by_id = {element.get("id"): element for element in root.iter() if element.get("id")}
    occurrences = {item.key: item for item in authority.occurrences}
    bindings = {
        (binding.native_kind, binding.native_key): occurrences[binding.occurrence_key].xml_id
        for binding in document.normative_projection_bindings
        if binding.occurrence_key in occurrences
    }

    def xml_id(key: str, kinds: tuple[str, ...]) -> str | None:
        return next((bindings.get((kind, key)) for kind in kinds if bindings.get((kind, key))), None)

    pool_xml_id = xml_id(pool.key, ("pool", "participant"))
    participant = by_id.get(pool_xml_id)
    if participant is None or participant.tag != clark(BPMN_MODEL_NS, "participant"):
        raise BpmnDomainError("bpmn_pool_binding_invalid", "The BPMN pool has no unique participant identity")
    process_ref = (participant.get("processRef") or "").split(":")[-1]
    pool_process = by_id.get(process_ref) if process_ref else None
    if operation.keep_contents and pool_process is None:
        raise BpmnDomainError("bpmn_pool_black_box", "This pool has no child content to keep")

    primary_process_id = document.process.process_element_id or xml_id(document.process.key, ("process",))
    primary_process = by_id.get(primary_process_id)
    if operation.keep_contents and (primary_process is None or primary_process.tag != clark(BPMN_MODEL_NS, "process")):
        raise BpmnDomainError("bpmn_primary_process_missing", "The owning BPMN process could not be identified")

    pool_member_ids = {
        element.get("id")
        for element in (pool_process.iter() if pool_process is not None else [])
        if element.get("id")
    }
    pool_member_ids.add(participant.get("id"))
    removed_flow_ids: set[str] = set()

    collaboration = participant.getparent()
    if operation.keep_contents:
        assert pool_process is not None and primary_process is not None
        lane_set_tag = clark(BPMN_MODEL_NS, "laneSet")
        target_lane_set = next((child for child in primary_process if child.tag == lane_set_tag), None)
        shape_by_target = {
            (item.get("bpmnElement") or "").split(":")[-1]: item
            for item in root.iter(clark(DI, "BPMNShape"))
        }
        existing_lane_bounds = [
            bounds
            for child in (target_lane_set if target_lane_set is not None else [])
            if child.tag == clark(BPMN_MODEL_NS, "lane")
            and (shape := shape_by_target.get(child.get("id"))) is not None
            and (bounds := shape.find(clark(DC, "Bounds"))) is not None
        ]
        pool_lane_keys = {lane.key for lane in document.lanes if lane.pool_key == pool.key}
        root_lane_keys = {
            lane.key for lane in document.lanes
            if lane.key in pool_lane_keys and not lane.parent_lane_key
        }
        lane_elements = [
            by_id[lane_id]
            for key in root_lane_keys
            if (lane_id := xml_id(key, ("lane",))) in by_id
        ]
        moved_lane_bounds = [
            bounds
            for lane in lane_elements
            if (shape := shape_by_target.get(lane.get("id"))) is not None
            and (bounds := shape.find(clark(DC, "Bounds"))) is not None
        ]
        if existing_lane_bounds and moved_lane_bounds:
            target_x = float(existing_lane_bounds[0].get("x"))
            target_width = float(existing_lane_bounds[0].get("width"))
            target_y = max(float(bounds.get("y")) + float(bounds.get("height")) for bounds in existing_lane_bounds)
            moved_x = float(moved_lane_bounds[0].get("x"))
            moved_y = min(float(bounds.get("y")) for bounds in moved_lane_bounds)
            dx, dy = target_x - moved_x, target_y - moved_y
            for identity in pool_member_ids - {participant.get("id"), process_ref}:
                shape = shape_by_target.get(identity)
                bounds = shape.find(clark(DC, "Bounds")) if shape is not None else None
                if bounds is None:
                    continue
                bounds.set("x", str(float(bounds.get("x")) + dx))
                bounds.set("y", str(float(bounds.get("y")) + dy))
                for label_bounds in shape.findall(".//" + clark(DI, "BPMNLabel") + "/" + clark(DC, "Bounds")):
                    label_bounds.set("x", str(float(label_bounds.get("x")) + dx))
                    label_bounds.set("y", str(float(label_bounds.get("y")) + dy))
            for edge in root.iter(clark(DI, "BPMNEdge")):
                flow = by_id.get((edge.get("bpmnElement") or "").split(":")[-1])
                if flow is None:
                    continue
                source_moved = (flow.get("sourceRef") or "").split(":")[-1] in pool_member_ids
                target_moved = (flow.get("targetRef") or "").split(":")[-1] in pool_member_ids
                points = edge.findall(clark(DD, "waypoint"))
                for index, point in enumerate(points):
                    weight = 1 if source_moved and target_moved else (1 - index / max(1, len(points) - 1) if source_moved else index / max(1, len(points) - 1) if target_moved else 0)
                    point.set("x", str(float(point.get("x")) + dx * weight))
                    point.set("y", str(float(point.get("y")) + dy * weight))
                routed: list[tuple[float, float]] = []
                for point in points:
                    value = (float(point.get("x")), float(point.get("y")))
                    if routed and abs(routed[-1][0] - value[0]) > .01 and abs(routed[-1][1] - value[1]) > .01:
                        routed.append((value[0], routed[-1][1]))
                    routed.append(value)
                if len(routed) != len(points):
                    for point in points:
                        edge.remove(point)
                    for index, (x, y) in enumerate(routed):
                        edge.insert(index, etree.Element(clark(DD, "waypoint"), x=str(x), y=str(y)))
            for bounds in moved_lane_bounds:
                bounds.set("x", str(target_x))
                bounds.set("width", str(target_width))
        if lane_elements and target_lane_set is None:
            target_lane_set = etree.Element(lane_set_tag, id=f"LaneSet_{uuid4().hex}")
            insertion = next((index for index, child in enumerate(primary_process)
                              if etree.QName(child).localname not in {
                                  "documentation", "extensionElements", "auditing", "monitoring", "property",
                              }), len(primary_process))
            primary_process.insert(insertion, target_lane_set)
        for lane in lane_elements:
            assert target_lane_set is not None
            target_lane_set.append(lane)

        metadata_tags = {"documentation", "extensionElements", "auditing", "monitoring", "laneSet"}
        for child in list(pool_process):
            if etree.QName(child).localname not in metadata_tags:
                primary_process.append(child)

        if collaboration is not None:
            for flow in list(collaboration):
                if flow.tag != clark(BPMN_MODEL_NS, "messageFlow"):
                    continue
                source = (flow.get("sourceRef") or "").split(":")[-1]
                target = (flow.get("targetRef") or "").split(":")[-1]
                if source not in pool_member_ids and target not in pool_member_ids:
                    continue
                other = target if source in pool_member_ids else source
                other_element = by_id.get(other)
                cursor = other_element
                while cursor is not None and cursor.tag != clark(BPMN_MODEL_NS, "process"):
                    cursor = cursor.getparent()
                if other in pool_member_ids or cursor is primary_process:
                    flow.tag = clark(BPMN_MODEL_NS, "sequenceFlow")
                    flow.attrib.pop("messageRef", None)
                    primary_process.append(flow)
    else:
        if collaboration is not None:
            for flow in list(collaboration):
                if flow.tag != clark(BPMN_MODEL_NS, "messageFlow"):
                    continue
                source = (flow.get("sourceRef") or "").split(":")[-1]
                target = (flow.get("targetRef") or "").split(":")[-1]
                if source in pool_member_ids or target in pool_member_ids:
                    if flow.get("id"):
                        removed_flow_ids.add(flow.get("id"))
                    collaboration.remove(flow)

    plane = next(root.iter(clark(DI, "BPMNPlane")), None)
    if plane is not None:
        primary_participant_id = document.process.primary_participant_id or xml_id(document.process.key, ("participant",))
        if not primary_participant_id and primary_process_id:
            primary_participant = next((item for item in root.iter(clark(BPMN_MODEL_NS, "participant"))
                                        if (item.get("processRef") or "").split(":")[-1] == primary_process_id), None)
            primary_participant_id = primary_participant.get("id") if primary_participant is not None else None
        if operation.keep_contents and primary_participant_id:
            primary_shape = next((item for item in plane.findall(clark(DI, "BPMNShape"))
                                  if (item.get("bpmnElement") or "").split(":")[-1] == primary_participant_id), None)
            primary_bounds = primary_shape.find(clark(DC, "Bounds")) if primary_shape is not None else None
            moved_bounds = [
                bounds
                for item in plane.findall(clark(DI, "BPMNShape"))
                if (item.get("bpmnElement") or "").split(":")[-1] in pool_member_ids
                and (bounds := item.find(clark(DC, "Bounds"))) is not None
            ]
            if primary_bounds is not None and moved_bounds:
                all_bounds = [primary_bounds, *moved_bounds]
                left = min(float(bounds.get("x")) for bounds in all_bounds)
                top = min(float(bounds.get("y")) for bounds in all_bounds)
                right = max(float(bounds.get("x")) + float(bounds.get("width")) for bounds in all_bounds)
                bottom = max(float(bounds.get("y")) + float(bounds.get("height")) for bounds in all_bounds)
                primary_bounds.set("x", str(left))
                primary_bounds.set("y", str(top))
                primary_bounds.set("width", str(right - left))
                primary_bounds.set("height", str(bottom - top))
        removed_elements = ({participant.get("id")} if operation.keep_contents else pool_member_ids)
        removed_elements.update(removed_flow_ids)
        for diagram_item in list(plane):
            target = (diagram_item.get("bpmnElement") or "").split(":")[-1]
            if target in removed_elements:
                plane.remove(diagram_item)

    if collaboration is not None:
        collaboration.remove(participant)
    if pool_process is not None and pool_process.getparent() is not None:
        pool_process.getparent().remove(pool_process)

    return parse_bpmn_normative_document(
        etree.tostring(root, encoding="UTF-8"),
        import_catalog=catalog,
    )
