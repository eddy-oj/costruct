# MCP managed-roadmap performance

## Objective

Routine agent progress updates should complete in two MCP calls—one targeted
read and one patch—with less than 50 KB of combined serialized response data
and p95 end-to-end latency below two seconds under normal local load. Full
roadmap replacement remains available for bootstrap and recovery.

## Before

A read-only baseline against the referenced production-sized roadmap showed why
agents stalled:

| Operation | Returned size | Observed latency | Content |
| --- | ---: | ---: | --- |
| project context | 1,682,984 characters | about 798 ms | 73 boards, 1,307 objects, 92 documents |
| full editable roadmap read | 1,311,333 characters | 0.60–1.17 s | 157 tasks, 98 dependencies, 156 deliverables, 5 nodes, 5 edges |
| bounded roadmap read | 16,537 characters | about 183 ms | deliberately incomplete subset |

The full read also represented the result twice: roughly 718 KB of JSON text
plus 538 KB of structured content. A routine edit then required sending the
entire canonical roadmap back with board revision 962 and timeline revision
270, so unrelated camera or task activity could force another full cycle.

## Implemented fast path

- Project discovery is a compact board/roadmap index; semantic objects are
  filtered and cursor-paginated separately.
- `read_managed_roadmap` defaults to compact summary and targeted task,
  document, or diagram views, returning a short text message plus one structured
  payload.
- `apply_managed_roadmap_patch` supports atomic create/update/delete/reorder
  operations with per-entity and per-collection ETags.
- Unrelated entity changes and board camera revisions do not invalidate a task
  patch. Conflicts name only the stale target.
- Full reconciliation remains available as `replace_managed_roadmap`, and its
  persistence is dirty-aware.
- Fixed-label Prometheus metrics expose per-tool latency, request/response size,
  outcomes, and semantic conflict counts.

## Acceptance evidence

The production-shaped test fixture contains 157 tasks, 98 dependencies, 156
deliverables, 5 diagram nodes, 5 edges, and 10 lanes. Five targeted read/patch
cycles each stayed below 50 KB combined and the measured p95 stayed below two
seconds. A separate project fixture with 73 boards and 1,307 model objects also
kept compact discovery and one paginated object read below 50 KB.

The regression suite covers every supported entity/action, ordering, atomic
rollback, proposal approval with ETag recheck, structured conflicts, unrelated
edit isolation, camera revision isolation, and no-op/idempotent behavior.

These are local acceptance results. No production deployment or production
write benchmark was performed as part of this change.
