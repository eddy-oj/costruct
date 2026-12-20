# Costruct

Costruct is a collaborative visual modelling, planning, and governance
workspace for people, systems, data and AI agents.

The architectural rules are recorded in
[`docs/architecture/minimal-domain-model.md`](docs/architecture/minimal-domain-model.md).
The table-by-table canonical, feature, and operational admission decision is
recorded in
[`docs/architecture/model-admission-audit.md`](docs/architecture/model-admission-audit.md).
The final cross-repository implementation result and the explicit boundary
between local code and external launch evidence are recorded in
[`docs/architecture/completion-audit.md`](docs/architecture/completion-audit.md).
The user-visible 42-row Costruct frontend comparison, port decision and current
acceptance status are recorded in
[`docs/costruct-frontend-port-plan.md`](docs/costruct-frontend-port-plan.md).
The demand-rendered canvas, large-scene level-of-detail policy, and measured
acceptance thresholds are documented in
[`docs/architecture/canvas-performance-budgets.md`](docs/architecture/canvas-performance-budgets.md).
The shared-model mobile interaction policy is documented in
[`docs/architecture/mobile-editor.md`](docs/architecture/mobile-editor.md).
The model-free, edge-aware generic canvas layout boundary is documented in
[`docs/architecture/generic-canvas-layout.md`](docs/architecture/generic-canvas-layout.md).
The reusable-role, board-local organisation-chart projection is documented in
[`docs/architecture/organisation-charts.md`](docs/architecture/organisation-charts.md).
The draw.io-to-existing-BPMN adapter boundary is documented in
[`docs/architecture/bpmn-drawio-interoperability.md`](docs/architecture/bpmn-drawio-interoperability.md).
The single-chain review and release lifecycle is documented in
[`docs/architecture/version-governance.md`](docs/architecture/version-governance.md).
Route-level transfer boundaries and their enforced build budgets are documented
in [`docs/architecture/route-load-budgets.md`](docs/architecture/route-load-budgets.md).
Provider-boundary credit reservations and usage accounting are documented in
[`docs/architecture/ai-usage-metering.md`](docs/architecture/ai-usage-metering.md).
Private support routing and the legal/consent boundary are documented in
[`docs/support-and-privacy.md`](docs/support-and-privacy.md).
Structured request diagnostics, protected component health, and CI quality
gates are documented in
[`docs/operations/observability-and-ci.md`](docs/operations/observability-and-ci.md).
The bounded Prometheus surface, scrape topology, and alert rules are documented
in [`docs/operations/metrics-and-alerts.md`](docs/operations/metrics-and-alerts.md).
The isolated browser, mobile, accessibility, and canvas CI gate is documented
in [`docs/operations/browser-quality.md`](docs/operations/browser-quality.md).
The bounded authenticated PostgreSQL API concurrency gate and production soak
boundary are documented in
[`docs/operations/api-load-smoke.md`](docs/operations/api-load-smoke.md).
The browser/API authentication, CSRF, CORS, and security-header boundary is
documented in
[`docs/operations/web-security-boundary.md`](docs/operations/web-security-boundary.md).
The privacy-minimised, cross-replica authentication abuse controls are
documented in
[`docs/operations/auth-abuse-controls.md`](docs/operations/auth-abuse-controls.md).
The production allowlist for outbound live-database connections and its
network-enforcement boundary are documented in
[`docs/operations/database-egress-policy.md`](docs/operations/database-egress-policy.md).
The bounded browser-only image, DDL, BPMN, and XLSX import boundary is
documented in
[`docs/operations/browser-import-safety.md`](docs/operations/browser-import-safety.md).
The fine-grained MCP authority and distributed rate/concurrency boundary is
specified in
[`docs/architecture/mcp-capability-and-rate-policy.md`](docs/architecture/mcp-capability-and-rate-policy.md).

## Local development

Requirements: Python 3.12+, Node.js 22+, and npm.

```bash
make setup
make migrate
make seed
make dev
```

`make dev` starts the frontend, API, and AI worker. The worker requires
`AGENT_WORKER_SECRET`, database access, and the same
`AI_PROVIDER_CREDENTIAL_SECRET` as the API. OpenAI and Anthropic credentials
are administered through the platform AI console and stored encrypted in the
database; optional environment values are one-time bootstrap inputs only.
When the platform BYOK gate is enabled, organisation owners and administrators
can also connect OpenAI, Anthropic, Google Gemini, Azure OpenAI, or one custom
OpenAI-compatible endpoint from **Organisation settings → AI providers**.
Those credentials are write-only, use the same encryption boundary, and are
resolved only for projects in that organisation. Organisation-key runs still
require a paid Costruct plan, but record tokens and provider request IDs without
reserving or deducting Costruct AI credit. The rollout gates default off.
Queued AI chat requests remain pending until it is running. Social providers must register the
native FastAPI callback under `API_PUBLIC_ORIGIN`, for example
`http://localhost:8010/api/v1/auth/social/google/callback`. Django-allauth
callback URLs are not supported. To run the services separately, use:

