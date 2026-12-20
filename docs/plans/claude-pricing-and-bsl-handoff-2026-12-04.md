# Claude handoff: fair production pricing, self-hosting, and Stripe

Date: 4 December 2026

## Outcome

Implement Costruct's new commercial position end to end:

- The source will be visible under Business Source License 1.1.
- Local development, testing, security review, and evaluation are free.
- Every production deployment requires a modest paid licence.
- Each release changes automatically to AGPL-3.0-or-later four years after its
  first public distribution. BSL 1.1 has a four-year maximum; do not describe
  this as five years.
- Official Costruct hosting is a subscription for customers who do not want to
  operate the service themselves.
- Pricing must be public, simple, in USD, and must not charge for viewers,
  projects, diagrams, processes, models, or MCP requests.
- AI provider usage remains separate and transparent. Preserve the existing
  prepaid credit and BYOK behaviour.

The founder's explicit pricing decision is that the hosted individual Costruct
plan costs **$10 per workspace per month**, not $20 per user per month. Do not
describe this price as per-user pricing.

## Approved public prices

Annual prices include two months free. All figures are USD and are flat
workspace prices up to the stated editor allowance. Viewers are unlimited.

| Plan | Intended use | Self-hosted monthly / yearly | Costruct-hosted monthly / yearly |
| --- | --- | ---: | ---: |
| Evaluation | Non-production development and evaluation | Free | Free trial only |
| Individual | One editor | $10 / $100 | **$10 / $100** |
| Team | Up to 10 editors | $49 / $490 | $99 / $990 |
| Business | Up to 50 editors | $199 / $1,990 | $349 / $3,490 |
| Enterprise | Tailored scale and terms | From $500/month | From $750/month |

Enterprise remains a contact-sales route and must not create a zero-dollar
Stripe checkout. Do not invent extra-editor prices in this change. If a
workspace outgrows its editor allowance, direct its billing administrator to
the next plan or Enterprise.

## Customer-facing language

Use concise language along these lines; refine it to fit the established page
voice without changing the meaning:

> Inspect everything. Trial everything. Pay only when you depend on it.

> Run Costruct locally for development, evaluation, and security review at no
> charge. Production use requires a straightforward subscription. Choose
> self-hosted operation or let Costruct handle upgrades, monitoring, and
> backups. Every release becomes AGPL open source after four years.

Call the current code **source-available with a guaranteed open-source
future**. Do not call BSL-covered releases open source before their change date.

Make these points explicit:

- Prices are per workspace, not per user.
- Editor allowances are included; viewers are unlimited.
- There are no project, diagram, model, process, or MCP request charges.
- AI usage is separate and optional.
- Self-hosted and hosted customers receive the same core product capabilities.
- Hosted pricing pays for operation, updates, monitoring, and backups, not for
  access to a deliberately crippled edition.

## Required product and data-model work

The current implementation only models `free`, `pro`, `team`, and `enterprise`
and assumes only `pro` and `team` can use Stripe Checkout. Replace that closed
assumption instead of adding scattered special cases.

1. Add `business` as a first-class plan key everywhere plan keys are typed,
   validated, displayed, administered, reconciled, or tested.
2. Represent deployment as an explicit value such as `hosted` or `self_hosted`.
   Do not infer it from a Stripe price ID or plan name.
3. Model the approved editor allowances: Individual 1, Team 10, Business 50,
   Enterprise custom. Viewers and projects are unlimited on paid plans.
4. Preserve historical subscription and price attribution. Existing
   subscribers must continue to reconcile against their original Stripe Price
   IDs and must not be moved to a new price without a deliberate migration.
5. Add an explicit production-licence entitlement for self-hosted purchases.
   A successful self-hosted checkout must produce a durable entitlement tied to
   the organisation, plan, paid period, deployment type, and eligible release
   or update channel. Do not treat a generic hosted plan flag as proof of a
   self-hosted production licence.
6. Define cancellation honestly. Hosted access follows the paid period. For
   self-hosted customers, preserve the right to run the last version covered by
   their paid licence after cancellation, while access to later versions,
   updates, and paid support requires an active subscription. Record the
   covered version/update boundary durably; do not rely on UI text alone.
7. Do not add hidden usage reporting or phone-home telemetry to self-hosted
   deployments. If licence verification is required, document exactly what is
   checked and minimise transmitted data.

Likely affected areas include, but are not limited to:

- `backend/app/billing_catalog_seed.py`
- `backend/app/models.py` and a new Alembic migration
- `backend/app/product_catalog.py`
- `backend/app/billing.py`
- `backend/app/routers/billing.py`
- `backend/app/production_bootstrap.py`
- `backend/app/production_readiness.py`
- plan and billing schemas in `backend/app/schemas.py`
- `frontend/src/api.ts`
- `frontend/src/PricingPage.tsx`
- `frontend/src/BillingDialog.tsx`
- `frontend/src/AdminAccounts.tsx`
- associated frontend and backend tests

