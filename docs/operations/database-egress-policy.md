# Live database egress policy

Costruct2 intentionally supports read-only inspection of live PostgreSQL,
MySQL, SQL Server, and SQLite instances. That makes the API a controlled
outbound database client, so production cannot use the development-only
`allow_all` policy.

## Production configuration

Prefer an explicit allowlist:

```dotenv
COSTRUCT_DATABASE_OUTBOUND_POLICY=allowlist
COSTRUCT_DATABASE_ALLOWED_HOSTS=readonly-db.internal,warehouse.example.com
COSTRUCT_DATABASE_ALLOWED_CIDRS=10.24.0.0/16
COSTRUCT_DATABASE_SQLITE_ALLOWED_ROOTS=/srv/costruct/import-databases
```

- `DATABASE_ALLOWED_HOSTS` matches normalized hostnames. Every DNS answer is
  inspected. A hostname entry may resolve to a private address, but it cannot
  enable loopback, link-local, multicast, or unspecified addresses; those need
  an explicit CIDR entry.
- `DATABASE_ALLOWED_CIDRS` permits a target only when **every** resolved address
  belongs to an allowed network. This prevents a mixed DNS answer from crossing
  the configured boundary.
- `DATABASE_SQLITE_ALLOWED_ROOTS` is a comma-separated list. A SQLite file must
  already exist, and its fully resolved path must be under one of these roots.
  Symlinks cannot escape a root. An empty production list disables SQLite.

`public_only` is available for deployments that deliberately permit arbitrary
public database targets. It rejects any hostname with a non-global DNS answer,
but it is broader than an allowlist and is not the recommended default.

## Defence in depth

Application validation happens before SQLAlchemy opens a connection and all
stored credentials remain encrypted. It does not replace infrastructure egress
control: DNS can change between validation and the database driver's own
resolution. Production networks must therefore restrict API-service egress to
the same approved destination networks and database ports. Connected database
accounts must be read-only and narrowly scoped; Costruct2 generates inspection
and `SELECT` queries but cannot override permissions granted by the database.

Changing an allowlist affects the next test, discovery, record query, or health
check. Existing encrypted configuration is not rewritten. Validate private DNS
resolution from the API container and record the matching firewall policy as
part of the launch review.
