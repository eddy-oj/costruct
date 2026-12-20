# Canvas item interaction policy

This policy keeps generic canvas organisation predictable without changing the meaning of domain-owned models.

## Drag interpretation

| Gesture | Result |
| --- | --- |
| Drag one semantic canvas item substantially over another eligible semantic item | Glow the candidate and ask once whether to **Make child** or **Keep separate**. **Make child** makes the drop target the parent and the dragged item its child. |
| Drag a non-semantic shape over an eligible item | Ask whether to **Attach to parent** or **Keep independent**. An attachment uses the parent link for shared movement without creating a semantic relationship. A badge is the compact appearance preset created by **Add badge…**, not a separate drop relationship. |
| Move an attached visual within its current parent | Reposition it without asking another relationship question. Its existing parent link and optional badge appearance are preserved. |
| Drag one regular canvas item onto an existing legacy visual group | Move it only. Existing visual groups cannot accept new members. |
| Drag one regular canvas item onto a timeline | Glow the timeline with a **Create activity** badge. On release, confirm creation of one timeline activity at the dropped date and lane. The original canvas item remains on the canvas. |
| Drag multiple selected items onto another item or a timeline | Do not infer grouping or task creation. The move completes, but no modal or bulk creation follows. |
| Drag a timeline or combined timeline view onto another item | Move it only. Timeline containers are planning roots and are never implicitly nested. |
| Drag a non-semantic visual over a database or BPMN item | Offer the ordinary visual attachment without changing the domain-owned hierarchy. |
| Drag database or BPMN content or containers | Use domain-specific containment only. Generic grouping must not rewrite database, process, pool, or lane hierarchy. |

Candidate resolution follows the Costruct canvas conventions: require meaningful overlap (or the dragged item's centre inside the target), choose the closest/deepest eligible target, stay on the same layer, and exclude hidden and locked nodes. Parent/child candidates also exclude the current parent, ancestors, and descendants so a cycle cannot be created. A text or drawing visual may attach to a domain-owned item without changing that item's domain hierarchy. The hierarchy, attachment, or activity relationship changes only after the single drop decision.

## Hierarchical relationships

Choosing **Make child** records `parent_node_id` on the dragged child. That field is the single source of truth for nesting; no **Contains** connector or other canvas edge is created. Snapshots and MCP clients can read the parent directly from the child.

Reparenting replaces `parent_node_id`, ungrouping clears it, and invalid cycles are rejected. Parents expand to contain their children, moving a hierarchy parent moves its subtree, and children remain within their hierarchy container. Legacy redundant hierarchy edges are removed without changing the parent-child relationship.

## Legacy visual groups

New visual groups cannot be created from drag and drop, selection commands, clipboard operations, the board API, or MCP authoring. Use **Make child** for semantic hierarchy and **Attach to parent** for shared movement of canvas visuals.

Previously saved visual groups remain readable so existing boards keep their layout. They continue to appear under **Visual groups** in the Layers panel and can be moved, named, renamed, or dissolved with **Ungroup**. They cannot accept new members or be copied into another new visual group.

## Persistence and safety

- Legacy visual groups are recognised as canvas `container` nodes with `payload.visualGroup: true`; member relationships use `parent_node_id` in the board document. Active authoring rejects new uses of that marker.
- Timeline drops create exactly one task from exactly one ordinary item; model-backed items retain their `model_object_id` link.
- Semantic `parent_node_id` links are preserved as architectural relationships without separate hierarchy edges. Legacy redundant hierarchy edges are removed without converting parent links into visual groups.
- Stacking commands support **Bring to front**, **Bring forward**, **Send backward**, and **Send to back** within the selected item's sibling scope, while preserving hierarchy subtree order.
- **View relationships** is read-only and can traverse board or project scope by depth, direction, relationship family, and search text.
- All accepted parent changes, attachments, ungrouping, movement, and timeline creation actions participate in the existing history and synchronization flows.
- A rejected or cancelled interpretation must not create hidden links, tasks, model records, or schema changes.
