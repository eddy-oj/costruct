# DigitalOcean production deployment

This runbook deploys Costruct2 beside the existing Django containers, against
new logical databases on the existing DigitalOcean PostgreSQL cluster. It does
not mutate Django's `defaultdb`, switch public nginx, or enable the new Stripe
webhook automatically. Those remain explicit maintenance-window actions.

## 1. Inventory and protect the existing service

Before changing the Droplet, unlock the SSH key, record the current Compose and
nginx paths, and confirm the old nginx upstream and container start commands.
Take a custom-format `pg_dump` of `defaultdb` and copy its SHA-256 sidecar to
separately controlled storage. Do not proceed without a tested way to restore
the old upstream and containers.

The known DigitalOcean resources are:

- Droplet `476168540` in `lon1`.
- PostgreSQL cluster `9e93fbd0-8024-454e-aa1c-f42d7adf9100`, PostgreSQL 18.
- Registry `registry.digitalocean.com/costruct`.

Restrict the database firewall to the Droplet before launch. An operator IP may
be added temporarily for provisioning and removed after cutover:

```bash
COSTRUCT_DO_CLUSTER_ID=9e93fbd0-8024-454e-aa1c-f42d7adf9100
COSTRUCT_DO_DROPLET_ID=476168540
doctl databases firewalls append "$COSTRUCT_DO_CLUSTER_ID" \
  --rule "droplet:$COSTRUCT_DO_DROPLET_ID"
```

First confirm that doing so will not disconnect the old Django service. Both
the Droplet and database already share the `default-lon1` VPC.

## 2. Provision isolated PostgreSQL identities

Create `costruct2_preflight` and `costruct2` with `doctl databases db create`.
Create `costruct2_owner`, `costruct2_app`, `costruct2_ai_worker`, and, only if a legacy import is to be
re-attempted, a temporary `costruct1_reader` with `doctl databases user create`; record the
generated passwords in the deployment secret store, never in the repository.

Connected as `doadmin`, make `costruct2_owner` the owner of each new database.
The deployment's guarded `grant-runtime` job then verifies that it is connected
as that exact owner to the exact expected database and applies these grants:

```sql
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CONNECT ON DATABASE costruct2 FROM PUBLIC;
GRANT CONNECT ON DATABASE costruct2 TO costruct2_app;
GRANT USAGE ON SCHEMA public TO costruct2_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO costruct2_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO costruct2_app;
ALTER DEFAULT PRIVILEGES FOR ROLE costruct2_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO costruct2_app;
ALTER DEFAULT PRIVILEGES FOR ROLE costruct2_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO costruct2_app;
GRANT CONNECT ON DATABASE costruct2 TO costruct2_ai_worker;
GRANT USAGE ON SCHEMA public TO costruct2_ai_worker;
GRANT SELECT ON TABLE
  public.ai_provider_configurations,
  public.ai_model_catalog_entries,
  public.ai_model_pricing
TO costruct2_ai_worker;
```

Use the corresponding database name during the preflight rehearsal. The job is
idempotent, runs after migration/bootstrap and before readiness, and refuses an
unexpected database or owner rather than granting against the wrong target.

The normal launch is fresh and needs no source reader. If the separate legacy
billing import is ever re-attempted, grant its temporary reader only `CONNECT`,
schema `USAGE`, and `SELECT` on the exact tables used by the importer:

```sql
GRANT CONNECT ON DATABASE defaultdb TO costruct1_reader;
GRANT USAGE ON SCHEMA public TO costruct1_reader;
GRANT SELECT ON TABLE
  auth_user,
  account_emailaddress,
  socialaccount_socialaccount,
  costruct_party,
  costruct_partyindividual,
  costruct_partyorganisation,
  costruct_partyorganisationmember,
  costruct_partyorganisationmember_org_roles,
  costruct_organisationrole,
  costruct_subscriptiontier,
  costruct_subscription,
  costruct_creditbalance,
  costruct_credittransaction,
  costruct_creditreservation
TO costruct1_reader;
```

Revoke that user and remove its URL from the environment after the final
successful import.
The API, scheduler, and readiness gate always use `costruct2_app`; the agent
worker uses `costruct2_ai_worker`, which can read only encrypted AI-provider
configuration plus the governed model catalogue and pricing needed to resolve
an approved run. Only
migration, bootstrap, grant, backup, and restore jobs use `costruct2_owner`.

Every URL must use the cluster's private hostname and `sslmode=require`.

## 3. Prepare configuration and release images

