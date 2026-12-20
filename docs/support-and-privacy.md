# Support and privacy surfaces

## Support lifecycle

Authenticated users can open a private support request from the project picker,
associate it with an organisation they belong to, read its status history, and
reply while it remains active. Platform administrators can filter the shared
queue, set priority and status, and assign a case to themselves.

`SupportTicket` and `SupportTicketEvent` are platform records, not canonical
project objects. They are excluded from project snapshots and canvas queries.
The separate records are justified because support has an independent requester,
administrator, privacy, retention, routing, and status lifecycle. Events are
append-only and list responses return at most the latest 50 events per ticket in
one windowed query, preventing long cases from creating unbounded admin payloads.

Administrator replies can optionally notify the requester by email through the
configured SMTP service; the administrator composer enables this by default and
allows an explicit per-reply opt-out. Delivery failures are logged after the
case update is committed, preserving the in-app history. Before public launch,
add service-level policies, retention/deletion operations, attachment controls,
and escalation routing. Do not expose support correspondence to organisation
peers merely because they share a project.

## Legal and consent routes

Terms, privacy, and cookies/storage pages are public, responsive, and lazy-loaded
outside the public-home and workspace startup graphs. Their copy accurately
describes the current architecture, including Stripe-hosted payments, bounded AI
context, and the provider-boundary usage ledger. The Terms and Privacy notices
retain the source product's full twelve-section coverage while replacing claims
that do not match the Costruct 2 implementation.

The consent surface is mounted across the public home, pricing, authentication,
invitation, and legal routes. It stores only `essential` or `analytics` in local
browser storage and the cookies/storage page provides a visible reset. When the
choice is absent or `essential`, the browser emits nothing. After explicit
analytics consent, it may emit only the fixed `page_view`, `register_cta`,
`sign_in_cta`, `pricing_cta`, and `analytics_enabled` catalogue with a fixed
public surface.

The event endpoint omits credentials and accepts no user, organisation,
session, device, IP, user-agent, referrer, URL, query string, free text, canvas,
or project field. The database stores only event name, surface, server time, and
a random row ID. The admin console exposes aggregate counts rather than raw
visitor histories. Aggregate admission limiting protects the endpoint without
deriving client identity, and the scheduler deletes events after 30 days by
default. The product question is deliberately narrow: which public surfaces and
entry actions are being used by visitors who opted in?

The current legal copy requires jurisdiction-specific legal review and an
approved retention schedule before a public launch.

## Data-rights operations

The authenticated personal-data export remains a separate privacy operation and
is not embedded in the support chat. Its JSON package includes account fields,
organisation/project memberships,
email-matched invitation metadata, the user's private support history,
data-rights requests, and actor-attributed platform audit entries. It excludes
password hashes, token hashes, refresh sessions, provider credentials, and
other users' project content. Explicit collection limits are reported in the
export.

Access, export, correction, restriction, and deletion requests use the separate
`DataRightsRequest` operational lifecycle. Duplicate open requests of the same
type are rejected. The platform queue shows the due date, supports assignment,
requires a resolution summary for fulfilment/rejection, and writes append-only
platform audit evidence. A deletion request does not automatically delete an
account or shared project: an administrator must verify identity, ownership,
legal holds, billing, and collaboration consequences before carrying out an
approved procedure. Terminal request metadata is deleted after 730 days by
default; legal review must approve or adjust that deployment setting.
