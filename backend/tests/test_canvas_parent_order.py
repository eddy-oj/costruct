from types import SimpleNamespace as S
import random

from app.bpmn.service import _ordered_canvas_elements


def reference(document):
    pending = {node.key: node for node in document.nodes}
    available = {document.process.key}
    result = []
    while pending:
        ready = [n for n in pending.values() if (n.parent_subprocess_key or document.process.key) in available]
        item = min(ready or list(pending.values()), key=lambda n: (n.rank or 0, n.key))
        result.append(("node", item))
        available.add(item.key)
        pending.pop(item.key)
    return result


def test_canvas_parent_order_matches_existing_order_for_large_nested_and_broken_graphs():
    for seed in range(12):
        rng = random.Random(seed)
        nodes = []
        for i in range(150):
            # Include missing parents, cycles and nested children: diagnostics
            # must keep deterministic ordering even for incomplete drafts.
            parent = rng.choice([None, "missing", f"n{rng.randrange(160)}"])
            nodes.append(S(key=f"n{i}", rank=rng.randrange(10), node_type="bpmnTask", parent_subprocess_key=parent, lane_key=None, pool_key=None))
        document = S(process=S(key="root"), pools=[], lanes=[], nodes=nodes)
        assert _ordered_canvas_elements(document) == reference(document)
