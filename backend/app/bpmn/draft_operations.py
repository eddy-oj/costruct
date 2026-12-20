"""Compile common draft intents to scoped, recoverable native row changes.

Clients describe an edit; they never supply database rows or recovery images.
These operations deliberately do not parse or rewrite normative XML.
"""
import json
from uuid import UUID

from .draft_journal import NODE_FIELDS, EDGE_FIELDS, canonical_draft_json, load_draft_projection
from .normative_authoring_contract import (
    BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1, BpmnPublicRewireFlowV1, BpmnPublicRemoveElementV1, BpmnPublicCreateFlowV1, BpmnPublicCreateNodeV1, BpmnPublicRestoreNodeV1,
    BpmnPublicMoveDiShapeV1, BpmnPublicSetDiEdgeRouteV1, BpmnPublicTranslateDiAggregateV1, BpmnPublicDetachBoundaryEventV1,
)
from .schemas import BpmnDomainError
from .draft_row_image import _DraftRowImage
from .canvas_query import CanvasReadRow


def _unsupported(message):
    return BpmnDomainError("bpmn_draft_operation_unsupported", message)


def _json(value):
    return json.loads(canonical_draft_json(value))



def normalize_draft_operations(operations):
    """Ignore empty, inapplicable form defaults without losing real edits.

    Preserve applicable clears and every nonempty assignment. The signed
    draft stores these effective intents, so replay and Validate agree. Do not
    mutate caller-owned DTOs or change canonical authoring request parsing.
    """
    result=[];changed=False
    for operation in operations:
        if not isinstance(operation,BpmnPublicEditElementV1):
            result.append(operation);continue
        inactive=set()
        if operation.node_type!='bpmnLane':
            inactive.update(('actor_binding','actor_binding_source_revision_id'))
        if operation.node_type!='bpmnContainer':
            inactive.update(('view_binding','primary_participant_name','catalogue_binding'))
        ignored={field for field in inactive & operation.model_fields_set if getattr(operation,field) is None}
        if not ignored:
            result.append(operation);continue
        payload=operation.model_dump(mode='json',exclude_unset=True)
        for field in ignored:payload.pop(field,None)
        result.append(type(operation).model_validate(payload));changed=True
    return result if changed else operations


