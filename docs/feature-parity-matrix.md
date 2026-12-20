# Costruct to Costruct2 feature matrix

This matrix is the release backlog. “Parity” means equivalent user outcome,
security, and operability; it does not mean copying Costruct's schema or code.
The source audit is based on the local Costruct workspace at commit
`5457c12b28fb9e06cf7c5c7c2083048fd86d98dd` plus its uncommitted working tree
on 19 August 2026.

Status values are **present**, **partial**, **missing**, or **replaced**.

## Foundation and canvas

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Project, pages/views, folders | present | Keep `Project`, `Board`, and `ModelObjectFolder`; add no `ProjectModel` or `View` wrapper. |
| View nodes and edges | present | Keep `CanvasNode` and `CanvasEdge`; add no `ViewNode`/`ViewEdge`. |
| Reusable project items | present | Use optional `ModelObject` identity only for reuse/governance/integration. |
| Shapes, labels, images, containers, connectors | present | Keep board-local; do not create catalogue rows. |
| Pixi canvas, selection, grouping, layers, clipboard, undo/redo | present | Preserve current behaviour and tests. |
| Idle rendering and pan/zoom efficiency | present | Ticker stays stopped; frames are demand-scheduled and coalesced. |
| Route-level load isolation | present | The public shell, workspace, lightweight DBML parser, and multi-dialect conversion runtime are separate boundaries with gzip budgets enforced after every production build. |
| Realtime collaboration | present | Project WebSocket events retain immediate local delivery and use PostgreSQL fan-out across API replicas; oversized events safely become canonical-state invalidations. |
| Mobile editor shell and touch journeys | partial | Compact project actions, unpinned full-width explorer/version panels, safe-area-aware 44px tool controls, one-finger canvas pan, two-finger pan/zoom, and movement-cancelled long-press context actions have an enforced isolated 390×844 touch-browser journey. Add production-device accessibility evidence. |
| Auto-layout and collision-aware organisation | partial | BPMN/DBML retain dedicated layout. Organisation charts have deterministic top-down reporting ranks and container fitting; generic top-level items use deterministic directed-edge hierarchy ranks with dimension-aware, collision-free packing for unconnected selections. Each layout is one undoable board transaction. Add swim-lane constraints, nested-group layout, and advanced crossing minimisation only when required. |
| High-scale culling, batching, LOD, scene budgets | partial | Projected viewport culling, interactive low-detail proxies, and independent detail, animation, label, timeline-overlay, and actual GPU draw-submission budgets are measured with 10,000-object policy tests and a mixed 2,500-node/1,000-edge browser journey. Renderer, present-time, canvas-buffer, and tracked image-texture diagnostics exist; add target-device traces, full GPU-memory evidence, and agreed p50/p95 interaction budgets before launch. |

## 3D and presentation

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Pitch, yaw, distance, floor spacing, layer fading | present | Keep the lightweight projected Pixi scene. |
| User-facing camera-angle controls and fitted 3D presentation | present | Pitch, rotation, distance, presets, fit, reset, and animated 2D/3D transitions use the lightweight Pixi projector. |
| True 3D assets/materials/lighting | replaced | The lightweight projected Pixi scene supplies useful pitch, yaw, distance, floor, fade, fit, and camera presets without a second scene graph or material/asset pipeline. Add lazy true-3D assets only after a specific user outcome justifies their load and GPU cost. |
| 2D accessibility and deterministic export fallback | present | The focusable canvas retains direct editing shortcuts, while a constant-size, screen-reader-labelled object navigator traverses nodes and edges without a DOM mirror. Navigation selects and frames one object in authoritative 2D. PNG export temporarily renders a fitted top-down scene and restores the user's camera. |

