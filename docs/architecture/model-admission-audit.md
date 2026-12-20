# Model admission audit

This audit distinguishes the small canonical project model from typed feature
and operational records. A database table is not automatically a canonical
domain layer.

## Canonical project content

| Responsibility | Retained object |
| --- | --- |
| Product, collaboration, and permission boundary | `Project` |
| Named canvas/view | `Board` |
| Board-local geometry and content | `CanvasNode` |
| Board-local relationship and routing | `CanvasEdge` |
| Optional cross-board semantic identity | `ModelObject` |
| Optional catalogue organisation | `ModelObjectFolder` |
| Single immutable project-history chain | `ProjectVersion` with its one-to-one compressed `ProjectVersionArtifact` |

`ProjectVersionArtifact` is storage for a version, not another versioning
concept. `ModelObject` is nullable on ordinary canvas records. Roles, DBML
entities, timelines, and tasks use it only where reuse, discovery, durable
references, or non-geometric queries require identity.

## Admitted typed feature records

- `Timeline`, `TimelineLane`, `Task`, `TimelineTask`, `TimelineDependency`,
  `TaskAssignment`, and `TimelinePlacement` support scheduling, reuse,
  referential integrity, assignments, and high-cadence table queries that
  should not require loading canvas geometry.
- `DatabaseInstance` isolates encrypted connection configuration and live
  inspection state from the DBML canvas projection and versions.
- `ProjectDocument` isolates searchable, potentially large Markdown while
  optionally linking it to an existing semantic object.
- `ProjectVersionReview` stores an independent reviewer lifecycle against the
  existing immutable version. It is not a checkpoint or scoped-version tree.
- `ProjectChangeProposal`, `AgentRun`, and `AgentRunEvent` hold governed,
  leased, retryable workflow state. Proposed content still enters through the
  existing board/model/version path.
- `AIConversation`, `AIMessage`, and `AIContextUpload` hold private, ordered
  assistant history and bounded context with independent ownership, retention,
  cancellation, retry and citation needs. `AIPlatformConfiguration`,
  `ProjectAIConfiguration`, and `AISkill` hold the platform/project policy and
  project-or-user sharing boundary. None is project content or a second
  modelling hierarchy.

These records pass the admission test because they have independent lifecycle,
security, reuse, referential-integrity, query, or update-cadence requirements.
They do not create a second project, view, concept, or version hierarchy.

## Identity, account, and commercial records

`User`, `ExternalIdentity`, `RefreshSession`, `AccountActionToken`, `Organization`,
`OrganizationMembership`, `ProjectMembership`, `ProjectInvitation`,
`OrganizationSubscription`, `BillingWebhookEvent`, and `AIUsageEvent` are
required for authentication, tenant administration, access, billing
reconciliation, or provider-boundary usage evidence. They never enter project
content or `ProjectVersion`.

## Operational and compliance records

`AuthRateLimitBucket`, `ProjectMCPToken`, `MCPRateLimitBucket`,
`MCPRequestLease`, `OperationalWorker`, `ProductAnalyticsEvent`,
`SupportTicket`, `SupportTicketEvent`, `DataRightsRequest`,
`ProjectAuditEvent`, `PlatformAuditEvent`, `IdempotencyRecord`,
`ProjectEventSequence`, `UserTimelinePreference`, and `UserProjectPreference`
exist for independent security, concurrency, audit, support, privacy,
idempotency, ordering, or per-user preference lifecycles. They are bounded,
excluded from project versions, and are not canonical modelling objects.

## Rejected or unnecessary canonical layers

- `ProjectModel`: `Project` is already the content and version boundary.
- `Concept` / `ConceptGroup`: use optional `ModelObject`; keep visual-only data
  on the node.
- `View` / `ViewNode` / `ViewEdge`: use `Board` / `CanvasNode` / `CanvasEdge`.
- `OrgChart`, `Person`, or `RoleGroup`: reusable roles are `ModelObject` rows;
  charts, groups, placements, reporting edges, and layout are board-local.
- `ProjectCheckpoint`, `ScopedVersion`, or row-copy history: use the one
  `ProjectVersion` chain, review records, and typed metadata/artifacts.
- Planner nudges or generic workflow objects: guided/advisory outcomes use
  conversations plus durable `AgentRun` instructions and existing
  task/version/document data; no parallel planning model is required.

## Possible future admissions

Only two currently deferred capabilities clearly may justify new storage if
the product adopts them:

1. An external object-store/blob identity if the existing bounded, expiring
   `AIContextUpload` database lifecycle must scale beyond its current limits or
   integrate a production malware service.
2. A BPMN template identity/version/instance lifecycle when cross-project
   governed template reuse becomes a confirmed requirement.

Databricks support is an adapter, organisation branding is fields on
`Organization`, onboarding state fits `UserProjectPreference`, and richer
readiness or impact views are projections over existing versions, reviews,
controls, tasks, documents, and audit evidence. None requires a new canonical
project layer.
