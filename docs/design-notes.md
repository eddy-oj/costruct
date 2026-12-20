# Interface design notes

## Readability and minimalism

- Use readable text at normal browser zoom. Information and controls should be at least 14px, with clear contrast against their background. Never fit more content by shrinking explanatory text into 6–10px labels.
- Keep the default view focused on the names, fields, and relationships needed for the immediate task. Put longer explanations behind clearly named controls such as **Table docs**. Disclosures start closed and preserve the complete text when opened.
- Let dense views grow and scroll when necessary. Check actual rendered screens at normal zoom and with increased browser text size before treating a compact layout as finished.

### Editor text contract

- Every editor tab, toolbar, table, status, dialog and footer uses a 14px minimum for meaningful text. Eyebrows may use uppercase or tracking for hierarchy, but never a smaller font to make the layout fit.
- Secondary text must remain clearly legible against its surface; dark grey on a dark panel is not an acceptable hierarchy treatment. Use the editor's readable secondary-text token and reserve lower emphasis for position and weight, not near-invisible colour.
- Keep only task-critical names, values and state in the default view. Long business explanations, technical notes and revision detail start closed behind a plainly labelled **+ Details** disclosure, with the complete text preserved inside.
- If readable text no longer fits, widen, wrap or scroll the region. Do not solve crowding by reducing font size.

In the DBML neighborhood, **Table docs** contains only the table description. Table metadata stays
in **Table metadata**, and field descriptions stay with their individual fields. Field names, types,
and relationship mappings remain readable without opening anything.

When the DBML editor is open, selecting one of its tables on the canvas changes the editor's table context without changing the active editor tab. Instances switches to that table; Schema and Table metadata reveal and clearly mark it; Editor reveals its source. Canvas selections from another database do not replace the open editor's context.

Shared structure setup uses a searchable, grouped target picker followed by a review screen. Show mode, status and data role in words; put exact differences and revision numbers behind named disclosures. Metadata tags on data model tables are optional header indicators with full labels in the hover notes. Do not repeat dense notes on the default table card.

## Performance and responsiveness

- A cold, authenticated project or board must present an interactive canvas in under 500 ms on the reference device and network.
- Work must be proportional to visible or changed content, never total project size.
- Panning, zooming, and dragging have priority over catalogue loading, synchronization, presence cleanup, and other background work.
- Camera movement must transform the retained scene. It must never rebuild the complete scene.
- Moving an object updates only that object and its connected edges.
- Details, catalogue pages, and off-screen canvas regions load progressively and can be cancelled when no longer needed.
- An idle canvas performs no animation frames, canvas work, or unchanged state updates.
- Timers must not cause broad React rerenders. A timer may publish state only when something genuinely changed.
- Performance diagnostics must not add per-object work to production interaction paths.
- Performance budgets are release requirements backed by automated tests and production measurements.
- Very large projects must remain usable through progressive loading. Total size may increase loading duration for unseen content, but must not freeze the visible workspace.
