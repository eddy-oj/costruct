# Private deployment and recovery

Costruct2 is not public-launch ready merely because the containers start. This
runbook provides the reproducible private environment used to complete the
remaining security, load, backup, and recovery gates.

## Configure and start

1. Copy `.env.production.example` to `.env.production` without committing it.
2. Generate six independent random secrets, including a dedicated
   `COSTRUCT_MFA_CREDENTIAL_SECRET` used only to encrypt administrator TOTP
   seeds. URL-encode the database password
   inside `COSTRUCT_DATABASE_URL`; keep its raw value in
   `COSTRUCT_POSTGRES_PASSWORD`. Keep the worker secret only in the API and
   worker runtimes. Give the metrics bearer token only to the API and the
   private metrics collector.
   Create the dedicated `costruct2_ai_worker` database role and URL. The guarded
   runtime-grant operation limits it to `SELECT` on provider configuration,
   model catalogue, and exact model pricing; all operational writes remain behind the
   worker API. Upload restricted OpenAI and/or Anthropic keys through the
   platform AI console, refresh their model catalogues, verify exact pricing,
   then approve and select defaults. Confirm each provider's retention policy is
   appropriate for project context users may submit.
3. Set the exact HTTPS public origin and host allow-list. Configure the SMTP
   host, sender, and credentials used for verification and password reset.
   Create the recurring Professional price in Stripe, enable the Stripe-hosted
   customer portal with subscription cancellation set to **at the end of the
   billing period**, and configure a webhook endpoint at
   `https://costruct.example.com/api/v1/billing/webhooks/stripe`. Subscribe it
   to Checkout Session completion, asynchronous payment success, and customer
   subscription create, update, and delete events. Put the live secret key,
   endpoint signing secret, price ID, and optional portal configuration ID in the corresponding
   `COSTRUCT_STRIPE_*` variables.
   Configure the live-database destination allowlist and matching firewall
   rules described in [`database-egress-policy.md`](database-egress-policy.md).
   Terminate TLS in the hosting platform or a managed edge in front of port
   8080.
4. Validate and start the stack:

   ```bash
   docker compose --env-file .env.production config --quiet
   docker compose --env-file .env.production up --build -d
   curl --fail https://costruct.example.com/api/v1/health/ready
   docker compose --env-file .env.production logs --tail=50 agent-worker
   docker compose --env-file .env.production logs --tail=50 scheduler
   ```

The API refuses to boot in production with development or shared secrets,
SQLite, the local-only MCP limiter, insecure cookies, disabled email
verification, missing SMTP delivery, missing or test-mode Stripe configuration,
an HTTP frontend origin, a wildcard host, unrestricted database egress, or
local-only realtime fan-out.
Compose selects the PostgreSQL MCP limiter and realtime adapter automatically.
Verify a test subscription and cancellation in Stripe
test mode before replacing all three Stripe identifiers with live-mode values.

The platform-admin console exposes component configuration, database latency and
schema revision, bounded queue counts, active MCP request leases, online or
stale worker capacity, and realtime adapter status. Verify healthy agent and scheduler heartbeats before
enabling AI workflows or relying on scheduled billing convergence. Route JSON logs contain request IDs,
normalised paths, status, and duration without bodies or identity fingerprints.
Deploy the private Prometheus scrape and alert rules from
[`metrics-and-alerts.md`](metrics-and-alerts.md), replace the placeholder
runbooks, connect an owned alert receiver, and rehearse failures before launch.

## Back up

Run from the repository root:

```bash
./scripts/backup-postgres.sh
```

The script writes a timestamped PostgreSQL custom-format dump to `./backups`.
Set `COSTRUCT_BACKUP_DIR` to an encrypted mounted backup destination. Copy each
completed dump to separately controlled object storage with retention and
access logging; the local file alone is not a disaster-recovery backup.

## Restore

Restoring is destructive to the current Costruct database. Resolve the exact
backup file, announce the maintenance window, and run:

```bash
COSTRUCT_RESTORE_CONFIRM=restore-costruct \
  ./scripts/restore-postgres.sh /absolute/path/to/costruct-YYYYMMDDTHHMMSSZ.dump
```

The script stops API and web traffic, restores with `--clean`, restarts the
application, and refuses to run without the explicit confirmation value.
Afterwards, verify readiness, sign-in, project loading, version history, and a
read-only MCP request.

## Recovery drill gate

Before launch, restore the latest production-shaped backup into an isolated
Compose project and record: dump checksum, start/end time, row counts, migration
revision, smoke-test result, recovery-time objective, and reviewer. Backups stay
**partial** in the parity matrix until that evidence exists.
