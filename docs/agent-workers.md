# Durable agent workers

Costruct2 stores only the workflow state an agent run must retain. `AgentRun`
holds the instructions, immutable base project version, lease/checkpoint, retry
state, and outcome. `AgentRunEvent` is its append-only lifecycle history.
Project content remains in the existing lean domain model. Routed specialist
steps are durable `AgentRunStep` records, and ordered multi-domain operations
remain auditable through `ProjectChangeProposal` plus its child change-set rows.

## Lifecycle

1. An editor queues a run in **AI workflows and access**. Costruct2 atomically
   saves a compact project version, binds the run to it, and reserves the
   selected AI-credit budget against the organisation plan.
2. A worker leases the oldest eligible run with
   `POST /api/v1/agent-worker/lease`. The raw lease token is shown only in that
   response; the database stores its digest.
3. Heartbeats renew the bounded lease and persist progress plus resumable route
   and specialist checkpoints. Completed siblings are reused after a process or
   host failure; only unfinished steps are leased again. Provider response IDs,
   sanitized validation findings, actual Model/Depth attribution, and usage are
   bound to the durable step.
4. Completion records idempotent provider usage and releases unused reservation.
   Advisor and Plan record read-only output. Plan presents its structured plan for
   user review and hands accepted work to Agent mode.
5. Agent completion validates one bounded atomic change set, compares current
   project state to the immutable run baseline, and applies every ordered
   specialist operation in one transaction. A stale or invalid child operation
   rolls back the entire set. Success records one immutable applied version and
   exposes guarded undo; the proposal and child rows remain audit evidence.

## Worker authentication

Worker routes require `X-Costruct-Worker-Secret`. Set an independent random
`AGENT_WORKER_SECRET` of at least 32 characters. Production startup refuses a
missing, short, or reused worker secret. This is platform infrastructure access,
not a project member credential, and must only be available to the worker
runtime.

The lease response contains bounded project context but no database connection
credentials, MCP secrets, refresh tokens, or provider secrets. Provider/model
configuration and per-model reasoning efforts are recorded on a run only as
non-secret attribution.

## Production runtime

Compose runs `python -m app.agent_worker` as a separate, unprivileged,
least-privilege service. It receives a dedicated database URL whose role can
only read platform and organisation provider configuration, model catalogues,
project/organisation resolution boundaries, and pricing rows, plus the
independent `AI_PROVIDER_CREDENTIAL_SECRET`. It receives no JWT, email, billing,
or plaintext provider secret from Compose or a lease. It has no project write
credential: it can lease, heartbeat, and complete runs through the worker API
only.
`AGENT_WORKER_CONCURRENCY` bounds parallel provider
requests per process (two by default), while PostgreSQL row locking allows
multiple worker containers to lease different jobs safely.

Platform-funded provider configuration is administered in the platform console.
Organisation-funded connections are administered by organisation owners and
administrators when the platform BYOK gate permits them. All credentials are
write-only in the API, encrypted at rest, and resolved separately for every
lease. Organisation selections use opaque `org:<connection UUID>:<model UUID>`
identifiers; the worker verifies the project organisation, provider gate,
connection health, model capability probe, and project narrowing again before
decrypting a key. Models discovered
from provider APIs remain unavailable until an administrator approves them and
an exact active USD price exists. Reasoning effort choices are stored per model:
Anthropic capabilities come from model metadata, while OpenAI uses a versioned
capability registry because its model-list response does not expose equivalent
reasoning metadata.

The OpenAI adapter uses the Responses API in background mode; the Anthropic
adapter uses the Messages API. Both require strict JSON-schema output and bound
input context plus output tokens against the run credit budget before making a
provider request.
Organisation credentials reuse those adapters and additionally support Gemini
Generate Content, Azure OpenAI v1 Chat Completions with deployment IDs, and a
strict custom `/v1/chat/completions` contract. Configurable endpoints are
revalidated against the outbound URL policy at save, test, and request time;
redirects and environment proxies are disabled and response bodies are read
under a hard size cap. BYOK usage bypasses USD reservations and pricing lookup,
but retains the same run-limit envelope and token/request audit evidence.
The model receives the editor's instructions and bounded project context, and
can return a read-only answer/plan or one domain-bounded draft. A deterministic
router selects at most four specialists per turn, at most three run concurrently,
and a model-free composer builds the atomic change set. Each specialist receives
only its scoped snapshot and operation allow-list. It cannot call application
tools or mutate project data.
Costruct records the provider response ID and token usage, but never the API key.

