"""Native containment scope for a process or contained group translation."""
from .schemas import BpmnDomainError


def aggregate_nodes(state, semantic_root_key):
    process_key = str((state.process.payload or {}).get("bpmn_semantic_key") or state.process.id)
    if semantic_root_key == process_key:
        return state.nodes_by_key
    root = state.nodes_by_key.get(semantic_root_key)
    if root is None or root.node_type not in {"bpmnPool", "bpmnLane", "bpmnSubProcess"}:
        raise BpmnDomainError("bpmn_di_aggregate_root_invalid", "Move a process, pool, lane or subprocess through its own container")
    children = {}
    for key, node in state.nodes_by_key.items():
        children.setdefault(node.parent_node_id, []).append((key, node))
    selected = {semantic_root_key: root}
    pending, seen = [root.id], {root.id}
    while pending:
        for key, node in children.get(pending.pop(), ()):
            if node.id not in seen:
                seen.add(node.id);pending.append(node.id);selected[key] = node
    return selected
