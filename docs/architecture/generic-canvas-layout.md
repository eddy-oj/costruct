# Generic canvas auto-layout

Generic auto-layout is a board operation, not a domain model. It reads the
selected `CanvasNode` and `CanvasEdge` records, calculates positions in memory,
and commits the resulting coordinate changes as one undoable board mutation.

The generic layout boundary is deliberately narrow:

- only visible, unlocked, top-level generic canvas items participate;
- visual-group members and containers retain their existing group geometry;
- BPMN, DBML, timelines, and combined timeline views remain owned by their
  dedicated layout/editing paths; and
- no layout rows, ranks, components, or constraints are persisted.

When selected nodes have directed connectors, a deterministic Kahn traversal
assigns left-to-right hierarchy ranks. Nodes in the same rank are vertically
spaced by their real dimensions. Weakly connected components are separated,
and directed cycles stay together in a stable column rather than repeatedly
relaxing ranks. If there are no directed connectors, a dimension-aware packed
grid provides a collision-free fallback for heterogeneous shapes.

The calculation is linear in nodes and connectors apart from stable ordering.
It therefore adds no render-loop work and does not affect the stopped-ticker
canvas when Layout is idle.

Swim-lane constraints, nested-group layout, user-pinned alignment constraints,
and advanced crossing minimisation remain product-driven extensions. They must
continue to operate on existing board objects rather than introduce a second
canonical graph.
