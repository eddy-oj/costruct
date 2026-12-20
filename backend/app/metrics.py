from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter(
    "costruct_http_requests_total",
    "HTTP requests handled by the API.",
    ("method", "route", "status_class"),
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "costruct_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ("method", "route"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
QUEUE_DEPTH = Gauge(
    "costruct_queue_depth",
    "Current bounded operational queue depth.",
    ("queue",),
    registry=REGISTRY,
)
WORKERS = Gauge(
    "costruct_workers",
    "Operational worker count by kind and liveness.",
    ("kind", "state"),
    registry=REGISTRY,
)
WORKER_CAPACITY = Gauge(
    "costruct_worker_capacity",
    "Online worker capacity by kind.",
    ("kind",),
    registry=REGISTRY,
)
WORKER_ACTIVE_JOBS = Gauge(
    "costruct_worker_active_jobs",
    "Active worker jobs by kind.",
    ("kind",),
    registry=REGISTRY,
)
REALTIME_STATE = Gauge(
    "costruct_realtime_state",
    "Realtime adapter state; exactly one state is 1 per API process.",
    ("state",),
    registry=REGISTRY,
)
AI_COST_SYNC_AGE_SECONDS = Gauge(
    "costruct_ai_cost_sync_age_seconds",
    "Age of the latest successful provider cost-report sync.",
    ("provider",),
    registry=REGISTRY,
)
AI_COST_RECONCILIATION_DRIFT = Gauge(
    "costruct_ai_cost_reconciliation_drift",
    "Whether provider-reported AI cost exceeds the configured drift tolerance.",
    ("provider",),
    registry=REGISTRY,
)
AI_MONTHLY_BUDGET_RATIO = Gauge(
    "costruct_ai_monthly_budget_ratio",
    "Month-to-date platform AI spend divided by the configured monthly budget.",
    registry=REGISTRY,
)
AUTH_RATE_LIMIT_REJECTIONS = Counter(
    "costruct_auth_rate_limit_rejections_total",
    "Authentication requests rejected by the bounded shared abuse policy.",
    ("operation", "scope"),
    registry=REGISTRY,
)
MCP_TOOL_REQUESTS = Counter(
    "costruct_mcp_tool_requests_total",
    "MCP tool and protocol requests handled by outcome.",
    ("tool", "outcome"),
    registry=REGISTRY,
)
MCP_TOOL_DURATION = Histogram(
    "costruct_mcp_tool_duration_seconds",
    "End-to-end MCP request duration in seconds.",
    ("tool",),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    registry=REGISTRY,
)
MCP_TOOL_REQUEST_BYTES = Histogram(
    "costruct_mcp_tool_request_bytes",
    "Serialized MCP request body size.",
    ("tool",),
    buckets=(1_024, 4_096, 16_384, 50_000, 100_000, 256_000, 512_000, 1_048_576),
    registry=REGISTRY,
)
MCP_TOOL_RESPONSE_BYTES = Histogram(
    "costruct_mcp_tool_response_bytes",
    "Serialized MCP response body size.",
    ("tool",),
    buckets=(1_024, 4_096, 16_384, 50_000, 100_000, 256_000, 512_000, 1_048_576),
    registry=REGISTRY,
)
MCP_TOOL_CONFLICTS = Counter(
    "costruct_mcp_tool_conflicts_total",
    "Semantic MCP conflicts returned by tool.",
    ("tool",),
    registry=REGISTRY,
)


def observe_http(method: str, route: str, status_code: int, duration_seconds: float) -> None:
    safe_route = route if route.startswith("/") and "?" not in route else "/unmatched"
    HTTP_REQUESTS.labels(method=method, route=safe_route, status_class=f"{status_code // 100}xx").inc()
    HTTP_DURATION.labels(method=method, route=safe_route).observe(max(0.0, duration_seconds))


def observe_mcp(
    tool: str,
    outcome: str,
    duration_seconds: float,
    request_bytes: int,
    response_bytes: int,
) -> None:
    MCP_TOOL_REQUESTS.labels(tool=tool, outcome=outcome).inc()
    MCP_TOOL_DURATION.labels(tool=tool).observe(max(0.0, duration_seconds))
    MCP_TOOL_REQUEST_BYTES.labels(tool=tool).observe(max(0, request_bytes))
    MCP_TOOL_RESPONSE_BYTES.labels(tool=tool).observe(max(0, response_bytes))


def record_mcp_conflict(tool: str) -> None:
    MCP_TOOL_CONFLICTS.labels(tool=tool).inc()


def render_metrics() -> bytes:
    return generate_latest(REGISTRY)