```bash
make dev-backend
make dev-worker
make dev-frontend
```

To import compatible development credentials from the legacy Costruct env and
its site-scoped Django social applications without printing secret values, run:

```bash
cd /path/to/costruct2
/path/to/costruct/archi_collab_proj/.venv/bin/python scripts/import_costruct_environment.py \
  --source-env /path/to/costruct/.env.development \
  --legacy-project /path/to/costruct/archi_collab_proj \
  --site-id 1 \
  --target .env
```

The importer maps Google, GitHub, Microsoft, OpenAI, Anthropic, SMTP, and Stripe
service credentials. Provider credentials are re-encrypted with the independent
Costruct 2 provider-credential secret before the target file is written. It deliberately does not reuse the legacy Django signing key or
database connection, because Costruct 2 has a different authentication boundary
and database schema. Stripe catalogue rows are imported separately after the
Costruct 2 billing migration:

```bash
/path/to/costruct/archi_collab_proj/.venv/bin/python scripts/export_costruct_billing_catalog.py \
  --legacy-project /path/to/costruct/archi_collab_proj \
  --source-env /path/to/costruct/.env.development \
  --output /tmp/costruct-billing-catalog.json
cd backend
uv run alembic upgrade head
uv run python scripts/import_billing_catalog.py /tmp/costruct-billing-catalog.json
```

The export above produced the original (v1) catalogue. The maintained catalogue
is now `deployment/bootstrap/costruct-billing-catalog.json` in the
`costruct-billing-catalog-v2` format: three plans on sale (Evaluation, Team,
Enterprise) plus the retired Individual plan, kept hidden, every hosted and self-hosted monthly/yearly price for the
current `2026-12-r3` catalogue, the original Pro and Team prices kept as non-public
`2025-legacy` prices so existing subscriptions keep reconciling, and all four
prepaid AI credit packs. Create or verify the Stripe Products and Prices with
`scripts/stripe_subscription_catalog.py` (read-only `plan` by default; live
creation needs an explicit confirmation). See
[docs/stripe-live-catalogue-plan.md](docs/stripe-live-catalogue-plan.md). API
secrets are never written to the catalogue JSON.

Open <http://localhost:5173>. The API listens on <http://localhost:8010>, and
Vite proxies API and WebSocket traffic there by default. The seeded account is
`demo@example.com` with password `demo-password`.

SQLite is used for local development. Production uses PostgreSQL through the
same portable SQLAlchemy domain model. See
[`docs/operations/private-launch.md`](docs/operations/private-launch.md) for the
container, environment-validation, backup, and recovery workflow.

## Import mapped timeline workbooks

The workbook importer reads every worksheet in an `.xlsx`, maps its headings
and status values through `config/timeline_workbook_mapping.yml`, and creates
project-level timelines. Accountable and responsible names are split on commas,
slashes, or semicolons and become project users and task assignments. Users
created without an email remain visibly flagged in the Project explorer until
an email is added through **Edit project user**.

```bash
cd backend
../.venv/bin/python scripts/import_timeline_workbook.py \
  --workbook ../local_inputs/transition-governance-source.xlsx \
  --config ../config/timeline_workbook_mapping.yml \
  --project-name "Transition Governance Import Demo" \
  --board-name "Imported timelines" \
  --replace-project
```

Imported timelines appear under **Explorer → Items → Timelines**. Drag the `＋`
handle beside a timeline onto the canvas to place and view that existing
timeline. Workbook files in `local_inputs` are ignored by Git.

## BPMN process maps

Use **Add element → BPMN process map**, then place the map on the canvas. A new
map starts with two fitted lanes. The selection toolbar and right-click menu can
add tasks, typed events, gateways, data objects, annotations, pools, and lanes;
auto-layout the process; validate its flow; and export BPMN 2.0 XML with diagram
geometry and governance-control extensions, an interoperable `.drawio` file, or
a fitted A4 landscape PDF. The PDF adapter is loaded only when it is requested.
The same catalog can import `.bpmn` or `.xml` BPMN 2.0 files, including BPMN DI
positions and governance controls, plus bounded BPMN-like `.drawio` XML.
The import modal previews a coalesced, human-readable adjustment report and can
place the process at a clicked canvas position, add it to another existing page,
or create and populate a new page. Connect flow nodes with
the Line or Arrow tool to create directed BPMN sequence flows, and drag a process
element between lanes to reparent it.