Copy `.env.production.example` to `.env.production`, fill it without printing
secrets, and set mode `0600`. The production environment importer can safely
port compatible service credentials and generate six independent Costruct2
secrets:

```bash
/path/to/costruct/.venv/bin/python scripts/import_costruct_environment.py \
  --profile production \
  --public-origin https://co-struct.ai \
  --source-env /protected/path/costruct-production.env \
  --legacy-project /path/to/costruct/archi_collab_proj \
  --site-id 1 \
  --target .env.production
```

The importer never copies the Django signing secret or database URL and never
enables the development OAuth bridge. It generates a dedicated MFA credential
encryption key alongside the other service secrets. Add the two new
managed-database URLs and the immutable release tag after it finishes.

Treat rendered Compose output as secret material: `docker compose config`
expands environment values. Against a production environment file, use only
`docker compose ... config --quiet` for validation and `config --images` when
the pinned image references are required. Never paste or retain the full
rendered model in terminal logs, CI artifacts, or review output. If that occurs,
rotate every expanded credential before deployment.

If production environment values are exposed, stop the release. Rotate the
four Costruct2-owned secrets atomically without echoing their replacements:

```bash
./scripts/rotate-production-app-secrets.py \
  --env /protected/path/.env.production \
  --confirm rotate-exposed-production-app-secrets
```

Then separately rotate the managed-database role password and both database
URLs, Google and GitHub client secrets, OpenAI API key, SMTP credential, Stripe
API key, and Stripe webhook endpoint/secret in their owning services. Re-run
readiness and a restore rehearsal with the replacements. Do not deploy using
any value that appeared in logs or review output.

Place the reviewed billing catalog at the configured
`COSTRUCT_BILLING_CATALOG_FILE` and set its SHA-256 in
`COSTRUCT_BILLING_CATALOG_SHA256`. The reviewed, non-secret catalog and its
checksum under `deployment/bootstrap` are committed with the release.

Commit and test the release, then publish its backend and frontend images:

```bash
COSTRUCT_IMAGE_TAG="$(git rev-parse HEAD)" \
COSTRUCT_PAINT_SNAPSHOT_ENABLED=true \
COSTRUCT_PAINT_SNAPSHOT_PROJECT_IDS=942e27ea-d525-4f7e-91a6-e7b9b7f4f3e1 \
  ./scripts/publish-digitalocean-images.sh
```

The paint-snapshot path is disabled in production images unless it is enabled
explicitly at build time.  During the loading-performance canary, keep the
project allowlist set to the reference project above.  An empty allowlist
enables the path for every project, so do not remove it until production p95
has remained below the release target for seven days.  Rebuild with
`COSTRUCT_PAINT_SNAPSHOT_ENABLED=false` to restore the complete-snapshot path.

The publisher rejects a dirty worktree, any tag that is not the exact release
Git SHA, and any release tag that already exists. Record the two
`COSTRUCT_*_IMAGE_DIGEST` values it prints in `.env.production`; Compose uses
`tag@sha256:digest` references, so an overwritten or moved registry tag cannot
change the deployed image.

## 4. Rehearse, stage, and cut over

Point the two target database URLs at `costruct2_preflight`, run the deployment,
then run it a second time to prove the migration and bootstrap are idempotent:

```bash
chmod 600 .env.production
COSTRUCT_DEPLOY_CONFIRM="deploy-costruct2:$(git rev-parse HEAD)" \
  ./scripts/deploy-digitalocean.sh
```

The deployment pulls immutable images, verifies the exact database name,
owner role, and TLS connection before any schema write, runs Alembic once, applies the guarded
fresh-launch catalog and AI-policy bootstrap, performs read-only production readiness including
Stripe validation, and proves that the runtime database session is the restricted
app role over TLS, has application DML access, and cannot create database or
schema objects. It then starts the app on loopback port 8081. It deliberately
does not change public nginx. Later releases may use `--skip-bootstrap` after
the initial seed; the readiness gate still runs.

The original database contains two records labelled as live subscriptions, but
neither subscription exists under the deployed live Stripe account (and they
also do not exist under the only retained test key). They are therefore not
silently imported or recreated. The separate `billing-import` Compose profile
remains fail-closed in case the matching historical live Stripe key is later
recovered; it is never invoked by the ordinary deploy script.

The Team catalogue also preserves the original historical `$8` monthly
extra-editor amount, but the exported catalogue has no matching Stripe price
and Costruct2 has no complete seat-quantity checkout/reconciliation workflow.
Production therefore sells only the five included Team editor seats and does
not render the `$8` amount in customer-facing pricing or claim that additional
seats can be purchased.
The included-seat policy counts unique non-owner editors and administrators
across an organisation; Free and Pro have no non-owner editor seats, Team has
five, and Enterprise remains a custom entitlement. Readiness must confirm that
policy marker and that public extra-seat copy agrees with checkout availability.

