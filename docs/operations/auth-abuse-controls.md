# Authentication abuse controls

Costruct2 applies fixed-window admission before expensive or sensitive public
account operations. Login, registration, verification/reset requests,
single-use token confirmation, and refresh each have bounded client rules;
account- or token-specific rules are added where an identifier exists. Rejected
requests return HTTP 429 with a generic body and `Retry-After` header.

Admission state is stored in `auth_rate_limit_buckets`, an operational table
outside projects, boards, model objects, versions, and audit history. It keeps
only:

- an HMAC-SHA256 client or account fingerprint keyed by `JWT_SECRET`;
- a fixed operation/scope class;
- the window start and count; and
- normal operational timestamps.

Raw email addresses, reset/verification tokens, IP addresses, user IDs, request
bodies, and user agents are never stored in this table or used as metric labels.
PostgreSQL and SQLite use a conditional atomic upsert, so concurrent replicas
cannot admit more than the configured bucket limit. The scheduler removes old
windows after one day. Rotating `JWT_SECRET` intentionally starts new keyed
fingerprints; stale rows then age out normally.

## Proxy trust

The API never trusts `X-Forwarded-For` from an untrusted direct peer. Set
`TRUSTED_PROXY_CIDRS` only to networks containing the reverse proxies that can
connect directly to the API. When the direct peer is trusted, Costruct walks the
forwarding chain from the nearest hop outward and uses the first untrusted
address. The bundled private Compose topology defaults this to
`172.16.0.0/12`; adapt it to the actual container or load-balancer network.
Do not expose the API directly from a network included in this setting.

## Current policy

| Operation | Window | Client | Account/token |
| --- | ---: | ---: | ---: |
| Login | 5 minutes | 60 | 10 |
| Registration | 1 hour | 20 | 5 |
| Verification/reset request | 1 hour | 30 | 5 |
| Verification/reset confirmation | 1 hour | 30 | 5 |
| Refresh | 5 minutes | 120 | n/a |

A valid login clears that account's login bucket after password verification,
so the ten-attempt account rule measures failed attempts rather than locking a
user out after ordinary successful sessions. Successful logins still consume
the client bucket, which retains a bounded automated-login ceiling.

These are initial defensive defaults, not permanent product assumptions.
Review rejection metrics and support evidence before changing them. Alerting
must use the bounded operation/scope labels, and must never expose a fingerprint.
Edge/CDN denial-of-service controls and volumetric protection remain required;
database-backed application admission is not a substitute for them.
