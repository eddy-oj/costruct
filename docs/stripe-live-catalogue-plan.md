# Live Stripe catalogue: December 2026 prices

Status: **prepared, not run.** Test mode is complete (see "Evidence"). Nothing
has been created or changed in live mode.

## Important: deployment is gated on this step

Production readiness now requires the complete 2026-12-r3 price catalogue in live
mode. Until the live prices exist and are recorded in
`deployment/bootstrap/costruct-billing-catalog.json`, the deploy script's
bootstrap and readiness steps will stop with a clear "missing … price" message.
Create the live catalogue (below) before the next production deploy.

## What will be created (live mode)

Three Products (hosted Individual, hosted Team, self-hosted Team) and six
recurring USD Prices in catalogue version `2026-12-r3`. Every price is **per
editor**: the Stripe subscription quantity is the number of paid editor seats.
Annual amounts include two months free.

| Lookup key | Amount |
| --- | ---: |
| `costruct-2026-12-r3-pro-hosted-monthly` | $6.00 per editor / month |
| `costruct-2026-12-r3-pro-hosted-yearly` | $60.00 per editor / year |
| `costruct-2026-12-r3-team-hosted-monthly` | $6.00 per editor / month |
| `costruct-2026-12-r3-team-hosted-yearly` | $60.00 per editor / year |
| `costruct-2026-12-r3-team-self-hosted-monthly` | $5.00 per editor / month (from 4 editors) |
| `costruct-2026-12-r3-team-self-hosted-yearly` | $50.00 per editor / year (from 4 editors) |

There is no Business plan and no self-hosted Individual price: self-hosted
production use is free for up to three editors under the licence's Additional
Use Grant. Team has no editor cap (online purchases stop at 1,000 seats only
to catch typing mistakes). Enterprise has no price and never reaches Checkout;
it adds support, SLA, security review, invoicing, and contract terms by
agreement.

Every price carries metadata `plan_key`, `deployment_type`, `billing_cycle`,
`pricing_unit=editor`, and `catalog_version=2026-12-r3`; every product carries
`plan_key` and `deployment_type`.

The existing live Pro ($5/$50) and Team ($25/$250) prices are **not** changed.
They stay in the catalogue as non-public `2025-legacy` prices so current
subscribers keep reconciling on the price they bought. No subscription is moved.

## Steps

Run these deliberately, with the live secret key selected only for these
commands. The script never prints secrets.

1. Read-only check against live Stripe (creates nothing):

   ```bash
   STRIPE_SECRET_KEY=sk_live_… .venv/bin/python scripts/stripe_subscription_catalog.py plan --mode live
   ```

2. Create the live Products and Prices and record their IDs in the catalogue
   file (also refreshes `costruct-billing-catalog.json.sha256`):

   ```bash
   STRIPE_SECRET_KEY=sk_live_… .venv/bin/python scripts/stripe_subscription_catalog.py apply --mode live --confirm create-live-stripe-catalog
   ```

   Re-running is safe: prices are found again by lookup key and created with
   idempotency keys, and an existing price with a different amount, interval,
   or metadata is refused rather than reused.

3. Set `COSTRUCT_BILLING_CATALOG_SHA256` in the production environment to the
   new checksum, commit the updated catalogue file, and deploy. The guarded
   bootstrap (`--strict --validate-stripe`) re-checks every price's product,
   amount, currency, interval, deployment, and plan metadata before importing,
   and `app.production_readiness` checks them again.

4. In the Stripe Dashboard, review the customer portal configuration so plan
   switching (if enabled) offers only the new prices. Existing subscriptions on
   legacy prices remain manageable.

5. Only after the new catalogue is live and verified, you may archive the
   legacy Pro/Team prices in Stripe. Archiving does not affect existing
   subscriptions, and readiness and reconciliation accept archived legacy
   prices.

## Evidence (test mode, 6 December 2026)

- `scripts/stripe_subscription_catalog.py apply --mode test` created the six
  `2026-12-r3` test prices (reusing existing products). The earlier, never
  sold `2026-12` and `2026-12-r2` test prices, and the test Business and
  self-hosted Individual products, were archived.
- `validate_catalog_with_stripe(..., mode="test")` passed for the full
  catalogue, including legacy prices.
- `backend/scripts/stripe_test_mode_billing_journey.py` passed its checks
  (23/23) against real Stripe test-mode objects, including checkout for
  3 editors at $60 each a year, adding seats with a pro-rata charge, Individual
  moving to Team, Team growing to 120 editors, and a six-seat self-hosted
  licence at $5 per editor: Checkout Session price and amount,
  cancelled checkout, webhook activation from the Stripe price (ignoring
  misleading metadata), duplicate webhook, renewal via test clock, failed
  renewal payment (`past_due`), cancellation at period end, subscription end,
  out-of-order event, self-hosted licence created exactly once, coverage
  extended on paid renewal and kept on cancellation, offline licence
  verification, and a legacy $5 Pro price still reconciling.