Task names should state the business action, while deterministic or non-deterministic AI classification belongs
in the activity metadata. See [BPMN activity names and execution classification](docs/architecture/bpmn-activity-classification.md).

**Governance controls** attach control ownership, frequency, risk, status,
assertions, evidence, execution/testing details, and key-control status to tasks
and gateways. Project owners and administrators can also restrict process edits
to selected project editors. That restriction is enforced by the board API, not
only by the canvas interface.

## Organisation charts

Use **Add element → Organisation chart** to place a starter chart backed by
reusable roles. Select the chart to add a top-level role, or select a role to add
a direct report; **Auto layout chart** deterministically repacks the reporting
structure in one undoable operation. Roles appear in the Model Explorer and can
be reused on other boards. The chart, placements, and reporting lines stay on
the existing board as ordinary canvas containers, nodes, and edges—there is no
parallel organisation-chart or concept hierarchy.

## Database models and live instances

Explorer → **Databases** groups each canonical DBML model with any live database
instances attached to it. Use **Add → Database** to design a model, then use the
`+` action beside that database to connect Local, Development, Test, Staging, or
Production instances. PostgreSQL, MySQL, SQLite, and SQL Server are supported.
Expanding an instance discovers its tables lazily; the search action beside a
table previews and searches records. A selected record can become a reusable
linked Item or be placed directly on the canvas. Linked objects retain a source
snapshot and are never deleted when the source row disappears.

For a substantial import example, see
[`samples/commerce-platform-100-tables.dbml`](samples/commerce-platform-100-tables.dbml).
It demonstrates 100 tables split evenly across ten PostgreSQL schemas, five
reusable `TablePartial` fragments, and fully qualified cross-schema references.

Connection credentials are encrypted at rest and excluded from project
versions and API responses. Set `DATABASE_CONNECTION_SECRET` separately from
`JWT_SECRET` in production. The backend generates only inspection and `SELECT`
queries for this feature, but connected accounts should still be read-only.
Production also requires `DATABASE_OUTBOUND_POLICY=allowlist` (recommended) or
an explicitly selected `public_only` policy; an infrastructure egress rule must
enforce the same destination boundary because application DNS checks alone
cannot prevent rebinding between validation and connection.
SQLite paths refer to the backend host's filesystem. SQL Server additionally
requires Microsoft ODBC Driver 18 on the backend host; the Python `pyodbc`
driver is installed by the backend package.

## Local AI clients (MCP)

Open a board and choose **AI access** in the top bar to create a project-scoped
MCP token and copy a credential-free configuration for VS Code, Codex, or
Claude Code. The local Streamable HTTP endpoint is
`http://localhost:8010/mcp/<project-id>/mcp`. Read tokens expose inspection.
Proposal tokens expose idempotent change tools, but those tools create an inert
proposal for review instead of silently mutating the project. Direct-write
tokens are an explicit administrator-only exception. See
[docs/mcp-local-clients.md](docs/mcp-local-clients.md) for the tool model and
manual configuration. MCP requests have per-operation rate limits and a
four-request concurrency ceiling per token. Production coordinates admission
across API workers through PostgreSQL and refuses the development-only local
limiter. Dedicated managed-architecture tools can atomically create or
losslessly reconcile a keyed native board and its design document, with
proposal-first governance, board-revision and canonical-hash preconditions, and
no authority to imitate BPMN. Native DBML tools can validate semantic schemas,
create and read canonical database models, and apply revision-guarded updates
through the same specialist and immutable-version path as the application.
They can also atomically validate and version native example rows and concise
version documentation; omitted examples are preserved on update and deliberate
replacement is digest-bound and idempotent.

Editors can also queue durable provider-neutral agent runs from the same panel.
Runs are leased to workers, checkpointed, retried within a bounded attempt
budget, tied to an immutable base version, and protected by an organisation
credit reservation. Provider token usage is idempotently metered and unused
capacity is released at terminal states. Plan mode presents a reviewable plan;
accepted plans hand off to Agent mode. Agent mode validates and applies a bounded
change automatically, refuses stale baselines, records an immutable version, and
offers guarded undo. Production Compose runs
a separately scalable, bounded-concurrency provider-neutral worker. Each lease
resolves its approved OpenAI or Anthropic model and supported reasoning effort
from the database catalogue. OpenAI response IDs are checkpointed so a
replacement worker resumes rather than duplicates in-flight work. The worker contract is documented in
[docs/agent-workers.md](docs/agent-workers.md).

## Project documentation

Choose **Docs** in a workspace to create searchable Markdown documentation for
the whole project or attach it to an existing reusable model item. Documentation
is included in ordinary project versions and guarded restore; there is no
parallel document-version model. Read-only MCP clients can inspect the document
index and use `search_project_documents` to retrieve bounded source content for
agent context.

