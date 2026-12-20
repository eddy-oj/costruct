# Minimal domain model

## Principle

Persist the smallest set of facts needed for user-visible behaviour. A canvas
placement is not automatically a semantic business object, a board is already
a view, and project version history is already a versioning boundary. New
canonical layers require a demonstrated query, permission, reuse, or lifecycle
need before they may enter the schema.

## Retained foundations

| Object | Responsibility |
| --- | --- |
| `Organization` | Billing and organisation administration boundary around projects; never project content. |
| `OrganizationMembership` | Organisation administration and project-creation authority; not project access. |
| `Project` | Collaboration, ownership, permissions, and product boundary. |
| `ModelObjectFolder` | Optional hierarchy for reusable semantic objects. |
| `ModelObject` | Optional reusable/domain identity shared by placements. |
| `Board` | Named canvas/view within a project. |
| `CanvasNode` | Board-local geometry, visual state, and content. |
| `CanvasEdge` | Board-local relationship and routing state. |
| `ProjectVersion` / artifact | Immutable project snapshot, diff, compare, restore, review, and governed-release anchor. |

Typed feature tables are allowed when they pass the admission test without
becoming another canonical hierarchy. For example, `ProjectDocument` stores
large searchable Markdown with an optional `ModelObject` link and is captured
by `ProjectVersion`; `AgentRun` stores durable execution state while proposed
content still flows through the existing project model and proposal queue.
`AccountActionToken` is infrastructure state rather than project content: it
stores only hashed, expiring verification/reset proofs and is deliberately
outside project versions. `ProjectInvitation` is similarly short-lived access
workflow state that resolves into the existing `ProjectMembership`; it is not
canonical project content.

`Organization` exists only because billing, quotas, and tenant administration
must span projects. It stores a catalogue `plan_key`; it does not own a second
model, canvas hierarchy, version stream, or copied entitlement records.
`OrganizationSubscription` stores only provider reconciliation state, while
`BillingWebhookEvent` is an idempotency and diagnostics ledger that stores a
payload digest rather than payment data or raw webhook bodies. Both are
infrastructure records outside project content and project versions.
`AIUsageEvent` follows the same rule: it is append-only provider-boundary
billing evidence with an independent tenant/query lifecycle, while the existing
`AgentRun` receives only a scalar credit budget. It never enters a board,
snapshot, diff, or semantic object catalogue.
`SupportTicket` and its append-only `SupportTicketEvent` history are also
platform workflow records. Their requester privacy, administrator routing,
retention, and status lifecycle are independent of projects, so they must not be
embedded in a project JSON payload or copied into `ProjectVersion`.
`ProductAnalyticsEvent` is a short-lived operational signal admitted only after
browser consent. It contains a fixed event and surface pair plus server time—no
user, organisation, session, device, network, URL, query, referrer, free text,
or project identity—and is deleted by the scheduler after 30 days by default.
`DataRightsRequest` is likewise a platform workflow record: it stores the
request category, routing, deadline, outcome, and requester contact snapshot
needed after an account changes. It never enters a project or version, and
terminal records follow a separately configured legal-evidence retention.
Fine-grained MCP authority is a JSON capability list on the existing
`ProjectMCPToken`; capabilities only narrow its access-level ceiling. There is
no scope table, tool-grant hierarchy, or MCP-specific project model.

## Explicitly rejected layers

- `ProjectModel`: `Project` already owns the model and version boundary.
- `Concept` and `ConceptGroup`: use `ModelObject` only when semantic identity is
  useful; otherwise keep the information on the node.
- `View`, `ViewNode`, and `ViewEdge`: `Board`, `CanvasNode`, and `CanvasEdge`
  already provide these responsibilities.
- Duplicate stable-ID systems: primary identifiers plus immutable version
  snapshots are sufficient.
- `ProjectCheckpoint` or a second scoped-version hierarchy: use
  `ProjectVersion` with typed metadata and artifacts.
- Row-copying version tables: snapshot/diff artifacts avoid multiplying the
  live relational model.

## Identity rule

`CanvasNode.model_object_id` is nullable. Create a `ModelObject` only when an
item must be reused, referenced across boards, governed independently, queried
as a domain entity, or kept semantically stable while placements change.
Decorative shapes, labels, transient annotations, containers, and ordinary
connectors remain board-local.

An organisation chart illustrates the boundary: a reusable role is a
`ModelObject`, while the chart container, role placements, reporting edges, and
derived layout are existing board records. It does not justify `OrgChart`,
`Person`, `RoleGroup`, or concept tables.

`ModelObject` must not own a `board_id`; boards own placements, while reusable
objects belong to their project and optional folder. If a future feature needs
board-local content, it belongs on `CanvasNode` or a typed feature table linked
to that node.

## Admission test for new tables

A proposed canonical object must answer yes to at least one of these questions:

1. Does it have permissions or a lifecycle independent of its canvas node?
2. Can multiple placements or boards reference the same identity?
3. Must it be queried efficiently without loading board geometry?
4. Must external integrations address it with a durable identifier?
5. Is its data large, security-sensitive, or updated at a meaningfully
   different cadence?

If not, extend existing JSON payloads or board-local records and promote later
only when measured use proves the need.