async def compile_draft_operations(session, *, base, operations, _verified_native_state=None, _actor_id=None, _restore_only=False, _translation_scopes=None):
    """Return exact before/after images for a typed sequence, without writing.

    Actor and AI assignments, process views and participant labels are draft
    values. Other structural and binding actions cannot be silently dropped.
    """
    from ..model_objects import unique_model_object_name, load_project_model_object_names
    operations=normalize_draft_operations(operations)
    state = _verified_native_state if _verified_native_state is not None else await load_draft_projection(session, base)
    from .actor_catalogue import resolve_actor_draft_operations
    operations=await resolve_actor_draft_operations(session,base.project_id,operations,
        current_bindings={key:row.payload.get("bpmn_actor_binding") for key,row in state.nodes_by_key.items()},user_id=_actor_id)
    creation_count=sum(isinstance(operation,BpmnPublicCreateNodeV1) for operation in operations)
    # Actor resolution can create catalogue entries; take the name snapshot
    # afterwards so new nodes respect those entries too.
    name_index = (await load_project_model_object_names(session, project_id=base.project_id)
        if creation_count>1 or sum(isinstance(operation,BpmnPublicEditElementV1) for operation in operations)>1 else None)
    from .draft_recovery_batch import load_recovery_batch
    recovery=await load_recovery_batch(session,base,operations)
    if _restore_only:
        from .draft_restore_bundle import require_signed_restoration
        require_signed_restoration(recovery, operations)
    before, after = {}, {}
    new_model_ids=set()
    node_keys = dict(state.nodes_by_key)
    model_rows = dict(state.model_objects_by_id)
    edges = dict(state.edges_by_key)
    from .draft_flow_creation import FlowCreationIndex
    flow_index = FlowCreationIndex(edges) if any(isinstance(op,BpmnPublicCreateFlowV1) for op in operations) else None
    node_by_id = {str(node.id): node for node in node_keys.values()}
    node_by_id[str(state.process.id)] = state.process
    from .draft_node_creation import prepare_node_creation_batch
    creation_batch=(await prepare_node_creation_batch(session,operations=operations,nodes=node_keys,names=name_index)
        if creation_count>1 else None)

    def touch(section, row, fields):
        key = str(row["id"])
        if key not in after.setdefault(section, {}):
            original = _DraftRowImage({field: row.get(field) for field in fields})
            before.setdefault(section, {})[key] = original
            after[section][key] = _json(original)
            if "revision" in fields:
                after[section][key]["revision"] += 1
        return after[section][key]

    def node(key):
        found = node_keys.get(key)
        if found is None or after.get("nodes",{}).get(str(found.id),found) is None:
            raise BpmnDomainError("bpmn_element_not_found", "This BPMN element no longer exists")
        if found.hidden:
            raise BpmnDomainError("bpmn_element_protected", "Show this element before editing it")
        return found

    def edge(key):
        found = edges.get(key)
        if found is None or after.get("edges", {}).get(str(found.id), found) is None:
            raise BpmnDomainError("bpmn_flow_not_found", "This BPMN connector no longer exists")
        if (found.style or {}).get("hidden"):
            raise BpmnDomainError("bpmn_element_protected", "Show this connector before editing it")
        return found

    def geometry(row):
        return after.get("nodes", {}).get(str(row.id), row)

    def route(operation, *, manual=None):
        from types import SimpleNamespace
        from .normative_public_operations import (
            _shape_anchor_point, _expand_elbow_route, _without_serialized_duplicate_points,
        )
        item = edge(operation.semantic_edge_key)
        current_edge = after.get("edges", {}).get(str(item.id), item)
        source = node_by_id.get(str(current_edge["source_node_id"]))
        target = node_by_id.get(str(current_edge["target_node_id"]))
        if source is None or target is None:
            raise BpmnDomainError("bpmn_flow_endpoint_missing", "This connector needs two elements in its process")

        def anchor(row, side, offset):
            shape = geometry(row)
            return _shape_anchor_point(SimpleNamespace(**{key: shape[key] for key in ("x", "y", "width", "height")}),
                                      side, float(offset), node_type=shape["node_type"])

        source_point = anchor(source, operation.source_side, operation.source_offset)
        target_point = anchor(target, operation.target_side, operation.target_offset)
        target_offset = float(operation.target_offset)
        if source_point == target_point:
            target_offset += 0.01 if target_offset <= 0.98 else -0.01
            target_point = anchor(target, operation.target_side, target_offset)
        if operation.waypoints:
            points = _expand_elbow_route(source_point,
                [*((point.x, point.y) for point in operation.waypoints), target_point], preserve_anchors=True)
        elif (operation.source_side, operation.target_side) in {("top", "bottom"), ("bottom", "top")}:
            middle = (source_point[1] + target_point[1]) / 2
            points = _expand_elbow_route(source_point, [(source_point[0], middle), (target_point[0], middle), target_point])
        else:
            middle = (source_point[0] + target_point[0]) / 2
            points = _expand_elbow_route(source_point, [(middle, source_point[1]), (middle, target_point[1]), target_point])
        points = _without_serialized_duplicate_points(points)
        replacement = touch("edges", item, EDGE_FIELDS)
        replacement.update(source={"port": operation.source_side, "offset": float(operation.source_offset),
                                   "x": source_point[0], "y": source_point[1]},
                           target={"port": operation.target_side, "offset": target_offset,
                                   "x": target_point[0], "y": target_point[1]},
                           waypoints=[{"x": x, "y": y} for x, y in points[1:-1]], routing="smoothstep")
        if manual is not None:
            if manual:
                replacement["style"]["manualRoute"] = True
            else:
                replacement["style"].pop("manualRoute", None)

    def update_connected_routes(item, supplied=None):
        supplied = dict(supplied or {})
        for key, connected in edges.items():
            current_edge = after.get("edges", {}).get(str(connected.id), connected)
            if current_edge is None:
                continue
            if str(current_edge["source_node_id"]) != str(item.id) and str(current_edge["target_node_id"]) != str(item.id):
                continue
            intent = supplied.pop(key, None)
            if intent is None:
                from types import SimpleNamespace
                current = after.get("edges", {}).get(str(connected.id), connected)
                source, target = current["source"], current["target"]
                # Generated elbows are not new user anchors. Reusing them
                # on every drag creates ever longer connector routes.
                anchors = (current.get("waypoints") or []) if (current.get("style") or {}).get("manualRoute") else []
                intent = SimpleNamespace(semantic_edge_key=key,
                    source_side=source.get("port", "right"), source_offset=source.get("offset", 0.5),
                    target_side=target.get("port", "left"), target_offset=target.get("offset", 0.5),
                    waypoints=[SimpleNamespace(**point) for point in anchors])
                route(intent)
            else:
                # These routes accompany a shape drag; generated elbows
                # must retain the connector's existing manual/auto mode.
                route(intent)
        for intent in supplied.values():
            route(intent)

    def translated(value, delta):
        result = float(value) + float(delta)
        if not -10_000_000 <= result <= 10_000_000:
            raise BpmnDomainError("bpmn_di_aggregate_coordinate_out_of_range", "Keep the moved process within the supported canvas range")
        return result

    for operation_index,operation in enumerate(operations):
        if isinstance(operation, BpmnPublicTranslateDiAggregateV1):
            from .draft_geometry import aggregate_nodes
            from types import SimpleNamespace
            # Earlier operations may create, remove or reparent members. Use
            # that current plan while retaining the exact original before-images.
            live={}
            for key,item in node_keys.items():
                current=geometry(item)
                if current is None:continue
                if current is item:live[key]=item
                else:
                    parent=current.get('parent_node_id')
                    live[key]=CanvasReadRow({**current,'id':item.id,
                        'parent_node_id':UUID(str(parent)) if parent is not None else None})
            planned=SimpleNamespace(process=state.process,nodes_by_key=live)
            members = aggregate_nodes(planned, operation.semantic_root_key)
            root = members[operation.semantic_root_key]
            if operation.dx == 0 and operation.dy == 0:
                raise BpmnDomainError("bpmn_di_aggregate_translation_empty", "Move the container to a different position")
            if any(item.locked or item.hidden or item.layer_index != root.layer_index for item in members.values()):
                raise BpmnDomainError("bpmn_element_protected", "Unlock and show the complete group before moving it")
            moved_ids = {str(item.id) for item in members.values()}
            internal_edges=[]
            for item in members.values():
                current = geometry(item)
                replacement = touch("nodes", item, NODE_FIELDS)
                replacement.update(x=translated(current["x"], operation.dx), y=translated(current["y"], operation.dy))
            for edge_key, item in edges.items():
                current_edge = after.get("edges", {}).get(str(item.id), item)
                if current_edge is None:
                    continue
                source_moved = str(current_edge["source_node_id"]) in moved_ids
                target_moved = str(current_edge["target_node_id"]) in moved_ids
                if not source_moved and not target_moved:
                    continue
                if (item.style or {}).get("locked") or (item.style or {}).get("hidden"):
                    raise BpmnDomainError("bpmn_element_protected", "Unlock and show the affected connectors before moving this group")
                replacement = touch("edges", item, EDGE_FIELDS)
                if source_moved and target_moved:
                    internal_edges.append(edge_key)
                    for endpoint in ("source", "target"):
                        position = dict(replacement[endpoint] or {})
                        if "x" in position:position["x"] = translated(position["x"], operation.dx)
                        if "y" in position:position["y"] = translated(position["y"], operation.dy)
                        replacement[endpoint] = position
                    replacement["waypoints"] = [{**point, "x": translated(point["x"], operation.dx),
                        "y": translated(point["y"], operation.dy)} for point in replacement["waypoints"]]
                else:
                    # Keep authored bends fixed when only one endpoint moves;
                    # regenerate automatic elbows once against final group bounds.
                    from types import SimpleNamespace
                    source, target = replacement["source"], replacement["target"]
                    anchors = replacement["waypoints"] if replacement["style"].get("manualRoute") else []
                    route(SimpleNamespace(semantic_edge_key=edge_key,
                        source_side=source.get("port","right"),source_offset=source.get("offset",.5),
                        target_side=target.get("port","left"),target_offset=target.get("offset",.5),
                        waypoints=[SimpleNamespace(**point) for point in anchors]))
            if _translation_scopes is not None:
                _translation_scopes[str(operation_index)]={'root_key':operation.semantic_root_key,'edge_keys':internal_edges}
        elif isinstance(operation, BpmnPublicDetachBoundaryEventV1):
            from .draft_boundary_events import detach_boundary_event
            item = node(operation.semantic_node_key)
            detach_boundary_event(item, operation, state=state, node=node, geometry=geometry, touch=touch)
            if item.model_object_id:
                model = model_rows[item.model_object_id]
                replacement = touch("model_objects", model,
                    ("id", "project_id", "object_type", "name", "metadata_values"))
                replacement["object_type"] = "bpmnIntermediateEvent"
                original_name = replacement["name"]
                candidate, suffix = original_name, 0
                planned = {row["name"].casefold() for key, row in after["model_objects"].items()
                    if key != str(item.model_object_id) and row["object_type"] == "bpmnIntermediateEvent"}
                while True:
                    available = await unique_model_object_name(session, project_id=base.project_id,
                        object_type="bpmnIntermediateEvent", name=candidate, exclude_model_object_id=item.model_object_id)
                    if available.casefold() not in planned:
                        replacement["name"] = available
                        break
                    suffix += 1
                    tail = f" ({suffix})"
                    candidate = original_name[:300-len(tail)].rstrip() + tail
            update_connected_routes(item)
        elif isinstance(operation, BpmnPublicEditElementV1):
            item = node(operation.semantic_node_key)
            if item.source_model_object_id:
                raise BpmnDomainError("bpmn_element_pinned", "Edit the source item before changing this linked element's meaning")
            current = geometry(item)
            kind = current["node_type"]
            structural = {"bpmnContainer", "bpmnPool", "bpmnLane"}
            if kind != operation.node_type and (kind in structural or operation.node_type in structural):
                raise BpmnDomainError("bpmn_structural_conversion_denied", "Processes, pools and lanes cannot change type")
            if (kind == "bpmnBoundaryEvent") != (operation.node_type == "bpmnBoundaryEvent"):
                raise BpmnDomainError("bpmn_boundary_conversion_denied", "Detach an attached boundary event before changing its element type")
            if (kind == "bpmnGroup") != (operation.node_type == "bpmnGroup"):
                raise BpmnDomainError("bpmn_group_conversion_denied", "A group cannot change into another element type")
            if operation.model_fields_set - {"kind", "semantic_node_key", "node_type", "name", "subtype", "actor_binding", "actor_binding_source_revision_id", "agent_binding", "view_binding", "primary_participant_name"}:
                raise _unsupported("This binding or participant change needs its dedicated draft compiler")
            if {"actor_binding","actor_binding_source_revision_id"} & operation.model_fields_set and kind!="bpmnLane":
                raise BpmnDomainError("bpmn_lane_actor_binding_invalid","Actor assignments belong to BPMN lanes")
            if "agent_binding" in operation.model_fields_set and operation.agent_binding is not None and operation.node_type not in {"bpmnTask", "bpmnSubProcess", "bpmnCallActivity"}:
                raise BpmnDomainError("bpmn_agent_activity_binding_invalid", "AI participation belongs to a task or subprocess")
            if {"view_binding", "primary_participant_name"} & operation.model_fields_set and kind != "bpmnContainer":
                raise BpmnDomainError("bpmn_process_view_binding_invalid", "Process settings belong to the process container")
            if kind != operation.node_type:
                if current["payload"].get("bpmn_financial_controls") and operation.node_type not in {"bpmnTask", "bpmnGateway"}:
                    raise BpmnDomainError("bpmn_element_controls_incompatible", "Remove or reassign this element's governance controls before changing its type")
                if operation.node_type != "bpmnTask" and any(
                    geometry(row)["node_type"] == "bpmnBoundaryEvent" and str(geometry(row)["parent_node_id"]) == str(item.id)
                    for row in node_keys.values()
                ):
                    raise BpmnDomainError("bpmn_element_boundary_incompatible", "Detach this task's boundary events before changing its type")
            name = operation.name.strip()
            # Blank names are retained as drafts; Validate can flag them later.
            replacement = touch("nodes", item, NODE_FIELDS)
            replacement["label"] = {**replacement["label"], "text": name}
            binding_values = {}
            for field, payload_key in (("actor_binding", "bpmn_actor_binding"),
                ("agent_binding", "bpmn_agent_activity_binding"), ("view_binding", "bpmn_process_view_binding")):
                if field not in operation.model_fields_set:
                    continue
                binding = getattr(operation, field)
                if field == "agent_binding":
                    from .binding_proposals import draft_agent_binding
                    binding = draft_agent_binding(binding, current["payload"].get(payload_key))
                binding_values[payload_key] = binding.model_dump(mode="json") if binding is not None else None
            if "primary_participant_name" in operation.model_fields_set:
                binding_values["bpmn_participant_name"] = (operation.primary_participant_name or "").strip()
            if operation.node_type == "bpmnGroup":
                # A group's visible label is its stage name (categoryValue).
                binding_values["bpmn_category_value"] = name or None
            if binding_values:
                payload = dict(replacement["payload"])
                for payload_key, value in binding_values.items():
                    if value is None:payload.pop(payload_key, None)
                    else:payload[payload_key] = value
                replacement["payload"] = payload
            subtype_field = {"bpmnTask": "bpmn_task_type", "bpmnGateway": "bpmn_gateway_type"}.get(operation.node_type)
            if operation.node_type.endswith("Event"):
                subtype_field = "bpmn_event_definition"
            default_subtype = {"bpmnTask": "task", "bpmnGateway": "exclusive"}.get(operation.node_type, "")
            current_subtype = (current["payload"].get(subtype_field) or default_subtype) if subtype_field else ""
            if current_subtype == "none" and subtype_field == "bpmn_event_definition":
                current_subtype = ""
            requested_subtype = operation.subtype or default_subtype
            if subtype_field is None and requested_subtype:
                raise BpmnDomainError("bpmn_element_subtype_invalid", "This element type has no subtype")
            if kind != operation.node_type or requested_subtype != current_subtype:
                payload = dict(replacement["payload"])
                for field in ("bpmn_task_type", "bpmn_gateway_type", "bpmn_event_definition"):
                    payload.pop(field, None)
                payload["bpmn_kind"] = operation.node_type.removeprefix("bpmn")[:1].lower() + operation.node_type.removeprefix("bpmn")[1:]
                if subtype_field:
                    payload[subtype_field] = requested_subtype
                replacement.update(node_type=operation.node_type, payload=payload)
                if kind != operation.node_type:
                    update_connected_routes(item)
            if item.model_object_id:
                model = model_rows[item.model_object_id]
                fields = ("id", "project_id", "object_type", "name", "metadata_values")
                replacement = touch("model_objects", model, fields)
                replacement["object_type"] = operation.node_type
                if binding_values:
                    metadata = dict(replacement["metadata_values"] or {})
                    for payload_key, value in binding_values.items():
                        if value is None:metadata.pop(payload_key, None)
                        else:metadata[payload_key] = value
                    replacement["metadata_values"] = metadata
                planned = {row["name"].casefold() for key, row in after["model_objects"].items()
                           if row is not None and key != str(item.model_object_id)}
                candidate, suffix = name, 0
                while True:
                    available = (name_index.available(operation.node_type,candidate,item.model_object_id)
                        if name_index is not None else await unique_model_object_name(session, project_id=base.project_id,
                            object_type=operation.node_type, name=candidate, exclude_model_object_id=item.model_object_id))
                    if available.casefold() not in planned:
                        replacement["name"] = available
                        break
                    suffix += 1
                    tail = f" ({suffix})"
                    candidate = name[:300-len(tail)].rstrip() + tail
        elif isinstance(operation, BpmnPublicRestoreNodeV1):
            from .draft_node_recovery import restore_node
            await restore_node(session,operation,base=base,state=state,node_keys=node_keys,node_by_id=node_by_id,
                model_rows=model_rows,before=before,after=after,geometry=geometry,recovery=recovery)
            if creation_batch is not None:
                creation_batch.record_order(after['nodes'][str(operation.client_node_id)]['sort_order'])
        elif isinstance(operation, BpmnPublicCreateNodeV1):
            from .draft_node_creation import create_node
            await create_node(session,operation,base=base,state=state,node_keys=node_keys,node_by_id=node_by_id,
                model_rows=model_rows,before=before,after=after,geometry=geometry,actor_id=_actor_id,new_model_ids=new_model_ids,_batch=creation_batch)
            from .draft_node_creation import catalogue_id
            new_model_ids.add(catalogue_id(operation.client_node_id))
        elif isinstance(operation, BpmnPublicCreateFlowV1):
            from .draft_flow_creation import create_flow
            await create_flow(session, operation, base=base, state=state, node=node, edges=edges,
                before=before, after=after, route=route, recovery=recovery,nodes_by_id=node_by_id,identity_index=flow_index)
        elif isinstance(operation, BpmnPublicRemoveElementV1):
            if operation.element_kind == "node":
                from .draft_node_deletion import remove_node
                await remove_node(session,operation,state=state,node_keys=node_keys,edges=edges,model_rows=model_rows,
                    after=after,touch=touch,geometry=geometry)
            else:
                from .draft_flow_deletion import remove_flow
                remove_flow(operation, state=state, edge=edge, after=after, touch=touch,nodes_by_id=node_by_id)
        elif isinstance(operation, BpmnPublicRewireFlowV1):
            from .draft_flow_reconnection import rewire_flow
            rewire_flow(operation, edge=edge, node=node, node_by_id=node_by_id,
                geometry=geometry, after=after, touch=touch, route=route)
        elif isinstance(operation, BpmnPublicEditFlowLabelV1):
            touch("edges", edge(operation.semantic_edge_key), EDGE_FIELDS)["label"] = operation.name
        elif isinstance(operation, BpmnPublicSetDiEdgeRouteV1):
            route(operation, manual=bool(operation.waypoints))
        elif isinstance(operation, BpmnPublicMoveDiShapeV1):
            item = node(operation.semantic_node_key)
            # Temporary process-frame geometry is a recoverable layout draft.
            # Explicit Validate can refit derived frames to their contents.
            if operation.target_lane_key is not None or "target_lane_key" in operation.model_fields_set:
                from .draft_lane_membership import move_lane_membership
                move_lane_membership(item, operation.target_lane_key, state=state,
                    node=node, geometry=geometry, touch=touch, nodes_by_id=node_by_id)
            replacement = touch("nodes", item, NODE_FIELDS)
            replacement.update(x=operation.x, y=operation.y, width=operation.width, height=operation.height)
            supplied = {intent.semantic_edge_key: intent for intent in operation.edge_routes}
            update_connected_routes(item, supplied)
        else:
            raise _unsupported("This operation does not yet have a recoverable native draft compiler")
    # Items created and removed within one batch have no persisted row.
    for section,rows in after.items():
        for key in list(rows):
            if before[section][key] is None and rows[key] is None:
                before[section].pop(key);rows.pop(key)
    return before, after
