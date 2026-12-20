# Billing scheduler and operational retention

The scheduler is an operational process, not a project-domain service. It uses
the existing `OrganizationSubscription`, `PlatformAuditEvent`, and
`OperationalWorker` records and does not add a project, concept, view, or
versioning model.

## Billing convergence

Every configured interval, one replica acquires a PostgreSQL advisory lock and
selects a bounded batch of subscriptions whose provider state has not been
checked recently. It retrieves current Stripe subscription state and applies
the same reconciliation function used by signed webhooks and manual admin
reconciliation. Manual plan overrides remain authoritative. A platform audit
event is written only when effective plan, plan source, or subscription status
changes.

Provider errors are isolated to the affected organisation and recorded in the
scheduler heartbeat only as an error type and aggregate count. No Stripe
response body, payment details, or secret is written to logs or worker health.
The scheduler receives the database URL, Stripe retrieval key, and price ID; it
does not receive JWT, database-encryption, webhook-signing, email, or OpenAI
secrets.

## Cleanup boundary

Each acquired cycle also deletes expired, high-churn operational records:

- MCP concurrency leases and old rate windows;
- expired authentication abuse-rate windows;
- expired idempotency records;
- authentication action tokens and refresh sessions after the configured grace period;
- completed, revoked, or long-expired invitations after the grace period;
- succeeded, ignored, or rejected webhook digests after the configured retention window;
- consented identity-free product analytics after the configured retention window;
- terminal data-rights request metadata after the configured legal-evidence retention; and
- stale worker-heartbeat rows.

Failed and processing webhook records are retained for diagnosis. AI usage,
platform/project audit, agent-run, support, project-version, and all project
content records are outside cleanup scope. Defaults and bounds are exposed as
`COSTRUCT_SCHEDULER_*` variables in `.env.production.example`.
