# Observability and continuous quality gates

## Request diagnostics

Every HTTP response receives an `X-Request-ID`. A caller-provided ID is retained
only when it is 1–64 alphanumeric, hyphen, or underscore characters; otherwise
the API creates a random ID. The `costruct.request` logger emits one compact JSON
event containing only request ID, method, normalised route template, status, and
duration. It deliberately excludes query strings, request/response bodies,
cookies, bearer tokens, IP addresses, and user-agent fingerprints.

Unexpected exceptions use the same bounded fields at error level; application
logs intentionally omit stack exception text because provider/database errors
can contain values. Production log collection should parse the JSON message,
apply retention and access controls, and alert on error rate and latency without
expanding the event with project content or credentials.

## Component health

Liveness and database readiness remain unauthenticated for orchestrators.
`GET /api/v1/admin/operations/health` is platform-admin only and reports:

- database latency and Alembic revision;
- whether live agent workers and schedulers, realtime fan-out, email, and billing integrations are healthy or configured;
- bounded queue counts for agent work, failed billing reconciliation, and open
  support cases; and
- online/stale worker nodes, aggregate capacity, and active jobs, without
  prompts or project identifiers.

The admin console refreshes this compact view every 30 seconds. This is a
control-plane query and does not introduce a canvas ticker, workspace poll, or
project-model record.

## Metrics and alerts

`GET /metrics` exports bounded Prometheus counters, latency histograms, queue
depths, worker capacity, and realtime state behind an independent bearer secret.
Only fixed operational labels and normalised route templates are permitted;
project, user, request, URL, network, and free-text identity are excluded. The
example scrape configuration and actionable alert rules are documented in
[`metrics-and-alerts.md`](metrics-and-alerts.md).

## CI gates

`.github/workflows/ci.yml` runs independent jobs for:

- backend and frontend tests;
- isolated Chromium journeys for desktop, mobile, accessibility, collaboration,
  export, and canvas performance budgets;
- bounded authenticated read/write API concurrency against PostgreSQL;
- production build and enforced route-transfer budgets;
- SQLite migration upgrade, drift check, downgrade, and re-upgrade;
- the same migration rehearsal against PostgreSQL 17;
- Python and npm dependency vulnerability audits;
- a tracked-file credential-pattern check;
- production Compose validation; and
- Prometheus rule validation with `promtool`;
- clean API and web container builds; and
- packaged agent-worker and scheduler configuration checks.

The production Compose graph also contains separately scalable, least-privilege
agent-worker and scheduler services. Provider-adapter tests use a fully mocked
HTTP boundary; no CI job sends project data to an external model or billing
provider.

Browser-gate setup and the remaining manual accessibility/device evidence are
documented in [`browser-quality.md`](browser-quality.md).
API smoke budgets and the separate production capacity/soak obligation are
documented in [`api-load-smoke.md`](api-load-smoke.md).

The local secret-pattern script is a fast guard for common credential formats,
not a substitute for host-level secret scanning, protected branch rules, key
rotation, or incident response. Dependency audit findings must be triaged rather
than bypassed silently.