Two fail-closed rollout switches are available to both API and worker Compose
services. `AI_SPECIALIST_ORCHESTRATION_ENABLED=false` blocks routed specialist
execution before provider resolution. `AI_CANONICAL_BPMN_ENABLED=false` blocks a
BPMN route without remapping it to generic canvas. Invalid flag values also
block execution; both flags default to `true` in the release configuration.

Legacy BPMN rollout is an explicit, idempotent administration step; it is not a
schema-migration side effect. A dry run reconstructs canonical definitions and
reports repair codes without changing canvas or committing rows:

```bash
cd backend
../.venv/bin/python scripts/backfill_bpmn_definitions.py
```

After reviewing the report, apply it with
`BPMN_BACKFILL_CONFIRM=scan-and-backfill-canonical-bpmn` and `--apply` (optionally
`--project-id UUID`). Valid legacy diagrams gain a canonical definition;
non-conforming diagrams receive an explicit repair marker. The one-release
`create_bpmn_process` adapter translates old payloads to a single inferred lane
without inventing role ownership or moving existing legacy canvases.

While an OpenAI response is pending, the worker renews its lease. If the run is
cancelled or the lease is lost, it asks the provider to cancel the background
response. After the API has durably recorded the result and usage ledger, the
worker makes a best-effort request to delete the stored provider response.
Provider failures are sanitised before entering run history or logs. After a
worker crash, the checkpointed response is retrieved and completed by the next
lease. Configure the OpenAI project retention policy appropriate to the project
data being sent; deletion and retention remain provider-side controls.

Each process reports a compact operational heartbeat containing worker ID,
capacity, active-job count, provider/model attribution, version, and a bounded
error category. It contains no prompts, project IDs, response text, or secrets.
The platform-admin health view treats heartbeats older than 90 seconds as stale.

## Adapter contract

- Lease: worker ID and a 30–600 second lease duration. The response includes the
  run credit budget, consumed credits, and remaining reservation.
- Heartbeat: lease token, progress below 100, resumable checkpoint, optional
  human-readable message, and provider/model attribution.
- Complete: lease token, result or error, zero or more provider usage reports,
  and optionally one ordered, typed change set with an idempotency key. Each
  usage report includes a provider request ID, ordinary input/output tokens,
  cache reads, and provider-exposed cache-creation durations so retries cannot
  double charge and cache writes are priced correctly.

The API provides the durable queue and governance boundary. Credit accounting
is specified in [architecture/ai-usage-metering.md](architecture/ai-usage-metering.md).
The provider contract follows the official
[OpenAI Responses API guidance](https://developers.openai.com/api/docs/guides/latest-model).

## Billable frontend release gate

Run every non-billable backend/frontend suite first. The guarded runner then
creates a fresh disposable database, API, Vite frontend, and real worker; it
imports one manually selected OpenAI credential into the encrypted control
plane without logging it. The disposable platform keeps its normal GPT-5.6
Terra/medium default; Playwright explicitly selects GPT-5.6 Luna with low Depth
through the visible controls and exercises Advisor, Plan→Implement, Agent, Goal,
and all six specialists. The API gate reserves no more than 12 billable provider
generation calls and separately caps the non-generative OpenAI input-token count
control calls at 12, with exactly one successful count per generation in the
passing journey. It also enforces six credits per ordinary run, ten cumulative
Goal credits, 50 total credits, and US$0.25 of recorded provider cost before
dispatch. Every admitted billable call must finish with a positive provider
request identity and directly recorded positive cost. The workflow retains only
sanitized evidence plus deliberate focused/full-canvas review screenshots, stops
all child services, and removes the disposable database.

```bash
RUN_REAL_AI_E2E=1 \
REAL_AI_E2E_CONFIRM=use-cheap-real-ai \
REAL_AI_OPENAI_ENV_FILE=/secure/path/to/provider.env \
npm --prefix frontend run test:e2e:real-ai
```

The selected environment file must expose `OPENAI_API_KEY`. The runner never
prints the value or sensitive headers. Use
`node frontend/scripts/run-real-ai-e2e.mjs --check` for the non-billable harness
and test-discovery check.
