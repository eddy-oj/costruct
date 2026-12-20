# Disposable real-AI release acceptance

This opt-in suite drives the actual Costruct frontend, API and governed worker against a real OpenAI request boundary. The runner creates a fresh marked SQLite database, migrates and seeds it, starts dedicated API/Vite/worker processes on unused ports, and removes the database and processes in `finally` handling.

The OpenAI key is read only by `backend/scripts/prepare_real_ai_e2e.py` from the manually selected `REAL_AI_OPENAI_ENV_FILE`. It is encrypted into the disposable database with a per-run random secret. The API, Vite, worker and Playwright processes do not receive the plaintext key or the source-file path. Child processes receive an explicit runtime-variable allowlist plus their narrowly scoped settings; logs are redacted and the disposable directory is deleted after every result.

## Non-billable validation

This compiles the Python bootstrap and asks Playwright to compile and list the suite. It starts no servers and makes no provider request:

```bash
npm run test:e2e:real-ai -- --check
```

## Explicit billable run

```bash
RUN_REAL_AI_E2E=1 \
REAL_AI_E2E_CONFIRM=use-cheap-real-ai \
REAL_AI_OPENAI_ENV_FILE=/absolute/path/to/manually-selected-openai.env \
npm run test:e2e:real-ai
```

The source file must contain an `OPENAI_API_KEY=...` entry. Do not pass the key itself as an environment variable or command-line argument.

## Guarded in-app Browser hold

For a physical acceptance pass in the Codex in-app Browser, add `--manual-browser` to the same confirmed command. The runner starts the fresh API, Vite and worker, then writes a mode-`0600` `manual-browser-connection.json` artifact containing only the disposable origin, project URL and disposable login. It waits for an explicit release sentinel before auditing the same model, Depth, provider-call, credit and actual-balance limits, plus an exact completed Goal with current final-version evidence and an approved lead review, then cleans every process/database.

The default hold is 900 seconds. `REAL_AI_MANUAL_HOLD_SECONDS` may set a bounded 30–1800 second window. When browser acceptance is finished, write exactly `release` to the sentinel path shown in the private connection manifest. A timeout, service exit, missing real-provider interaction or failed budget/provenance audit fails closed and still cleans up.

The disposable platform and provider defaults remain `openai:gpt-5.6-terra` at `medium` Depth. The project admits both Terra and Luna, and the visible browser journey must explicitly change its conversation to `openai:gpt-5.6-luna` at `low` Depth before any provider request. The release-only orchestration overrides then keep every called specialist inside that cheaper boundary. The suite rejects limits above:

- 12 admitted billable/generative provider calls
- 12 non-generative provider input-token count control calls (one per generation in a passing suite)
- 6 credits for any ordinary run
- exactly 10 credits for the whole disposable Goal
- 50 credits across the suite
- US$0.25 of recorded provider cost

The disposable administrative ceiling is 10 so the visible Goal control can request an exact ten-credit cumulative cap. A separate release-only API admission boundary limits every non-Goal run to six admitted credits. Resolution returns a one-use preparation token bound to the active lease, run attempt, role, step, provider and model. The worker builds the exact OpenAI request, calls the non-generative `/responses/input_tokens` control endpoint, and finalizes admission before `/responses` can be created. The server reserves credits from `counted input + max_output_tokens` and worst-case cost from a pinned component-rate snapshot; a request that would exceed any cap is rejected before generation. Terminal runs require one positive request identity and directly recorded positive cost within each persisted admission envelope. Actual usage, both provider-call classes, identities, costs and balance movement are asserted from the authenticated API after the browser journey.

The runner explicitly enables the specialist-orchestration and canonical-BPMN release flags in both API and worker processes; the manifest records the flag state and the final evidence proves those paths from persisted specialist steps and canonical definitions.

The browser journey covers Advisor, structured Plan followed by **Implement plan**, automatic Agent application and undo, and a bounded Goal. Natural prompts and persisted evidence are checked for all six specialist domains: BPMN, organisation chart, DBML, timeline, documentation and generic canvas. Goal acceptance waits for the exact API `awaiting_review` state, validates non-empty current-state evidence and the immutable final version, assigns and approves its lead review, and only then requires exact `completed` status. The pizza-refund BPMN prompt is kept verbatim as a release regression. Acceptance audits the Pizza Shop/Customer participant hierarchy, Customer Service and Finance lane ownership, start/end/gateway semantics, participant-safe sequence/message flows, containment, non-overlap, elbow routing, the current project-version link, pinned OMG XSD validation, BPMN DI validation and a hash-equal semantic XML round trip.

The organisation-chart audit rejects self-links, cycles, dangling or cross-chart reporting, multiple managers, clipped/overlapping roles and non-elbow routes. The DBML audit rejects duplicate qualified names, empty or keyless tables, dangling/type-incompatible foreign keys, clipped/overlapping managed nodes, divergent canonical/applied DBML, and a canonical version that does not match the version API.

Each run preserves a private artifact directory under `artifacts/real-ai/<run-id>/`. Raw logs, reports and deliberate review screenshots remain git-ignored; Playwright trace and video capture are disabled. `acceptance-evidence.json`, `manual-acceptance-evidence.json` and `manifest.json` are allowlisted summaries that include the source commit, dirty-worktree boolean/count, bounded provenance and validation facts without prompts, response bodies or credentials. Override the parent directory with `REAL_AI_ARTIFACT_ROOT`; the runner always creates a new run-ID child.

Optional local port overrides `REAL_AI_API_PORT` and `REAL_AI_FRONTEND_PORT` are accepted only when the ports are free. Existing servers are never reused.

This live-provider acceptance remains an explicit operator-run check. Provider
credentials stay in a manually selected local secret file and are not copied to
GitHub Actions. Deliberate evidence may be retained only after reviewing the
allowlisted JSON summaries and `*-focused.png`/`*-full.png` screenshots; raw
logs, reports, traces and videos remain private and git-ignored.