## Modelling and planning

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Concept catalogue/groups/legend | replaced | Reusable `ModelObject` plus visual attributes and optional folders provide the outcome; no `Concept` tables. |
| BPMN authoring, lanes, controls, validation, XML import/export | present | Retain current implementation and semantic identities. |
| BPMN templates, template versions, instances, tombstones | replaced | Versioned BPMN 2.0 and draw.io export/import provide portable reusable process starters, while `ProjectVersion` governs the source project. Legacy template-instance/tombstone tables are intentionally excluded; admit a typed template lifecycle only after cross-project ownership, upgrade propagation, and deprecation are confirmed requirements. |
| BPMN PDF and draw.io interoperability | present | BPMN 2.0 XML, bounded nested/compressed draw.io XML, and lazy-loaded fitted A4 PDF export all project the existing process/node/edge representation. mxGeometry, typed/style-inferred shapes, sequence/message connectors, semantic round-tripping, preview reports, placement, downloads, PDF rendering, and browser journeys are covered without a parallel model. |
| DBML design, DDL import, canvas projection | present | Retain the canonical database object and board-local placements. |
| DBML live database instances and drift inspection | present | Keep encrypted credentials outside versions and API responses. |
| DBML commit history, visual migration diff, sample data | present | Database-scoped commits retain source, examples, counts, authorship, reason, restore, and working-schema detection on the existing database canvas object; generic visual changes remain available through `ProjectVersion` compare rather than a second version hierarchy. |
| PostgreSQL/MySQL/SQLite/SQL Server | present | Preserve read-only inspection. |
| Databricks dialect | present | A lazy browser-only normaliser imports common Databricks/Delta `CREATE TABLE` DDL, preserves catalog/schema identity, scalar columns, complex source types, comments, partitioning, provider, and table-property evidence, then validates the generated DBML. It adds no backend or canonical model. |
| Multiple timelines, WBS, lanes, dependencies, assignments | present | Keep relational timeline/task data and placements. |
| Timeline import/export and direct manipulation | present | Close known browser-test gaps and preserve hierarchy semantics. |
| Planner links, nudges, guided planning, delivery plans | replaced | Existing timelines, dependencies, assignments, milestones, documentation, and versions are the delivery plan. Curated delivery-review agent instructions provide guidance without durable nudge/link tables; promote workflow state only when a measured lifecycle requires it. |
| Organisation chart setup/layout | present | Reusable `ModelObject` roles project through ordinary board-local containers, nodes, and reporting edges. Starter creation, top-level/direct-report insertion, deterministic layout, catalogue discovery, selection-preserving collaboration refresh, undo, 1,001-role layout, and an isolated browser journey are covered without `Person`, `OrgChart`, `RoleGroup`, or concept tables. |
| Project documentation and element documentation | present | One searchable document table supports project-level or semantic-object links; existing project versions provide diff, restore, and history without a parallel document-version hierarchy. |
| Images and uploaded document context | present | Canvas images remain board-local. AI context uploads are conversation-owned, MIME/extension/signature validated, executable and active-XML rejecting, quota bounded, 24-hour expiring, and text/PDF/image extracted. Sanitized images are passed as vision input; exact source IDs support response citations. A production malware service and external object store remain launch infrastructure rather than local proof. |

## Versioning and governance

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Immutable project versions, compressed snapshot/diff chains | present | `ProjectVersion` is the only generic project-version primitive. |
| Version history and historical board preview | present | Keep read-only history and board snapshot endpoints. |
| Restore, compare, named release, rollback | present | Guarded restore creates safety and post-restore versions; any two immutable versions can be compared; approved versions can be published or withdrawn with release notes and audit evidence. All outcomes stay on `ProjectVersion`; there are no checkpoints or parallel release tables. |
| Project checkpoints and scoped versions | replaced | Express scope/review metadata on `ProjectVersion` and artifacts; do not copy parallel tables. |
| Review, sign-off, approval, evidence | partial | Version review assignment, approval, change requests, release gating, published-evidence locking, and UI exist; add optional multi-stage policies, scope, and richer evidence only when customer workflow requires them. |
| Audit log and mutation ledger | partial | Append-only version/review events exist; extend actor, scope, before/after digest, source, and request ID coverage to every governed mutation. |
| Roles and project collaboration | present | Expand role policy and invitations; keep server enforcement. |
| Folder-level access rules | replaced | Project roles and server-enforced BPMN control access cover the current isolation requirement. Explorer folders remain organisation-only; add per-folder ACL state only after a customer boundary cannot be expressed at project/process level. |
| Change dossiers, impact analysis, readiness scorecards | present | The version pane computes a live dossier/readiness projection from project-version compare, reviews, releases, BPMN controls, documents, tasks, agent runs, proposals, and audit evidence. It copies no scope into a dossier hierarchy. |