After the rehearsal passes, drop only `costruct2_preflight`, point the URLs at
`costruct2`, and repeat. Verify the app through a local tunnel or Host-header
probe. During the maintenance window, in this order:

1. Save the native callback URL for every enabled provider. For this launch,
   register all three callbacks as web redirect URIs with their respective
   provider applications:
   - Google: `https://co-struct.ai/api/v1/auth/social/google/callback`
   - Microsoft: `https://co-struct.ai/api/v1/auth/social/microsoft/callback`
   - GitHub: `https://co-struct.ai/api/v1/auth/social/github/callback`

   Use separate GitHub OAuth Apps for development and production. A GitHub
   OAuth App has a single callback origin, so reusing the localhost client ID
   in production makes GitHub reject the production `redirect_uri` before
   Costruct can look up or create the user.

   Microsoft production readiness also requires both
   `COSTRUCT_MICROSOFT_OAUTH_CLIENT_ID` and
   `COSTRUCT_MICROSOFT_OAUTH_CLIENT_SECRET`. The Microsoft redirect must use
   the **Web** platform and match the URI exactly, including scheme, host, and
   path.
2. Put Django in maintenance mode and disable its Stripe webhook.
3. Join the existing containerised TLS nginx to the private `costruct2-edge`
   Docker network and atomically switch its two Costruct proxy targets to
   `costruct2-web:8080`. A container must not use `127.0.0.1:8081` for this:
   that address would refer to nginx itself, not the Droplet host. Run the
   guarded cutover, which records the exact rollback file, validates nginx,
   reloads it, requires the public readiness endpoint to return 200, and
   automatically restores the old config if either public probe fails:

   ```bash
   COSTRUCT_RELEASE_SHA="$(git rev-parse HEAD)" \
   COSTRUCT_CUTOVER_CONFIRM="cutover-co-struct.ai:$(git rev-parse HEAD)" \
     ./scripts/cutover-digitalocean-nginx.sh cutover
   ```

   The outer TLS proxy must overwrite
   `X-Forwarded-Proto` with `$scheme` and append the client address with
   `$proxy_add_x_forwarded_for`; the application trusts only the internal
   Docker proxy network, never arbitrary direct forwarded headers.
4. Enable the Costruct2 Stripe webhook and send a signed supported test event.

After the public route is live, register the intended platform owner, complete
email verification, and grant platform-admin access explicitly. Grant a second
trusted account for administrative continuity; the command does not demote
existing administrators:

```bash
COSTRUCT_SUPERADMIN_EMAIL=owner@example.com \
  docker compose --file compose.digitalocean.yaml --env-file .env.production \
  --profile operations run --rm --no-deps -T superadmin
```

Then complete the public acceptance journeys: Google and GitHub sign-in;
register → verify → sign-in; forgot password → reset; rejection of the old
password; and acceptance of the new password. No default administrator or
known production password is seeded.

Never leave both applications processing Stripe events. Rollback reverses that
order: disable/repoint Stripe, restore the old nginx upstream, then restart the
Django containers. The old database remains unchanged. Restore the nginx
backup printed by the cutover command with:

```bash
COSTRUCT_ROLLBACK_FILE=/home/costruct2/rollback/RELEASE-TIMESTAMP/nginx.conf \
COSTRUCT_CUTOVER_CONFIRM=rollback-co-struct.ai \
  ./scripts/cutover-digitalocean-nginx.sh rollback
```

## 5. Managed PostgreSQL backup and restore

`backup-postgres.sh` and `restore-postgres.sh` use a short-lived PostgreSQL 18
client container, the owner URL, TLS parameters in that URL, and an exact
logical-database guard. Backups include a SHA-256 sidecar:

```bash
./scripts/backup-postgres.sh
```

Restore is destructive. It verifies the dump and checksum before stopping the
app, uses a single transaction, reapplies newer Alembic revisions, runs the
production readiness gate, and restarts only after success:

```bash
COSTRUCT_RESTORE_CONFIRM=restore:costruct2 \
  ./scripts/restore-postgres.sh /absolute/path/to/costruct2-TIMESTAMP.dump
```

On any restore failure, services remain stopped for investigation. Exercise a
restore into a disposable logical database before launch and record its dump
checksum, schema revision, row-count reconciliation, recovery time, and smoke
test result.
