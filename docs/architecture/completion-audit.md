# Costruct2 port completion and launch-boundary audit

Audit date: 21 August 2026. This document records what the repository proves
locally after the Costruct-to-Costruct2 port. It does not turn provider or
production-infrastructure assumptions into delivery claims.

## Result

The accepted port outcomes are implemented on the lean Costruct2 foundation:

- `Project`, `Board`, `CanvasNode` and `CanvasEdge` remain the visual content
  boundary; optional `ModelObject` identity supports reuse and governance;
- `ProjectVersion` remains the single generic immutable history chain;
- public, account, project-home and editor surfaces use the Costruct identity;
- the demand-rendered canvas supports bounded large scenes, timelines, BPMN,
  DBML, organisation charts and component-aware projective 3D;
- editor AI provides private paginated conversations, hard-enforced advisor and
  governed agent boundaries, readiness/planning journeys, safe expiring
  context, exact source citations and reviewable proposal payloads;
- project, organisation and platform AI policy is intersected and enforced by
  the API, with provider health history and operational usage/failure views;
- platform administration supports multiple audited administrators with a
  last-active-admin safeguard; generic data-object mutation remains restricted
  to validated AI-skill CRUD; and
- production bootstrap migrates before an explicit administrator grant.

No Costruct `ProjectModel`, `Concept`, `ConceptGroup`, `View`, `ViewNode`,
`ViewEdge`, `ProjectCheckpoint`, or generic `ScopedVersion` hierarchy was
copied. Typed AI, support, billing, authentication and operational records have
their own privacy or lifecycle requirements but do not form another project
content model.

## Evidence grades

The detailed 42-row result is in `docs/costruct-frontend-port-plan.md`. Its
labels have strict meanings:

- **Browser verified** means an isolated Playwright journey exercises the
  user-visible outcome.
- **API/component verified** means automated server or component coverage
  exists, without claiming an end-to-end live-provider journey.
- **External verification required** identifies provider credentials,
  infrastructure, target devices, or human review outside this repository.

## Local verification record

- 183 backend tests pass when pytest runs from `backend`, loading its async test
  configuration.
- 86 frontend test files / 370 tests pass.
- 23 Playwright journeys pass from a freshly migrated and seeded database.
- The production TypeScript/Vite build and bundle budgets pass. The recorded
  build keeps the public initial graph at 125.0 KiB gzip and the workspace
  static graph at 377.5 KiB gzip; the explicit multi-dialect conversion runtime
  remains deferred.
- Fresh SQLite migration and the developer database both report Alembic head
  `3c4d5e6f7a8b`.
- Upload tests cover MIME/extension/signature validation, executable/active XML
  rejection, a bounded safety signature, PDF text extraction, sanitized image
  vision input, quotas, expiry and citations. This is not a claim that a
  production malware service or external object store was exercised.

## Deliberately replaced depth

The following source mechanisms are replaced by smaller existing boundaries:

- true material/asset 3D is replaced by the measured projected Pixi scene;
- BPMN template-instance/tombstone tables are replaced by portable BPMN 2.0 and
  draw.io plus the existing project-version chain;
- planner nudges and a parallel dossier model are replaced by timelines,
  documents, conversations and a read-only readiness projection; and
- folder ACLs are replaced by project roles and server-enforced controlled
  process access until a distinct customer boundary exists.

## External launch evidence still required

Local code cannot close these gates:

- live Google/GitHub/Microsoft redirect verification and credential rotation;
- a real OpenAI Responses completion, usage reconciliation and provider outage
  exercise;
- production PostgreSQL integration/load evidence, managed TLS, egress policy,
  backup retention and an isolated restore drill;
- live SMTP and Stripe checkout/portal/webhook reconciliation;
- target desktop/mobile browser, keyboard, screen-reader, GPU-memory and soak
  evidence;
- a production malware scanning/object-storage boundary for uploaded context;
  and
- penetration, infrastructure, privacy, retention and jurisdiction-specific
  legal review.

Costruct2 should remain private until those gates have recorded owners and
evidence. They should not be closed by documentation wording or copied models.