Inspect all plan-key checks with `rg`; the list above is not exhaustive.

## Pricing-page behaviour

- Add a clear deployment choice: **Costruct-hosted** and **Self-hosted**.
- Default to Costruct-hosted, while making self-hosting easy to discover.
- Show monthly and annual billing, with the exact approved amounts above.
- Show `$10 per workspace / month` for hosted Individual. Never render
  `$10/user/month`.
- Keep plan comparison understandable on mobile and with increased text size.
- Explain that Evaluation is non-production. Do not present it as a free
  production tier.
- Enterprise buttons open the existing support/contact route.
- A self-hosted purchase button must remain unavailable, with accurate copy,
  until checkout, entitlement creation, and licence delivery are functional
  end to end. Do not ship a payment path that takes money without delivering a
  usable production entitlement.
- Keep checkout status, cancellation, retry, and reconciliation behaviour as
  safe as the existing flow.

## Stripe catalogue and migration

Stripe Price amounts are immutable. Never overwrite or repurpose the current
Pro or Team Price IDs.

1. Create new test-mode Products/Prices for every self-service combination of
   deployment, plan, and billing period.
2. Use the approved USD amounts exactly. Annual recurring Prices use the annual
   totals above, not a rounded monthly multiplication.
3. Attach stable metadata including `plan_key`, `deployment_type`,
   `billing_cycle`, and a catalogue version.
4. Exercise checkout, webhook reconciliation, cancellation, renewal, failed
   payment, duplicate webhook, and current-state convergence in test mode.
5. Extend production bootstrap/readiness checks to require the complete new
   catalogue and verify product, amount, currency, recurrence, deployment, and
   plan metadata.
6. Preserve legacy Price ID recognition for existing subscriptions. Archive old
   public prices only after the new catalogue is live; archiving must not break
   reconciliation or customer portal management for existing subscriptions.
7. Do not create or modify live-mode Stripe objects merely because tests pass.
   Prepare the exact live catalogue operation, show what it will create, and
   run it only through the repository's guarded production bootstrap/import
   workflow with live credentials deliberately selected.
8. Do not print Stripe secrets or full webhook payloads.

The existing production catalogue import expects exactly four tiers and the
checkout UI only accepts `pro | team`; both boundaries must be deliberately
updated and covered by tests.

## Licensing surfaces

Do not write a novel licence. Prepare the repository and product surfaces for
legal review using standard BSL 1.1 parameters:

- Licensor: use the final legal entity name supplied by the founder; do not
  guess it.
- Licensed Work: the applicable Costruct release.
- Additional Use Grant: `None`, because all production use is paid.
- Change License: `GNU Affero General Public License version 3 or later`.
- Change Date: four years after that release's first public distribution.

Add a visible explanation to the pricing/legal area, but do not claim the final
licence is legally approved until the founder's software-licensing solicitor
has reviewed the BSL notice and the separate commercial production agreement.
Protect the Costruct name and branding separately; neither BSL nor the later
AGPL grant trademark rights.

If external contributions are accepted, add a contributor-rights process that
preserves Costruct's ability to distribute the combined work under BSL, AGPL,
and commercial licences. Do not casually merge third-party contributions before
that process is settled.

## Tests and acceptance evidence

At minimum, prove all of the following:

- Public catalogue returns all approved plans and both deployment choices with
  exact monthly/yearly USD prices.
- Hosted Individual is exactly $10 monthly and $100 yearly.
- Pricing UI says per workspace and never describes these as per-user prices.
- Team and Business editor allowances are 10 and 50 respectively; viewers are
  unlimited.
- Only valid plan/deployment/period combinations reach checkout.
- Stripe test-mode checkouts use the expected immutable Price IDs.
- Webhooks and scheduled reconciliation restore the correct plan and deployment
  without trusting client-supplied metadata.
- Existing subscriptions using legacy Pro/Team Price IDs still reconcile.
- Self-hosted checkout creates the durable production entitlement exactly once,
  including under webhook retries.
- Cancellation preserves access through the paid period and records the
  self-hosted last-covered-version rule.
- Enterprise cannot enter zero-dollar checkout.
- Admin entitlement overrides understand `business` and deployment type.
- Production readiness fails clearly for missing, mismatched, or wrong-mode
  Stripe prices.
- Relevant backend tests, frontend component tests, production build, and the
  existing billing browser journey pass.

Render and inspect the pricing page at desktop and mobile widths before handoff.
Report any capability that remains intentionally unavailable rather than
weakening the acceptance criteria or presenting it as complete.

## Non-goals

- Do not change AI credit pack prices in this work.
- Do not introduce per-MCP-call, per-project, per-model, or viewer billing.
- Do not silently migrate existing subscriptions.
- Do not call BSL-covered releases open source.
- Do not invent a five-year BSL window.
- Do not make unrelated changes in the current dirty worktree.

