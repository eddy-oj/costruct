"""Build the final signed draft state in memory before one canonical commit.

This is an internal input, never a public request format. The caller verifies
and locks the signed journal, captures its final rows, and reverses its changes
inside a savepoint. Canonical authoring still checks access, revisions, the full
candidate document, schema, references and exact native projection.
"""
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from uuid import UUID

from lxml import etree

from .element_edit import edit_normative_element
from .normative_authoring_contract import BpmnPublicEditElementV1, BpmnPublicEditFlowLabelV1, BpmnPublicTranslateDiAggregateV1, BpmnPublicRewireFlowV1
from .normative_codec import (safe_bpmn_xml_root, normative_import_catalog,
    BpmnNormativeDocumentError)
from .schemas import BpmnDomainError


@dataclass(frozen=True)
class DraftMaterialization:
    operations: tuple
    final_rows: dict
    touched: dict
    archived_flows: dict = field(default_factory=dict)
    archived_nodes: dict = field(default_factory=dict)
    translation_scopes: dict = field(default_factory=dict)
    _prepared_build: object = field(default=None, repr=False, compare=False)

    def preferred_edge_ids(self, state):
        from uuid import UUID
        return {key:UUID(native_id) for key,native_id in self.final_rows["edge_keys"].items() if key not in state.edges_by_key}

    def changed_canvas_keys(self, state, projected, layout):
        """Bound canvas writes, without narrowing final document validation.

        A signed journal knows its direct targets. Full projection can also
        change derived container geometry, so compare the complete semantic
        projection and computed bounds before selecting the rows to persist.
        Identity changes or conversation routes use the existing full writer.
        """
        keys = set()
        for section in ('node_keys','edge_keys'):
            native_section = 'nodes' if section == 'node_keys' else 'edges'
            keys.update(key for key,native_id in self.final_rows[section].items()
                        if native_id in self.touched[native_section])
        before = state.document
        if before.process.key != projected.process.key:
            return None
        if before.process != projected.process:
            keys.add(projected.process.key)
        for section in ('pools','lanes','nodes','conversations','flows','conversation_links'):
            old = {item.key:item for item in getattr(before,section)}
            new = {item.key:item for item in getattr(projected,section)}
            if old.keys() != new.keys():
                return None
            keys.update(key for key,item in new.items() if item != old[key])
        if any(link.key in keys for link in projected.conversation_links):
            # The existing partial writer intentionally skips conversation
            # routes; retain its full path whenever one of those changed.
            return None
        for key,node in state.nodes_by_key.items():
            geometry = layout.nodes.get(key) or layout.participants.get(key)
            if geometry is None:
                return None
            if any(getattr(node,field) != getattr(geometry,field) for field in ('x','y','width','height')):
                keys.add(key)
        # Include every computed edge-route change, even if the user touched
        # a connected shape instead of the edge itself.
        old_edges = {edge.key:edge for edge in before.diagram.edges}
        new_edges = {edge.key:edge for edge in projected.diagram.edges}
        if old_edges.keys() != new_edges.keys():
            return None
        keys.update(key for key,edge in new_edges.items() if edge != old_edges[key])
        if any(link.key in keys for link in projected.conversation_links):
            return None
        return frozenset(keys)

    def build_checked(self, state):
        from .draft_preparation import PreparedDraftBuild
        if type(self._prepared_build) is PreparedDraftBuild:
            reused = self._prepared_build.reuse_checked(self, state)
            if reused is not None:
                return reused
        # A rejected or foreign preparation is not retried while rebuilding.
        # The complete ordinary builder still runs, and the authoring caller
        # performs its ordinary validation when no checked result is returned.
        materialization = replace(self, _prepared_build=None) if self._prepared_build is not None else self
        candidate, xml, parsed = materialization.build(state)
        return candidate, xml, parsed, None

    def build(self, state):
        if self._prepared_build is not None:
            from .draft_preparation import PreparedDraftBuild
            if type(self._prepared_build) is PreparedDraftBuild:
                reused = self._prepared_build.reuse(self, state)
                if reused is not None:
                    return reused
        document = state.document
        authority = document.normative_document
        root = safe_bpmn_xml_root(state.definition.canonical_xml)
        occurrences = {item.key: item for item in authority.occurrences}
        xml_elements = list(root.iter())
        if len(xml_elements) != len(authority.occurrences) or any(
            not isinstance(element.tag, str) or element.tag != occurrence.name.clark_name
            or dict(element.attrib) != {attribute.name.clark_name: attribute.value.lexical for attribute in occurrence.attributes}
            for occurrence, element in zip(authority.occurrences, xml_elements)
        ):
            raise BpmnDomainError('bpmn_element_binding_invalid', 'The saved graph and XML no longer identify the same occurrences')
        # Capture exact occurrence identity before inserting settings/extensions.
        # Optional DI IDs are not needed, and later insertions cannot shift these
        # element references to a different anonymous shape or connector.
        xml_by_occurrence = {occurrence.key: element for occurrence, element in zip(authority.occurrences, xml_elements)}
        bindings = {}
        for binding in document.normative_projection_bindings:
            bindings.setdefault((binding.native_kind, binding.native_key), []).append(binding)

        created_elements = {}
        def element(kind, key):
            if (kind,key) in created_elements:
                return created_elements[(kind,key)]
            matches = bindings.get((kind, key), [])
            occurrence = occurrences.get(matches[0].occurrence_key) if len(matches) == 1 else None
            result = xml_by_occurrence.get(occurrence.key) if occurrence else None
            if result is None:
                raise BpmnDomainError('bpmn_element_binding_invalid', 'A saved draft element has lost its canonical identity')
            return result

        from .draft_node_recovery import materialize_restored_nodes,recovered_edit_document
        from .draft_node_creation import materialize_created_nodes
        # New and recovered parents can be interleaved in one edit. Materialize
        # parent cohorts across both sources before processing their children.
        pending={identity for key,identity in self.final_rows['node_keys'].items() if key not in state.nodes_by_key}
        while pending:
            ready={identity for identity in pending if str(self.final_rows['nodes'][identity]['parent_node_id']) not in pending}
            if not ready:raise BpmnDomainError('bpmn_element_binding_invalid','The new element hierarchy has a circular parent')
            created_elements.update(materialize_restored_nodes(self,state,root,element,ready))
            created_elements.update(materialize_created_nodes(self,state,root,element,ready))
            pending.difference_update(ready)
        from .draft_flow_creation import materialize_created_flows
        created_elements.update(materialize_created_flows(self,state,root,element))
        edit_document=recovered_edit_document(state,root,element) if self.archived_nodes and created_elements else document

        translations = {index:operation for index,operation in enumerate(self.operations) if isinstance(operation, BpmnPublicTranslateDiAggregateV1)}
        process_translations = [operation for operation in translations.values() if operation.semantic_root_key == document.process.key]
        total_dx = sum(operation.dx for operation in process_translations)
        total_dy = sum(operation.dy for operation in process_translations)
        edge_label_deltas = {}
        from .draft_geometry import aggregate_nodes
        current_endpoints = {key:(edge.source_node_id,edge.target_node_id) for key,edge in state.edges_by_key.items()}
        legacy_scope_needed=any(index not in self.translation_scopes for index in translations)
        for operation_index,operation in enumerate(self.operations):
            if isinstance(operation, BpmnPublicRewireFlowV1):
                # Exact captures already retain operation-time endpoints. Only
                # the older fallback needs a temporary rewire endpoint map.
                if legacy_scope_needed:
                    source=self.final_rows['node_keys'].get(operation.source_node_key)
                    target=self.final_rows['node_keys'].get(operation.target_node_key)
                    if source is not None and target is not None:
                        current_endpoints[operation.semantic_edge_key]=(UUID(source),UUID(target))
                continue
            if not isinstance(operation, BpmnPublicTranslateDiAggregateV1):
                continue
            if operation.semantic_root_key == document.process.key:
                continue
            scope=self.translation_scopes.get(operation_index)
            if scope is None:
                members = aggregate_nodes(state, operation.semantic_root_key)
                ids = {node.id for node in members.values()}
                scope=tuple(key for key in state.edges_by_key if all(endpoint in ids for endpoint in current_endpoints[key]))
            # A capture can be empty: a new group without internal connectors
            # still has a valid movement, even after that group is removed.
            for key in scope:
                if key not in self.final_rows['edge_keys']:continue
                dx,dy=edge_label_deltas.get(key,(0,0))
                edge_label_deltas[key]=(dx+operation.dx,dy+operation.dy)
        if process_translations:
            selection = document.normative_projection_selection
            selected_key = selection.diagram_occurrence_key if selection is not None else None
            diagram = xml_by_occurrence.get(selected_key)
            if diagram is None or diagram.tag != "{http://www.omg.org/spec/BPMN/20100524/DI}BPMNDiagram":
                raise BpmnDomainError("bpmn_element_binding_invalid", "The moved process has lost its selected diagram")
            for item in diagram.iter():
                if not isinstance(item.tag, str):continue
                name = etree.QName(item)
                if (name.namespace, name.localname) not in {
                    ("http://www.omg.org/spec/DD/20100524/DC", "Bounds"),
                    ("http://www.omg.org/spec/DD/20100524/DI", "waypoint"),
                }:continue
                for field, delta in (("x", total_dx), ("y", total_dy)):
                    coordinate = float(item.get(field)) + delta
                    if not -10_000_000 <= coordinate <= 10_000_000:
                        raise BpmnDomainError("bpmn_di_aggregate_coordinate_out_of_range", "Keep the moved diagram within the supported canvas range")
                    item.set(field, str(coordinate))

        from .draft_boundary_events import materialize_detached_events
        document = materialize_detached_events(self, edit_document, element)
        edit_document = document

        for operation in self.operations:
            if isinstance(operation, BpmnPublicEditFlowLabelV1) and operation.semantic_edge_key not in self.final_rows["edge_keys"]:
                continue
            if isinstance(operation, BpmnPublicEditElementV1):
                if operation.semantic_node_key not in state.nodes_by_key or operation.semantic_node_key not in self.final_rows["node_keys"]:
                    # Creation used final values; removed elements need no edits.
                    continue
                node = state.nodes_by_key.get(operation.semantic_node_key)
                if node is not None and (node.payload or {}).get('bpmn_financial_controls') and operation.node_type not in {'bpmnTask','bpmnGateway'}:
                    raise BpmnDomainError('bpmn_element_controls_incompatible', 'Remove or reassign this element’s governance controls before changing its type')
                if operation.node_type != 'bpmnTask' and any(n.node_type == 'bpmnBoundaryEvent' and n.attached_to_key == operation.semantic_node_key for n in document.nodes):
                    raise BpmnDomainError('bpmn_element_boundary_incompatible', 'Detach this task’s boundary events before changing its type')
                # A rename/subtype edit made while the event was still attached
                # describes its former kind. The subsequent detach is retained
                # separately in the journal; apply that scalar value to the final
                # standalone kind instead of trying to reattach the event.
                if (operation.node_type == "bpmnBoundaryEvent"
                    and any(spec.key == operation.semantic_node_key and spec.node_type == "bpmnIntermediateEvent"
                            for spec in document.nodes)):
                    operation = operation.model_copy(update={"node_type":"bpmnIntermediateEvent"})
                # Every final scalar edit uses the established element rules,
                # but all edits share this XML tree and one final parse.
                edit_normative_element(edit_document, operation, _root=root)
            elif isinstance(operation, BpmnPublicEditFlowLabelV1):
                element('flow', operation.semantic_edge_key).set('name', operation.name)

        if self.archived_nodes:
            from .draft_node_recovery import finish_restored_edits
            finish_restored_edits(self,edit_document,root,element)

        created_edge_ids={str(operation.client_edge_id) for operation in self.operations
            if getattr(operation,'client_edge_id',None) is not None}
        for key,native_id in self.final_rows["edge_keys"].items():
            if native_id in self.touched["edges"] and native_id in created_edge_ids:
                flow=element("flow",key);name=self.final_rows["edges"][native_id]["label"]
                if name:flow.set("name",name)
                else:flow.attrib.pop("name",None)

        # Lane membership is a draft value, just like position. Apply the final
        # signed rows once, rather than replaying intermediate drag targets.
        from .draft_lane_membership import materialize_lane_membership
        materialize_lane_membership(self, state, element, occurrences, xml_by_occurrence, bindings)

        from .draft_flow_reconnection import materialize_reconnections
        materialize_reconnections(self, state, element, occurrences, xml_by_occurrence, bindings)

        from .draft_flow_deletion import materialize_removed_flows
        materialize_removed_flows(self, state, element, occurrences, xml_by_occurrence, bindings)
        from .draft_node_deletion import materialize_removed_nodes
        materialize_removed_nodes(self,state,element,occurrences,xml_by_occurrence,bindings)

        # Project the exact final native geometry, including routes regenerated
        # by later moves/type changes. Replaying old route intents can otherwise
        # restore anchors from an earlier position or manual/automatic mode.
        from .normative_public_operations import _shape_anchor_point
        rows = self.final_rows
        for key, native_id in rows['node_keys'].items():
            if native_id not in self.touched['nodes']:
                continue
            row = rows['nodes'][native_id]
            matches = bindings.get(('bounds',key), [])
            if len(matches) != 1:
                if ('shape',key) in created_elements:
                    bounds=created_elements[('shape',key)].find('{http://www.omg.org/spec/DD/20100524/DC}Bounds')
                    dx,dy=row['x']-float(bounds.get('x')),row['y']-float(bounds.get('y'))
                    for label in created_elements[('shape',key)].findall('{http://www.omg.org/spec/BPMN/20100524/DI}BPMNLabel'):
                        for bound in label.findall('{http://www.omg.org/spec/DD/20100524/DC}Bounds'):
                            bound.set('x',str(float(bound.get('x'))+dx));bound.set('y',str(float(bound.get('y'))+dy))
                    for field in ('x','y','width','height'):bounds.set(field,str(row[field]))
                # The process container has no separate DI shape in a simple
                # process view. Its title does not need any bounds changes.
                continue
            bound_occurrence = occurrences[matches[0].occurrence_key]
            shape = occurrences.get(bound_occurrence.parent_key)
            if shape is None or shape.key not in xml_by_occurrence:
                raise BpmnDomainError('bpmn_element_binding_invalid', 'A moved draft shape has lost its canonical identity')
            shape_element = xml_by_occurrence[shape.key]
            bounds = [child for child in shape_element if etree.QName(child).localname == 'Bounds']
            if len(bounds) != 1:
                raise BpmnDomainError('bpmn_element_binding_invalid', 'A moved draft shape has ambiguous bounds')
            original = state.nodes_by_key.get(key)
            if key == document.process.key and original is not None:
                # A primary Participant's DI bounds describe the inner pool;
                # the native process frame also includes its outer header.
                # Apply frame deltas, never copy the larger frame into the pool.
                for field in ('x','y','width','height'):
                    delta = row[field] - getattr(original, field)
                    if field == 'x':delta -= total_dx
                    if field == 'y':delta -= total_dy
                    bounds[0].set(field, str(float(bounds[0].get(field)) + delta))
            else:
                for field in ('x','y','width','height'):
                    bounds[0].set(field, str(row[field]))
            original = state.nodes_by_key.get(key)
            if original is not None:
                residual = (row['x'] - original.x - total_dx, row['y'] - original.y - total_dy)
                for label in shape_element.findall("{http://www.omg.org/spec/BPMN/20100524/DI}BPMNLabel"):
                    for bound in label.findall("{http://www.omg.org/spec/DD/20100524/DC}Bounds"):
                        for field, delta in zip(('x','y'), residual):
                            bound.set(field, str(float(bound.get(field)) + delta))

        for key, native_id in rows['edge_keys'].items():
            if native_id not in self.touched['edges']:
                continue
            row = rows['edges'][native_id]
            edge = element('edge',key)
            dx, dy = edge_label_deltas.get(key, (0, 0))
            for label in edge.findall("{http://www.omg.org/spec/BPMN/20100524/DI}BPMNLabel"):
                for bounds in label.findall("{http://www.omg.org/spec/DD/20100524/DC}Bounds"):
                    for field, delta in (("x", dx), ("y", dy)):
                        bounds.set(field, str(float(bounds.get(field)) + delta))
            old_points = [child for child in edge if etree.QName(child).localname == 'waypoint']
            if not old_points:
                raise BpmnDomainError('bpmn_flow_binding_invalid', 'A draft connector has lost its canonical route')
            at = edge.index(old_points[0])
            tag = old_points[0].tag
            def contact(endpoint, native_node_id, default):
                node = rows['nodes'].get(str(native_node_id))
                if node is None:
                    raise BpmnDomainError('bpmn_flow_endpoint_missing', 'A draft connector needs two available elements')
                return _shape_anchor_point(SimpleNamespace(**{f:node[f] for f in ('x','y','width','height')}),
                    endpoint.get('port',default), float(endpoint.get('offset',0.5)), node_type=node['node_type'])
            start = contact(row['source'],row['source_node_id'],'right')
            end = contact(row['target'],row['target_node_id'],'left')
            points = [start,*[(point['x'],point['y']) for point in row['waypoints']],end]
            for old in old_points:
                edge.remove(old)
            for offset,(x,y) in enumerate(points):
                edge.insert(at+offset,etree.Element(tag,x=str(x),y=str(y)))
        xml = etree.tostring(root,encoding='UTF-8',xml_declaration=True).decode('utf-8')
        try:
            from .verified_xml import VerifiedNormativeXml
            parsed = VerifiedNormativeXml.parse(xml,import_catalog=normative_import_catalog(authority))
            candidate = parsed.document
        except BpmnNormativeDocumentError as error:
            raise BpmnDomainError('bpmn_element_conversion_invalid',
                f'The final draft conflicts with BPMN content or references: {error}') from error
        return candidate, xml, parsed