## AI agents and MCP

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Project-scoped MCP tokens, read/write tools, revocation | present | Retain hashed tokens, expiry, access level, and idempotency. |
| Fine-grained MCP scopes and capability grants | present | A validated capability list narrows the existing token ceiling, filters tool/resource discovery, respects current project-role demotion, and keys the dynamic server cache by capability digest without adding a permission hierarchy. |
| MCP proposals, governance, audit, rate limits | present | Writes produce reviewable, audited proposals by default; approval creates before/after project versions and privileged direct apply is explicit. Per-operation rate buckets and expiring concurrency leases are enforced before tool execution, shared through PostgreSQL in production, and remain outside project data. |
| AI chat modes | present | The editor assistant provides private persistent conversations/messages in four canonical modes: read-only Advisor, guided read-only Plan, review-gated Agent, and durable autonomous Goal. Legacy `guided` and `planning` inputs migrate to and return as `plan`. |
| Durable background agent runs and worker health | present | Leased runs, immutable baselines, provider-response checkpoint recovery, progress events, bounded automatic/manual retry, cancellation, cumulative Goal caps, no-spin boundaries, per-process concurrency, and privacy-bounded health signals are implemented. |
| Agent skills and model/provider catalogue | present | Encrypted OpenAI and Anthropic provider records control active/default models. Successful vendor refreshes populate a history-preserving catalogue; exact active USD pricing and individual approval gate selection. Model records carry provider-specific reasoning efforts, while project configuration can only narrow modes/models/credits and instructions. |
| Agent proposals, patch preview/apply/reject/rollback | partial | MCP and durable-run proposals expose operation, summary and bounded payload before review; support apply/reject, before/after versions, audit, and actionable stale-base conflict handling. Add multi-operation semantic diffs and proposal-specific rollback UX only when the worker protocol supports atomic proposal batches. |
| Usage metering, reservations, subscription gates | present | Provider-boundary token reports are idempotently converted to credits; tenant reservations prevent queue overcommit; terminal states release unused capacity; organisation, billing, and admin surfaces expose usage. The append-only ledger remains outside canvas and project versions. |
| Document-aware AI context | present | Users select up to five project documents and attach bounded expiring uploads. Text/Markdown/CSV/JSON/XML and PDF contribute extracted text; sanitized raster images contribute vision blocks. The worker prompt carries exact `[document:uuid]` and `[upload:uuid]` identifiers and chat renders matching citation chips. |

## Public product, accounts, billing, and administration

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| Branded login and project picker | present | Costruct identity is applied across public, account, project, and workspace surfaces. |
| Registration, refresh rotation, invitations, project membership | present | Public registration uses the secure API, production requires verification, email-bound expiring invitations resolve into existing memberships, and keyed client/account admission is shared through PostgreSQL; add user-facing session management. |
| Password reset, email verification, OAuth | partial | Hashed expiring single-use verification/reset flows, SMTP delivery, public screens, reset-driven session revocation, and Authlib OAuth2/OIDC with PKCE, signed state and external identity links are present. Google and GitHub are configured locally; Microsoft remains hidden until credentials and live provider monitoring are supplied. |
| First-run onboarding and demo projects | partial | Seed exists; add safe disposable demos and persisted onboarding. |
| Public home, feature pages, comparison, responsive nav | present | Responsive home, platform, governance, pricing, sign-in, and registration entry are separated from the lazy workspace bundle. |
| Pricing and entitlement display | present | Public tiers and enforced project/member limits come from one authoritative API catalogue; reconciled subscription state selects the organisation plan without copying entitlements. |
| Stripe checkout, portal, subscriptions, webhooks, credits | partial | Hosted checkout and portal, signature verification, idempotent retryable webhook reconciliation, scheduled current-state convergence, test/live isolation, manual overrides, plan-gated AI credits, and admin diagnostics are present; add launch evidence. |
| Organisation accounts, roles, branding, quotas | partial | A lean organisation boundary owns plan selection, project placement, owner/admin/member self-service, administrative roles, billing visibility and enforced quotas without wrapping the project model; organisation branding remains optional depth. |
| Platform and organisation admin consoles | partial | Protected platform administration covers users, explicit AI-skill CRUD, organisations, platform AI/provider tests and health history, BYOK rollout gates, plan entitlements, latency/token/credit/failure/organisation usage, privacy-minimised aggregates, data-rights routing, suspension, billing diagnostics, proposal backlog, support routing and audit. Organisation owners manage membership, bounded project AI policy, and write-only OpenAI/Anthropic/Gemini/Azure/custom connections with tested model admission. Live infrastructure/provider health remains a launch gate. |
| Support chat, tickets, routing, status history | partial | Private requester cases, bounded append-only conversation/status history, admin filters, priority, assignment, lifecycle controls, and optional SMTP requester emails on staff replies exist outside project content. Add SLA/escalation policy, retention operations, and attachment controls. |
| Terms, privacy, cookie and consent surfaces | partial | Public legal routes, explicit consent/reset, accurate analytics disclosure, credential-free personal export, and an audited access/export/correction/restriction/deletion queue exist; complete jurisdiction-specific legal and retention review before launch. |
| Product analytics and site-visit tracking | present | Opt-in first-party events use a fixed catalogue and surface only, omit credentials and every person/device/network/URL/project identifier, have aggregate admission limits and admin reporting, and are deleted after 30 days by default. |

