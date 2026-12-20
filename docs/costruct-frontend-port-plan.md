# Costruct frontend parity audit and port result

Audit date: 21 August 2026. The reference is the local
`costruct/archi_collab_proj` working tree. Costruct2 retains the lean
`Project` / `Board` / `CanvasNode` / `CanvasEdge` model rather than importing
Costruct's legacy canonical hierarchy.

Evidence labels are deliberately narrower than “delivered”:

- **Browser verified** — exercised in the isolated Playwright suite.
- **API/component verified** — automated backend or frontend tests cover the
  behaviour, but the complete user journey is not claimed as browser proof.
- **Implemented; external verification required** — code and local tests exist,
  but a live provider, credential, infrastructure, device, or human review is
  still required.

| # | Costruct outcome | Port result | Evidence and acceptance boundary |
| ---: | --- | --- | --- |
| 1 | Editorial public home | Browser verified | The normal-scrolling editorial home, animated model plate and responsive composition are covered by browser accessibility and component tests. |
| 2 | Public fonts and wordmark | Browser verified | Self-hosted Archivo/Bodoni assets and the Costruct brand render across public and editor surfaces. |
| 3 | Responsive public navigation | Browser verified | Public navigation and compact layouts remain inside their viewport. |
| 4 | Public pricing | API/component verified | `/pricing` renders the authoritative API plan catalogue; no duplicated frontend price table is used. |
| 5 | Branded sign-in and registration | Browser verified | Browser journeys sign in through the Costruct account shell; verification and recovery have component coverage. |
| 6 | Official social-provider marks | API/component verified | Google, Microsoft and GitHub marks render from code-native vectors and unavailable providers are visibly disabled. |
| 7 | Google social authentication | API/integration verified; live provider not rerun | PKCE, signed state, callback bridging and external identity persistence are tested locally. A real Google redirect remains credential/provider evidence. |
| 8 | GitHub social authentication | API/integration verified; live provider not rerun | OAuth2 PKCE/state and account-link boundaries are automated; a live redirect is not inferred from those tests. |
| 9 | Microsoft social authentication | Implemented; external configuration required | Provider support is hidden while its client ID/secret are absent. |
| 10 | Verification, password reset and invitations | API/component verified | Expiring hashed single-use actions, session revocation and invitation membership are server tested. |
| 11 | Project picker and project cards | Browser verified | Authenticated browser journeys pass through the Mission Control project home before opening a board. |
| 12 | Compact editor header | Browser verified | Desktop/mobile actions, overflow, viewport bounds and touch targets are exercised in Playwright. |
| 13 | Logo links home | Browser verified | The editor uses the Costruct wordmark and real home/project navigation. |
| 14 | Back to projects | Browser verified | Workspace routing retains a dedicated project-home return path. |
| 15 | Remove legacy identity and catalogue shapes | Browser and repository verified | Browser checks exclude legacy artwork; all legacy public assets and palette code are removed. Retired saved image URLs resolve to a neutral compatibility placeholder. |
| 16 | Explorer folders initially collapsed | API/component verified | First-open state is covered without changing project data. |
| 17 | Explorer session memory | API/component verified | Expansion state is stored per project for the browser session. |
| 18 | Stopped Pixi ticker / render on demand | Browser verified | The static-canvas journey proves bounded settle frames followed by zero idle presentations. |
| 19 | Efficient pan/zoom | Browser verified | Camera gestures use retained presentation inside the culling window rather than rebuilding the scene. |
| 20 | Large-board culling, LOD and budgets | Browser verified | The large DBML-shaped scene enforces visible/detail/draw budgets. Device/GPU soak remains an external gate. |
| 21 | Projective 3D surfaces | Browser verified | Timelines, generic tokens, BPMN and DBML use the shared pinhole/projective path. |
| 22 | Camera angle controls | Browser verified | Every camera preset is exercised across all model families. |
| 23 | Stable mesh path | Browser and component verified | Projective-surface counters and geometry tests guard the bounded mesh path; target-GPU soak is not claimed. |
| 24 | 3D-safe export and interaction | Browser verified | Projected interaction remains available and export restores the active camera. |
| 25 | Timeline direct manipulation | Browser verified | Pointer journeys move and resize scheduled work with persisted dates and lanes. |
| 26 | Same-lane reorder | Browser verified | The exact compact sibling reorder persists after refresh. |
| 27 | Cross-lane movement | Browser verified | First-gesture cross-lane movement and full-container movement both persist. |
| 28 | WBS indent/outdent | Browser verified | Nested branches indent and outdent against the authoritative outline. |
| 29 | BPMN lane handles and swapping | Browser verified | Lane drop rails, subtree movement and persisted order are exercised. |
| 30 | BPMN containment and auto-expansion | Browser verified | Content dropped beyond lane/process bounds reparents and expands the full required hierarchy. |
| 31 | BPMN authoring/governance/interchange | Browser and component verified | Typed authoring, controls, validation, XML/draw.io and lazy PDF paths use existing board records. |
| 32 | DBML design, versions, examples and Databricks | Browser and component verified | Browser journeys cover DDL/Databricks preview, database placement and database-scoped versions. |
| 33 | Organisation charts | Browser verified | Reusable roles and board-local reporting layout are exercised without a parallel chart hierarchy. |
| 34 | Version-control pane | Browser and API verified | History, compare, preview, restore, reviews, releases and rollback remain on `ProjectVersion`. |
| 35 | Dossier and readiness | API/component verified | The live projection evaluates contextual quality, all BPMN controls, task description/schedule/ownership, versions, reviews, rollback, permissions, runs and proposals. |
| 36 | Project/element documentation | API/component verified | Searchable Markdown links to the project or an existing semantic object and is selectable as AI context. |
| 37 | AI inside the editor | Browser verified | Desktop canvas actions and the mobile action menu open/focus the assistant with bounded selection context. |
| 38 | AI chat workflow | API/component verified | Private paginated sessions, hard-enforced Advisor/Plan/Agent/Goal modes, readiness/planning journeys, uploads, citations, progress, cancellation, retry, proposal preview, durable Goal checkpoints and stale-baseline handling are automated. Billable provider smoke tests are opt-in and require an administered credential. |
| 39 | Project AI administration and private skills | API/component verified | Project admins narrow models, skills, modes, context, write policy, uploads, instructions and credit budgets; enforcement is server-side. |
| 40 | Platform AI administration and governed agents/MCP | API/component verified | Encrypted OpenAI/Anthropic configuration, model refresh, exact-pricing admission, per-model reasoning capabilities, provider checks, health history, usage/failure monitoring, durable runs, Goals, proposals, MCP scopes and revocation are tested without exposing provider credentials. |
| 41 | Editor support agent | API/component verified | Private tickets, requester history and platform routing are tested; live notification/SLA operations remain future depth. |
| 42 | Protected platform-admin/data/organisation operations | API/component/migration verified | `/admin` has an explicit denied route, multiple platform admins are allowed with a last-active-admin safeguard, AI-skill CRUD is the only mutable generic data object, organisation AI policy bounds projects, and production bootstrap runs migrations before audited admin grants. |

## Explicitly excluded canonical layers

`ProjectModel`, `Concept`, `ConceptGroup`, `View`, `ViewNode`, `ViewEdge`,
duplicate stable IDs, `ProjectCheckpoint`, generic `ScopedVersion`, and row-copy
history remain excluded. Their accepted user outcomes use the lean records above.

## Recorded local verification

- Backend: 183 tests pass from the backend project configuration.
- Frontend: 86 Vitest files / 370 tests pass.
- Browser: 23 isolated Playwright journeys cover public/account accessibility,
  the project/editor shell, mobile/touch/long press, BPMN, DBML, organisation
  charts, timelines, 3D presets, demand rendering, collaboration and export.
- A production TypeScript/Vite build and enforced route bundle budgets pass.
- A fresh SQLite database migrates to Alembic head `3c4d5e6f7a8b` and seeds.

Live OAuth redirects, OpenAI, SMTP, Stripe, production PostgreSQL, managed TLS,
device/GPU soak, penetration testing and jurisdiction-specific review remain
external launch evidence. They are not labelled browser verified.
