"""Recoverable connector deletion with exact signed rows and XML bindings.

Deleting a connector does not validate unrelated unfinished elements. Native
node deletion/restoration needs its own identity-preserving compiler.
"""
from .draft_journal import EDGE_FIELDS
from .schemas import BpmnDomainError


def remove_flow(operation, *, state, edge, after, touch, nodes_by_id=None):
    if operation.element_kind != "edge":
        raise BpmnDomainError("bpmn_draft_operation_unsupported",
            "This element removal needs its native creation/deletion compiler")
    item = edge(operation.semantic_element_key)
    require_removal_controls(item, state=state, after=after,nodes_by_id=nodes_by_id)
    touch("edges", item, EDGE_FIELDS)
    after["edges"][str(item.id)] = None


def require_removal_controls(item, *, state, after=None,nodes_by_id=None):
    after = after or {}
    current = after.get("edges", {}).get(str(item.id), item)
    by_id=nodes_by_id
    if by_id is None:
        by_id = {str(node.id): node for node in state.nodes_by_key.values()}
        by_id[str(state.process.id)] = state.process
    # A connector is owned by its endpoint containers. Keep their controls
    # intact even though deleting it does not edit either endpoint row.
    for endpoint in ("source_node_id", "target_node_id"):
        endpoint_id = current[endpoint] if isinstance(current, dict) else getattr(current, endpoint)
        cursor, seen = by_id.get(str(endpoint_id)), set()
        while cursor is not None and str(cursor.id) not in seen:
            seen.add(str(cursor.id))
            if cursor.locked or cursor.hidden:
                raise BpmnDomainError("bpmn_element_protected",
                    "Unlock and show the connector endpoints and their containers before deleting it")
            row = after.get("nodes", {}).get(str(cursor.id), cursor)
            cursor = by_id.get(str(row.get("parent_node_id")))


def materialize_removed_flows(draft, state, element, occurrences, xml_by_occurrence, bindings):
    removed = set(state.edges_by_key) - set(draft.final_rows["edge_keys"])
    if not removed:
        return
    roots = set()
    for key in removed:
        for kind in ("flow", "edge"):
            matches = bindings.get((kind, key), ())
            if len(matches) != 1:
                raise BpmnDomainError("bpmn_flow_binding_invalid", "A removed connector has lost its canonical identity")
            element(kind, key)  # Require the exact bound XML element first.
            roots.add(matches[0].occurrence_key)
    remove_bound_occurrences(roots,occurrences,xml_by_occurrence)


def remove_bound_occurrences(roots,occurrences,xml_by_occurrence):
    deleted = set()
    pending = list(roots)
    while pending:
        key = pending.pop()
        if key in deleted:
            continue
        deleted.add(key)
        pending.extend(occurrences[key].child_keys)
    # Resolve references through the verified occurrence graph, including
    # incoming/outgoing text, defaults, QName references and anonymous DI.
    for occurrence in occurrences.values():
        if occurrence.key in deleted:
            continue
        xml = xml_by_occurrence[occurrence.key]
        value = occurrence.text
        if value is not None and set(value.resolved_occurrence_keys) & deleted:
            retained = [key for key in value.resolved_occurrence_keys if key not in deleted]
            if not retained:
                parent = xml.getparent()
                if parent is not None:
                    parent.remove(xml)
                continue
            xml.text = " ".join(occurrences[key].xml_id for key in retained)
        for attribute in occurrence.attributes:
            value = attribute.value
            if not set(value.resolved_occurrence_keys) & deleted:
                continue
            # A later rewire can already have replaced this reference. Its
            # new endpoint is authoritative, not the old occurrence target.
            if xml.get(attribute.name.clark_name) != value.lexical:
                continue
            retained = [key for key in value.resolved_occurrence_keys if key not in deleted]
            if retained:
                xml.set(attribute.name.clark_name, " ".join(occurrences[key].xml_id for key in retained))
            else:
                xml.attrib.pop(attribute.name.clark_name, None)
    for key in roots:
        xml = xml_by_occurrence[key]
        parent = xml.getparent()
        if parent is not None:
            parent.remove(xml)