## Account lifecycle

Registration can require email verification, and the public account screens
support verification resend and password reset. Both flows use hashed,
single-use, expiring tokens; completing a password reset revokes every refresh
session for that account. Production startup requires verification plus an SMTP
host and sender address. Configure `EMAIL_VERIFICATION_REQUIRED`, `SMTP_HOST`,
`SMTP_FROM_ADDRESS`, and optional SMTP credentials from the environment.

Project administrators invite people by email instead of requiring a
pre-existing account. Invitation links are hashed at rest, email-bound,
single-use, replaceable, revocable, and expire after seven days. Acceptance
creates the ordinary `ProjectMembership`; invitations do not become another
project identity or versioning layer.

## Billing and entitlements

Costruct-hosted plans cost $6 per editor a month ($60 a year); viewers are
free. Self-hosting is free, including production, for up to three editors;
from four editors every editor is $5 a month ($50 a year). Team has no editor
cap; Enterprise adds support, SLA and contract extras by agreement. Billing
administrators can add or remove editor seats from Billing. Team starts at one
editor; Individual is no longer sold because Team costs the same per editor.
Organisation owners and administrators can choose Team,
Costruct-hosted or self-hosted,
monthly or yearly, through Stripe-hosted Checkout (self-hosted licences stay off
sale until `SELF_HOSTED_SALES_ENABLED` is set and a licence signing key exists;
see [LICENSING.md](LICENSING.md)), and manage an existing subscription in Stripe's hosted
customer portal. Self-service cancellation always stops renewal at the end of
the current billing period, so the paid plan and its usage entitlements remain
available until that boundary. Portal sessions fail closed if Stripe exposes
immediate cancellation. Signed webhooks reconcile the provider's current subscription
state into the organisation's catalogue plan. The local ledger is idempotent
and retryable, stores only a payload digest, and never stores payment details or
raw webhook bodies. Platform administrators can inspect failures and trigger a
current-state reconciliation from the private admin console. A separately
scalable scheduler also re-fetches stale subscription state, so missed webhook
delivery converges without user action. Its bounded cleanup removes only
expired authentication, invitation, idempotency, MCP admission, successful
webhook, consented analytics, and stale worker records; project and governance
history is retained.

For local test mode, set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` in
`.env`, then seed or import the database-backed tier and credit-pack catalogue.
Production requires live-mode values. Deployment and
webhook setup are documented in
[docs/operations/private-launch.md](docs/operations/private-launch.md), with
scheduler scope and retention in
[docs/operations/scheduler.md](docs/operations/scheduler.md).

The legacy `/api/billing/stripe/webhook/` endpoint remains available as a
signature-verifying compatibility alias. This lets an existing Costruct
webhook move with the service before its Stripe Dashboard URL is changed to
the canonical `/api/v1/billing/webhooks/stripe` route.

Optional first-party analytics are disabled until a visitor explicitly opts
in. The fixed public event catalogue stores no account, browser, network, URL,
query, free-text, or project identity; admins see aggregates and the scheduler
deletes raw event rows after 30 days by default. Privacy choices can be reset
from the public browser-storage page.

Project WebSocket events use process-local delivery in development and
PostgreSQL `LISTEN`/`NOTIFY` fan-out in production. This keeps the existing
project event contract across horizontally scaled API containers. Monotonic
project sequences let reconnecting clients detect missed events and reconcile
from the canonical API state. A 90-second operational presence lease powers the
active/idle project roster and tab deduplication; optional board pointers are
gated off by default at both project and user level and are never persisted.
Oversized notifications become bounded project invalidation signals.

## Support and legal information

Signed-in users can open private support requests from the project picker,
follow status history, and reply to the platform team. Platform administrators
route, prioritise, assign, and resolve cases from the private console. The same
private area provides an immediate credential-free personal-data export and
auditable access, export, correction, restriction, or deletion requests;
deletion is reviewed rather than automatically destroying shared work. Public
terms, privacy, and browser-storage pages are available at `/legal/terms`,
`/legal/privacy`, and `/legal/cookies`.

## Verification

```bash
make test
make test-e2e
make check-branding
```

The end-to-end suite uses the installed Google Chrome binary and starts the
FastAPI and Vite development servers on ports 8010 and 5174 for the test run.

## Licence

Costruct is source-available under the [Business Source License 1.1](LICENSE).
Development, testing, security review, and evaluation are free, and so is
production use by organisations with up to three editors; larger production
use needs a paid plan. Each release becomes available under the GNU Affero General
Public License, version 3 or later, four years after its first public
distribution. See [LICENSING.md](LICENSING.md), [TRADEMARKS.md](TRADEMARKS.md),
and [CONTRIBUTING.md](CONTRIBUTING.md).
