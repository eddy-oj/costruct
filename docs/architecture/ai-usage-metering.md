# AI usage metering

## Boundary

AI cost control is infrastructure, not project content. `AgentRun.credit_budget`
is the only added scalar on the workflow record. `AIUsageEvent` is an
append-only organisation ledger for reservations, provider consumption, and
release of unused capacity. It is deliberately excluded from project versions
and does not introduce a model, concept, view, or alternative project hierarchy.

The separate ledger passes the minimal-model admission test because its billing
lifecycle, tenant-level queries, provider idempotency, retention, and security
boundary differ from canvas data.

## Credit calculation

One AI credit represents 1,000 billable tokens. For each provider request:

```text
billable tokens = max(0, input tokens - cached input tokens) + output tokens
credits = max(1, ceil(billable tokens / 1,000))
```

The worker reports provider, model, provider request ID, input tokens, output
tokens, and cached input tokens only after the provider boundary returns usage.
The API rejects blank identity fields and zero-priced platform usage, records
the effective USD cost directly on the immutable usage event, and deduplicates
on organisation, provider, and provider request ID. Provider secrets, prompts,
responses, and chain-of-thought are never stored in the usage ledger.

## Reservation lifecycle

1. Queueing an agent run atomically creates its immutable base version, run,
   and credit reservation. If the organisation lacks capacity, the entire
   transaction rolls back and no orphan version or run remains.
2. The plan gate compares current-month consumed credits plus all outstanding
   reservations with the catalogue limit. Starter has no hosted-agent credits,
   Professional has 2,000 monthly credits, and Enterprise is uncapped by the
   catalogue.
3. Each accepted provider report consumes actual credits and reduces the run's
   outstanding reservation. Actual evidence is retained even if a provider
   overruns the requested budget.
4. Automatic retries keep the remaining reservation. Completion, proposal
   review, cancellation, final failure, and final lease expiry release unused
   capacity. A deliberate manual retry makes a fresh bounded reservation.

Workers receive the budget and remaining usage with the lease. They must stop
before starting a provider request that could exceed the remaining allowance;
the API remains the authoritative recorder after actual usage occurs.

Every production editor-chat call now uses a two-stage accounting admission for
OpenAI and Anthropic. Resolution issues a one-use preparation token bound to the
lease, run attempt, role, step, provider, model, credential source, organisation
connection (for BYOK), and a non-secret digest of the encrypted credential
version. The worker builds the exact request and obtains an authoritative,
non-generative input count from OpenAI `/responses/input_tokens` or Anthropic
`/messages/count_tokens`. The API then pins the counted input, maximum output,
provider/model/account binding, and immutable component-rate snapshot before
the generation request can be sent.

For platform-billed calls, final admission requires the remaining customer USD
hold to cover the aggregate worst-case cost of every admitted but unsettled
call. Provider usage must fit its admitted input/output/cost envelope. Successful
completion requires exactly one provider request identity and one positive USD
charge for every platform call. Organisation-key calls record the same user,
organisation, project, model, request identity, and provider-connection
attribution but consume no Costruct balance because the organisation's provider
account is charged directly.

If a dispatched call fails without complete usage evidence, the run is made
terminal and non-retryable, the bounded customer hold is quarantined, and
`billing_reconciliation_required` is persisted. The hold is never automatically
released as free usage. A platform administrator must use
`POST /api/v1/admin/ai/billing-reconciliation/{run_id}` to either record the
provider usage export or explicitly confirm that the provider account shows no
charge. Both decisions are append-only platform audit events.

The disposable release-acceptance gate retains additional suite-wide call,
token-count, credit, and USD caps on top of these production invariants.

## Read paths

Run list/detail responses aggregate credits and token counts in one grouped
query. Organisation responses aggregate current-month consumption and
outstanding reservations for project picker, billing, and platform-admin
surfaces. No canvas or project-version read joins the usage ledger, preserving
the stopped-ticker and demand-rendered workspace paths.

Platform administrators can open **Usage & costs** from the AI control plane.
The modal reads the append-only consumption ledger and provides 24-hour,
7-day, 30-day, 12-month, and all-time UTC views, with prior-period comparisons,
provider/model and organisation attribution, and separate platform-funded and
organisation-BYOK views. BYOK is deliberately usage-only because Costruct does
not own the organisation's provider invoice.

The same surface supports an advisory monthly platform budget and variance
tolerances. The launch button shows a warning when provider drift is detected,
month-to-date spend reaches 80 percent, the month-end projection exceeds the
budget, or spend has exceeded the budget. Budget status never blocks AI
execution.

## Provider cost reconciliation

OpenAI organisation costs and Anthropic organisation cost reports are imported
as daily `AIProviderCostSnapshot` evidence. Each provider uses a separate,
encrypted, write-only admin credential; this is not the model-execution key.
An optional OpenAI project or Anthropic workspace scope prevents unrelated
provider-account spend from being interpreted as drift. An unscoped connection
is marked explicitly in the dashboard.

The scheduler refreshes the trailing seven completed UTC days and progressively
backfills up to 366 days. Current partial days are excluded. A manual refresh
queues the same idempotent work and is rate-limited; provider-report failure is
reported as monitoring state and never blocks inference. Daily snapshots are
upserted on provider, scope, and bucket, while changes and configuration updates
are retained as platform audit events.

Reconciliation compares provider-reported spend with the platform-funded
ledger over exactly the covered completed-day interval. Drift is raised when
the absolute variance is greater than the larger of the configured USD
tolerance and percentage-of-provider-spend tolerance. A model filter cannot be
reconciled exactly because provider cost reports are not guaranteed to expose
the same canonical model identity, so that view says reconciliation is not
applicable instead of presenting an estimate as fact.

## Operational guarantees

- Organisation row locking serialises reservation and provider-report updates.
- The provider request key makes completion retries idempotent.
- Consumption events attribute the original consuming user as well as the
  organisation, project, run, step, provider model, and provider account source.
- AI-usage credit transactions retain the immutable pricing and credential
  binding used at dispatch.
- Database constraints enforce event shape and token consistency.
- Consumption is assigned to the month in which it is reported; reservation
  balance remains valid across a month boundary until released or consumed.
- Ledger events are append-only through the application contract. Corrections
  should be compensating events rather than mutation of billing evidence.
