from __future__ import annotations

from time import perf_counter

from app.bpmn.validator import (
    CanvasNodeSnapshot,
    _node_rectangle,
    _overlapping_pairs,
)


def test_sparse_persisted_layout_overlap_search_is_near_linear() -> None:
    nodes = [
        CanvasNodeSnapshot(
            id=f"node-{index}",
            semantic_key=f"node-{index:05d}",
            node_type="bpmnTask",
            parent_id="lane",
            process_id="process",
            lane_id="lane",
            x=float(index * 200),
            y=float((index % 7) * 120),
            width=100.0,
            height=60.0,
        )
        for index in range(5_000)
    ]
    rectangles = {node.id: _node_rectangle(node) for node in nodes}

    started = perf_counter()
    overlaps = list(_overlapping_pairs(nodes, rectangles))
    elapsed = perf_counter() - started

    assert overlaps == []
    assert elapsed < 1.5, f"spatial overlap search took {elapsed:.2f}s"
