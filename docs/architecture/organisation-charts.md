# Organisation charts without a parallel model

Organisation charts are a projection over Costruct2's existing lean model, not
a new canonical hierarchy.

## Stored representation

| User-visible element | Existing representation |
| --- | --- |
| Reusable role | `ModelObject` with `object_type = "role"` |
| Chart | Ordinary board-local `CanvasNode` container with an `orgChart` payload marker |
| Role placement | Ordinary board-local `CanvasNode` linked by `model_object_id` |
| Reporting line | Ordinary directed `CanvasEdge` with an `orgChartReporting` style marker |
| Grouping or visual section | Ordinary canvas container when needed |
| History and governance | Existing immutable `ProjectVersion` chain |

There is no `Person`, `OrgChart`, `OrgChartNode`, `RoleGroup`, `Concept`, or
hierarchy table. A project user remains an access and assignment identity; a
role is not silently converted into an account or person. A role receives a
`ModelObject` because it is discoverable in the Model Explorer and can be placed
on more than one board. The chart title and its visual grouping remain local to
the board because they have no independent lifecycle.

## Behaviour

Creating a starter chart adds four reusable roles and one board-local projection
in a single canvas history transaction. A selected chart can add a top-level
role; a selected role can add a direct report. Both actions create the reusable
role first, then add its placement and optional reporting edge as one undoable
canvas operation. If placement fails, the newly created catalogue object is
removed rather than leaving an orphan.

Auto-layout derives a stable top-down rank from reporting edges, packs nodes by
their actual dimensions, handles disconnected roles and cycles deterministically,
and resizes the existing container. Layout is computed on demand and stored only
as ordinary node geometry; no duplicate hierarchy or layout table is maintained.

## Performance boundary

The canvas engine renders these charts through its existing container, icon,
text, and edge paths. It adds no renderer, DOM mirror, ticker, subscription, or
board query. Idle rendering remains stopped, panning remains transform-only,
and remote reconciliation preserves a selected item when that item still exists.
The 1,001-role unit fixture guards deterministic large-chart layout, while the
isolated browser journey covers creation, reusable-role discovery, extension,
layout, save, and cleanup.

Promote more state only if it passes the domain admission test. Examples include
an independently governed vacant-position lifecycle or an external HR-system
identity that cannot be represented as bounded `ModelObject` metadata. Visual
departments, legend groups, and reporting layout alone do not pass that test.
