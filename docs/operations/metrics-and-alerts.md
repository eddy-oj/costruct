# Metrics and alerting

Costruct2 exposes a Prometheus text endpoint at `GET /metrics`. It is separate
from user authentication and requires the dedicated `METRICS_BEARER_TOKEN` in
an `Authorization: Bearer ...` header. The route is hidden with a 404 when no
token is configured. Production startup refuses a missing, short, or reused
metrics secret.

The exporter deliberately uses a small, fixed label vocabulary:

- HTTP method, normalised FastAPI route template, and status class;
- fixed authentication operation and scope classes for rate-limit rejections;
- fixed queue names for agent, MCP, billing, support, and privacy work;
- worker kind and liveness state; and
- realtime adapter state; and
- fixed MCP tool name and bounded outcome values for tool latency, payload size,
  request totals, and semantic conflicts.

It never labels a metric with user, organisation, project, board, node,
request, URL/query, network, provider-response, or free-text identity. Shared
queue and worker gauges are calculated from existing operational tables at
scrape time; the exporter adds no canonical or time-series database model.

Roadmap MCP performance is observable through:

- `costruct_mcp_tool_requests_total{tool,outcome}`;
- `costruct_mcp_tool_duration_seconds{tool}`;
- `costruct_mcp_tool_request_bytes{tool}`;
- `costruct_mcp_tool_response_bytes{tool}`; and
- `costruct_mcp_tool_conflicts_total{tool}`.

The tool label is restricted to the discovered fixed tool catalogue (or
`unknown_tool`), and outcomes are bounded protocol/status classes. Payload
content, roadmap keys, and tenant identifiers are never labels.

## Prometheus setup

`ops/prometheus/prometheus.example.yml` shows a 15-second scrape and rule
evaluation configuration. Supply the bearer token as the mode-0400 file
`/run/secrets/costruct_metrics_token`; do not put the token in the Prometheus
configuration or a scrape URL. Adapt service discovery and the example
runbook URLs to the deployment platform.

`ops/prometheus/costruct.rules.yml` covers API availability, sustained 5xx
rate, p95 latency, queued agent work without capacity, unresolved Stripe
billing failures, AI provider calls awaiting usage/billing reconciliation,
stale AI provider cost imports, provider-to-ledger cost drift, advisory AI
budget pressure, degraded realtime fan-out, and sustained authentication
rate-limit rejections.
The AI reconciliation alert is critical because the associated customer hold
remains quarantined until an administrator records the provider usage export or
confirms that no provider charge occurred. Diagnostics and the resolution API
are exposed by `/api/v1/admin/ai/configuration` and
`POST /api/v1/admin/ai/billing-reconciliation/{run_id}`.

Cost monitoring exports three fixed-label gauges:

- `costruct_ai_cost_sync_age_seconds{provider}` is the age of the last
  successful report import, positive infinity when a configured provider has
  never synchronized successfully, or zero while it is not configured;
- `costruct_ai_cost_reconciliation_drift{provider}` is one when completed-day
  reported cost exceeds the configured variance tolerance; and
- `costruct_ai_monthly_budget_ratio` is month-to-date platform spend divided by
  the advisory monthly budget, or zero when no budget is configured.

Investigate alerts in Platform Admin → AI control plane → **Usage & costs**.
Check scope first: an empty OpenAI project or Anthropic workspace includes the
whole provider organisation and can legitimately contain unrelated spend.
Rotate or remove a provider admin key from Monitoring settings; keys are never
returned by the API. Cost sync requires the same provider-credential encryption
secret as the API process and egress to the provider's official cost endpoint.

Route every alert to an owned receiver,
replace each placeholder runbook URL, and rehearse the receiver before launch.

For multiple API replicas, scrape every replica directly through service
discovery. Do not scrape a load-balanced public URL: counters and latency
histograms are process-local, while queue/worker gauges intentionally describe
the shared database-backed control plane.

## Verification

From a host allowed to reach the private API network:

```bash
curl --fail --show-error \
  --header "Authorization: Bearer $COSTRUCT_METRICS_BEARER_TOKEN" \
  http://api:8010/metrics
promtool check rules ops/prometheus/costruct.rules.yml
promtool check config ops/prometheus/prometheus.example.yml
```

Keep the token out of shell history in real environments by reading it from the
deployment secret store. Confirm each alert with a controlled private-environment
failure and record receiver, acknowledgement time, runbook result, and recovery.
