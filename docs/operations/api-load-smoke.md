# API concurrency smoke gate

The PostgreSQL CI job runs a bounded authenticated concurrency gate against a
real API process. It exercises project lists, board lists, canonical board
snapshots, and concurrent temporary board/create-operation/delete cycles. The
write scenario requires the exact confirmation
`create-and-delete-temporary-boards`; it never modifies an existing board.

The CI profile performs 180 reads at concurrency 12 and 12 temporary write
cycles at concurrency 4. It requires a zero error rate and aggregate p95 below
1,000 ms. These deliberately tolerant shared-runner budgets catch deadlocks,
connection exhaustion, unbounded regressions, authorization failures, and
broken cleanup. They are not a throughput or production-capacity claim.

Run the read-only profile against a local API with:

```bash
make load-smoke
```

Enable temporary writes only against an approved disposable or test project:

```bash
cd backend
../.venv/bin/python scripts/load_smoke.py \
  --write-cycles 12 \
  --write-concurrency 4 \
  --confirm-writes create-and-delete-temporary-boards
```

Credentials default to the development seed identity. Override
`LOAD_TEST_BASE_URL`, `LOAD_TEST_EMAIL`, and `LOAD_TEST_PASSWORD` for another
environment. The chosen identity must own or administer its first accessible
project for the write profile. Temporary boards are soft-deleted through the
normal API, preserving the platform's audit and recovery semantics.

Before launch, run a separate production-shaped capacity and soak exercise with
realistic snapshot sizes, mixed read/write ratios, concurrent WebSockets,
multiple API replicas, workers and schedulers, expected network latency, and
the production database topology. Record the dataset, commit and image digests,
infrastructure, traffic profile, p50/p95/p99, throughput, saturation, errors,
recovery behaviour, and an explicit go/no-go decision. Do not point the write
profile at customer data.