## Production operations

| Capability | Status | Costruct2 delivery rule |
| --- | --- | --- |
| PostgreSQL runtime | partial | Driver, production configuration, portable SQL, health probing, and PostgreSQL migration/drift/reversal CI exist; add production-shaped integration and load evidence. |
| Containers, reverse proxy, TLS/security headers | partial | Reproducible images, Compose, Nginx CSP/security headers, host validation, startup guards, and CI image/config validation exist; attach and verify a managed TLS edge. |
| PostgreSQL realtime fan-out and presence | partial | PostgreSQL LISTEN/NOTIFY, cross-process proof, origin de-duplication, normalized sources, project sequences, reconnect/self-heal, bounded invalidation, tab-deduplicated TTL presence, active/idle and board details, separate MCP activity, and dual-opt-in board pointers are implemented. Add production-shaped soak/capacity evidence. |
| Background worker and scheduler | present | Separately scalable least-privilege agent and scheduler services provide governed provider execution, bounded concurrency, lease recovery, node heartbeats, Stripe current-state convergence, cross-replica scheduling, and bounded operational cleanup. Neither introduces project-domain models. |
| Backups and tested restore | partial | Guarded PostgreSQL backup/restore scripts and a runbook exist; automate off-site retention and record an isolated recovery drill. |
| Health/readiness, metrics, traces, structured logs, alerts | partial | Liveness/readiness, privacy-minimised structured request logs, request IDs, protected component health, bounded Prometheus metrics, per-replica scrape guidance, and actionable alert rules are present; add distributed traces and production receiver/rehearsal evidence. |
| Security hardening | partial | Password hashing, scoped access, encrypted DB credentials, token hashing, admin enforcement, explicit cookie-route CSRF enforcement, privacy-minimised cross-replica authentication abuse limits, response headers/CSP, URL-safe WebSocket authentication, live-database destination allowlists, resolved SQLite roots, bounded/signature-checked browser imports, archive-expansion limits, CI dependency audits, and a committed-secret-pattern gate exist; add infrastructure egress evidence, host-level secret scanning, and penetration review. |
| Accessibility, browser/mobile coverage, load tests | partial | CI enforces isolated desktop/mobile journeys, serious/critical automated WCAG checks, collaboration and export flows, stopped-idle rendering, 2,500-node canvas budgets, and a bounded authenticated PostgreSQL API concurrency gate. Add production-shaped soak/capacity evidence plus manual keyboard, screen-reader, target-browser, and production-device review. |

## Non-negotiable exclusions

The following Costruct structures are not parity requirements: `ProjectModel`,
`Concept`, `ConceptGroup`, `View`, `ViewNode`, `ViewEdge`, duplicate stable IDs,
`ProjectCheckpoint`, generic `ScopedVersion`, or row-copying history. Their
user-visible outcomes must be delivered through the lean model above.
