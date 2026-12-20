"""Project existing DI coordinate edits without rebuilding unchanged semantics."""
from __future__ import annotations

from .normative_codec import _only_di_geometry_changed
from .normative_document import BpmnNormativeDocumentV1
from .schemas import BpmnDiagramEdgeSpec, BpmnDiagramShapeSpec, BpmnPoint, BpmnProcessDocument, BpmnNormativeProjectionBinding
from .standard_import import _Bounds, _nearest_anchor_offset, _nearest_port


def project_existing_di_edit(document: BpmnProcessDocument, authority: BpmnNormativeDocumentV1) -> BpmnProcessDocument | None:
    """Use the same geometry rules as the full projector for simple Process views.

    Semantic edits, collaborations and activity-owned IO retain the full
    projector. Every accepted fast result has an exact coordinate-only proof.
    """
    selection = document.normative_projection_selection
    if (document.normative_document is None or document.diagram is None or selection is None
        or selection.collaboration_occurrence_key is not None or document.pools or document.conversations
        or document.conversation_links or any(flow.flow_kind != "sequence" for flow in document.flows)
        or any(node.io_owner_key for node in document.nodes)
        or authority.di_root_keys != [selection.diagram_occurrence_key]
        or not _only_di_geometry_changed(document.normative_document, authority)):
        return None
    by_key = {item.key: item for item in authority.occurrences}
    bounds = {}
    points = {}
    point_positions = {}
    old_point_bindings = {(b.native_key, b.ordinal): b for b in document.normative_projection_bindings if b.native_kind == "waypoint"}
    try:
        projection_bindings = [b for b in document.normative_projection_bindings if b.native_kind != "waypoint"]
        for binding in tuple(projection_bindings):
            if binding.native_kind not in {"bounds", "edge"}:
                continue
            occurrence = by_key[binding.occurrence_key]
            if binding.native_kind == "bounds":
                values = {a.name.local_name: float(a.value.lexical) for a in occurrence.attributes
                          if not a.name.namespace and a.name.local_name in {"x", "y", "width", "height"}}
                bounds[binding.native_key] = _Bounds(values["x"], values["y"], values["width"], values["height"])
            elif binding.native_kind == "edge":
                for child_key in occurrence.child_keys:
                    child = by_key[child_key]
                    if child.name.clark_name != "{http://www.omg.org/spec/DD/20100524/DI}waypoint":
                        continue
                    values = {a.name.local_name: float(a.value.lexical) for a in child.attributes if not a.name.namespace}
                    ordinal = len(points.setdefault(binding.native_key, []))
                    position = (values["x"], values["y"])
                    points[binding.native_key].append(position)
                    point_positions[child.key] = position
                    existing = old_point_bindings.get((binding.native_key, ordinal))
                    projection_bindings.append(existing if existing is not None and existing.occurrence_key == child.key else BpmnNormativeProjectionBinding(native_kind="waypoint", native_key=binding.native_key, occurrence_key=child.key, ordinal=ordinal))
        shapes = []
        for shape in document.diagram.shapes:
            if shape.shape_kind == "canvas_root":
                continue
            geometry = bounds[shape.key]
            changes = {key: getattr(geometry, key) for key in ("x", "y", "width", "height")}
            shapes.append(shape if all(getattr(shape, k) == v for k, v in changes.items())
                          else BpmnDiagramShapeSpec.model_validate({**shape.model_dump(), **changes}))
        extent_x = [value for geometry in bounds.values() for value in (geometry.x, geometry.x + geometry.width)]
        extent_y = [value for geometry in bounds.values() for value in (geometry.y, geometry.y + geometry.height)]
        # Full projection also encloses external labels and every authored edge point.
        descendants = set()
        pending = [selection.diagram_occurrence_key]
        while pending:
            key = pending.pop()
            descendants.add(key)
            pending.extend(by_key[key].child_keys)
        for occurrence in authority.occurrences:
            if occurrence.key not in descendants:
                continue
            parent = by_key.get(occurrence.parent_key or "")
            if parent is None:
                continue
            is_label = (occurrence.name.clark_name == "{http://www.omg.org/spec/DD/20100524/DC}Bounds"
                        and parent.name.clark_name == "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNLabel")
            is_point = (occurrence.name.clark_name == "{http://www.omg.org/spec/DD/20100524/DI}waypoint"
                        and parent.name.clark_name == "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNEdge")
            if is_label or is_point:
                position = point_positions.get(occurrence.key) if is_point else None
                values = None if position is not None else {a.name.local_name: float(a.value.lexical) for a in occurrence.attributes if not a.name.namespace}
                extent_x.append(position[0] if position is not None else values["x"])
                extent_y.append(position[1] if position is not None else values["y"])
                if is_label:
                    extent_x.append(values["x"] + values["width"])
                    extent_y.append(values["y"] + values["height"])
        root_shape = next(shape for shape in document.diagram.shapes if shape.shape_kind == "canvas_root")
        root_changes = {"x": min(extent_x) - 24, "y": min(extent_y) - 24,
                        "width": max(360, max(extent_x) - min(extent_x) + 48),
                        "height": max(240, max(extent_y) - min(extent_y) + 48)}
        root_shape = BpmnDiagramShapeSpec.model_validate({**root_shape.model_dump(), **root_changes})
        # Preserve the original deterministic shape order.
        shapes_by_key = {shape.key: shape for shape in shapes}
        shapes_by_key[root_shape.key] = root_shape
        shapes = [shapes_by_key[shape.key] for shape in document.diagram.shapes]
        flows = {flow.key: flow for flow in document.flows}
        old_shapes = {shape.key: shape for shape in document.diagram.shapes}
        edges = []
        for edge in document.diagram.edges:
            flow = flows[edge.key]
            route = points[edge.key]
            if len(route) < 2:
                return None
            if (shapes_by_key[flow.source_key] is old_shapes[flow.source_key]
                and shapes_by_key[flow.target_key] is old_shapes[flow.target_key]
                and edge.source_point is not None and edge.target_point is not None
                and (edge.source_point.x, edge.source_point.y) == route[0]
                and (edge.target_point.x, edge.target_point.y) == route[-1]
                and len(edge.waypoints) == len(route) - 2
                and all((point.x, point.y) == position for point, position in zip(edge.waypoints, route[1:-1]))):
                edges.append(edge)
                continue
            source_bounds, target_bounds = bounds[flow.source_key], bounds[flow.target_key]
            source_port, target_port = _nearest_port(route[0], source_bounds), _nearest_port(route[-1], target_bounds)
            edges.append(BpmnDiagramEdgeSpec(
                key=edge.key, edge_kind=edge.edge_kind, source_port=source_port, target_port=target_port,
                source_offset=_nearest_anchor_offset(route[0], source_bounds, source_port),
                target_offset=_nearest_anchor_offset(route[-1], target_bounds, target_port),
                source_point=BpmnPoint(x=route[0][0], y=route[0][1]), target_point=BpmnPoint(x=route[-1][0], y=route[-1][1]),
                waypoints=[BpmnPoint(x=x, y=y) for x, y in route[1:-1]],
                routing="smoothstep" if all(a[0] == b[0] or a[1] == b[1] for a, b in zip(route, route[1:])) else "straight",
            ))
        edge_by_key = {edge.key: edge for edge in edges}
        updated_flows = []
        for flow in document.flows:
            edge = edge_by_key[flow.key]
            changes = {key: getattr(edge, key) for key in ("source_port", "target_port", "source_offset", "target_offset")}
            updated_flows.append(flow if all(getattr(flow, key) == value for key, value in changes.items()) else flow.model_copy(update=changes))
        process = type(document.process).model_validate({**document.process.model_dump(),
            "x": root_changes["x"], "y": root_changes["y"], "minimum_width": root_changes["width"], "minimum_height": root_changes["height"]})
        return document.model_copy(update={"process": process, "flows": updated_flows,
            "diagram": document.diagram.model_copy(update={"shapes": shapes, "edges": edges}),
            "normative_projection_bindings": projection_bindings, "normative_document": authority})
    except (KeyError, ValueError, StopIteration):
        # Unrepresented DI anchors always go through the complete projector.
        return None
