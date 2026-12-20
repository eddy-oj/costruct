# Self-hosted production licences

This describes what a self-hosted licence is, how it is delivered, what is
checked, and what happens on cancellation. It is operational documentation,
not the licence itself.

## How a licence is created

0. Organisations with up to three editors may run Costruct in production for
   free under the licence's Additional Use Grant. They need no licence file;
   the limit is set by the licence terms, and the app never blocks editors or
   contacts Costruct.
1. From four editors, a billing administrator buys a self-hosted Team licence
   on the pricing page: $5 per editor a month ($50 a year), covering every
   editor, with a minimum of four seats. Self-hosted checkout is only offered when
   `SELF_HOSTED_SALES_ENABLED=true` **and** a licence signing key is configured,
   so payment is never taken without a deliverable licence.
2. Costruct records the exact Stripe Price ID before sending the buyer to
   Stripe Checkout. Webhooks and scheduled reconciliation derive the plan and
   deployment from that immutable price, never from client-supplied metadata.
3. When the payment is confirmed, Costruct creates one `self_hosted_licences`
   row for the Stripe subscription. Webhook retries, duplicate deliveries, and
   the checkout return page all converge on that single row (unique per
   subscription, written under the organisation lock).
4. Platform administrators can also grant a manual licence (for example an
   Enterprise contract) with a self-hosted entitlement override.

## What the licence records

| Field | Meaning |
| --- | --- |
| `plan_key`, `editor_allowance` | Team: the editor seats paid for; Enterprise and manual Team grants: by agreement |
| `status` | `active` while paid; `lapsed` after the subscription ends |
| `updates_covered_until` | The version boundary (see below) |
| `last_covered_release` | The most recent Costruct release recorded while paid |
| `update_channel` | `stable` |

## Cancellation and the covered-version rule

- Coverage extends only when Stripe reports a **paid** period (`active`). A
  failed renewal (`past_due`) keeps the licence active but does not extend
  coverage into the unpaid period.
- Cancelling schedules the end of the subscription at the end of the paid
  period; the licence stays active until then.
- When the subscription ends the licence becomes `lapsed`. The licensee keeps
  the right to run, in production, any Costruct release first published on or
  before `updates_covered_until`. Later releases, updates, and paid support need
  an active licence again.
- The boundary is stored in the database and in every licence file, not only in
  interface text, and it is never shortened after it has been recorded.

## Licence delivery

A billing administrator downloads the licence from the billing dialog
(`GET /api/v1/organizations/{id}/billing/self-hosted-licence`). The file is a
JSON document signed with Costruct's Ed25519 key:

```json
{
  "licence": {
    "format": "costruct-self-hosted-licence-v1",
    "licence_id": "…",
    "licensee": {"organization_id": "…", "name": "…"},
    "plan_key": "team",
    "deployment_type": "self_hosted",
    "editor_allowance": 10,
    "viewers": "unlimited",
    "update_channel": "stable",
    "status": "active",
    "stripe_mode": "live",
    "updates_covered_until": "2027-01-04T00:00:00+00:00",
    "last_covered_release": "…",
    "issued_at": "…",
    "terms": "…"
  },
  "signature": {"algorithm": "Ed25519", "public_key": "…", "value": "…"}
}
```

It contains no user email addresses, payment details, usage counts, or
deployment telemetry.

## Verification (offline, no phone-home)

Self-hosted deployments are never required to contact Costruct, and the
application sends no usage reporting or telemetry. To check a licence file:

```bash
python -m app.self_hosted_licence verify licence.json --public-key <published key>
```

This checks only that the signature matches Costruct's published public key and
reports the licensee, plan, status, and coverage date. It makes no network
request.

## Operator setup

```bash
python -m app.self_hosted_licence generate-key
```

Store the private value as `SELF_HOSTED_LICENCE_SIGNING_KEY` in the production
secrets, publish the public key, and set `COSTRUCT_RELEASE` to the deployed
image tag so licences record the release they cover. Keep
`SELF_HOSTED_SALES_ENABLED=false` until the licence notice and the commercial
production agreement have been reviewed (see `LICENSING.md`).
