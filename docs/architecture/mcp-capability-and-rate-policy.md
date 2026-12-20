# MCP capability and rate policy

## Model boundary

`ProjectMCPToken` remains the only MCP credential and permission identity. It
already owns project binding, creator, digest, expiry, revocation, last use, and
the coarse `read` / `propose` / `write` safety ceiling. Fine-grained authority
must therefore be a validated capability list on this existing token, not a new
role, scope hierarchy, project model, or per-tool permission table.

Capabilities may only reduce the access-level ceiling:

| Capability | Minimum access level | Tools/resources |
| --- | --- | --- |
| `project.read` | read | project context resource and `get_project_context` |
| `boards.read` | read | board snapshots/exports and the native board-folder tree with assignments |
| `objects.read` | read | `list_model_objects` and the native item-folder tree with assignments |
| `documents.read` | read | `search_project_documents` |
| `roadmaps.read` | read | compact, targeted `read_managed_roadmap` views and ETags |
| `architecture.read` | read | bounded, optionally lossless managed architecture-board snapshots |
| `bpmn.read` | read | bounded BPMN 2.0 import preview plus revision-checked relocation preview and plan digests |
| `dbml.read` | read | semantic DBML preview and exact canonical DBML version reads |
| `versions.read` | read | bounded exact-label ProjectVersion candidate evidence |
| `proposals.read` | read | `list_change_proposals` |
| `documents.propose` | propose | keyed, hash-guarded document upserts through review |
| `roadmaps.propose` | propose | atomic entity patches or full recovery replacement through review |
| `architecture.propose` | propose | atomic architecture board/document reconciliation through review |
| `bpmn.propose` | propose | fail-closed canonical BPMN import or identity-preserving relocation through review |
| `dbml.propose` | propose | canonical DBML create and revision-guarded update through review |
| `versions.propose` | propose | immutable ProjectVersion candidate creation through review |
| `objects.propose` | propose | create/place semantic objects and organize item folders through review |
| `canvas.propose` | propose | create nodes/connectors through review |
| `boards.propose` | propose + administrator role | create boards and organize board folders through review |
| `objects.write` | write + administrator role | direct create/place semantic objects and item-folder organization |
| `canvas.write` | write + administrator role | direct create nodes/connectors |
| `boards.write` | write + administrator role | direct board creation and board-folder organization |
| `boards.presentation.write` | write + administrator role, explicit opt-in | revision-guarded edits to ordinary image/text annotations, named layer visibility/default and saved board camera |
| `documents.write` | write + administrator role | direct keyed document upsert |
| `roadmaps.write` | write + administrator role | direct atomic roadmap patches or full recovery replacement |
| `architecture.write` | write + administrator role | direct atomic architecture board/document reconciliation |
| `bpmn.write` | write + administrator role | direct canonical BPMN import, relocation, and semantic revision |
| `dbml.write` | write + administrator role | direct canonical DBML create and revision-guarded update |
| `versions.write` | write + administrator role | direct immutable ProjectVersion candidate creation |

Creation defaults remain backward-compatible: read tokens receive all read
capabilities, proposal tokens receive reads plus proposal capabilities, and
write tokens receive reads plus ordinary direct-write capabilities. The
cross-surface `documents.write`, `roadmaps.write`, `architecture.write`, `bpmn.write`, `dbml.write`,
`versions.write`, and `boards.presentation.write` capabilities are never
defaulted: broad write tokens receive their proposal counterparts, and direct
authority must be selected explicitly. The UI may deselect
individual capabilities but cannot select a capability above the access-level
ceiling. Empty lists are valid and expose no tools or resources.

Managed roadmaps use stable external keys and exact ownership markers on their
native `ProjectDocument`, canvas, timeline, lane, task, and dependency records.
Their task deliverables are first-class managed records: native references are
same-project validated, repository evidence can be content-hash bound, and the
lossless read/edit contract preserves entries unless the caller explicitly
changes them.

Ordinary roadmap work uses targeted reads and entity-scoped opaque ETags.
Document and timeline settings have their own ETags; diagram nodes/edges,
lanes, tasks, dependencies, and deliverables have entity ETags; ordered
collections have membership/order ETags. Updates and deletes guard only the
named entity, while creates, deletes, and reorders also guard the relevant
collection. Consequently, unrelated edits and board camera changes do not
conflict. A stale ETag returns structured target/current ETag evidence and the
client rereads only that target. Up to 1,000 mixed operations are validated and
applied in one project-locked transaction. A semantically unchanged or replayed
direct patch creates no roadmap revision, project sequence, or realtime
broadcast; proposal decisions retain their normal governance evidence.

`replace_managed_roadmap` retains full reconciliation for bootstrap and explicit
recovery. It compares expected board/timeline revisions but now persists and
increments only managed surfaces whose content changes. Managed standalone
documents use the same project lock and require the current canonical content
SHA-256 before an update. Both
surfaces fail closed on duplicate markers, stale registries, or revision/hash
drift; neither writes through direct SQL or a parallel storage model.

Managed architecture boards use a dedicated hidden, locked native canvas node
as the authoritative `{architecture_key -> board, document}` ownership marker.
The marker is versioned, exact, and distinct from caller-managed diagram nodes;
it cannot be orphaned by an ordinary whole-object camera update. The paired
`ProjectDocument` starts with an exact keyed marker. Managed nodes and edges
carry exact ownership markers and stable external keys, while their native IDs
remain stable across reconciliation. Creation is atomic and refuses to adopt a
same-name unmanaged board. An update holds the Project lock, compares the
canonical managed-spec SHA-256, claims the expected board revision, and then
reconciles in one transaction. Unmanaged board content, camera state, and layer
state are never rewritten. Duplicate, malformed, stale, truncated, or
cross-referenced deletion states fail closed. The accepted vocabulary is the
generic canvas vocabulary only; the architecture surface cannot create BPMN,
timeline, DBML, or other specialist content.

`read_managed_architecture_board(include_sync_spec=true)` returns the validator's
complete canonical input without an idempotency key. It includes both optimistic
preconditions and every accepted node/edge/document field. It never returns a
partial spec: the caller must allow the complete document (up to 30,000
characters), up to 100 managed nodes, and up to 200 managed edges. The canonical
specification hash excludes only the two concurrency preconditions, so it is
stable for identical managed content and is unaffected by camera changes or
unmanaged annotations.

The ordinary managed-roadmap read defaults to a summary and supports focused
task, document, and diagram views. Task reads accept exact keys, status filters,
cursor/limit pagination, and opt-in deliverables/dependencies. Responses use a
short text result plus one structured payload so MCP clients do not receive the
same JSON twice. `view=full` and compatibility `include_sync_spec=true` retain
the canonical full specification without an idempotency key for recovery. The
full mode rejects the entire read if a supplied bound would truncate it;
partial replacement specifications are never returned.

Canonical BPMN MCP import is similarly native-only. Preview admits at most
512,000 UTF-8 bytes and returns bounded findings/view metadata without echoing
XML or semantic graphs. Import requires the exact preview Process XML ID,
Diagram XML ID, and view token; it invokes the canonical BPMN import service,
records semantic/diagram/source hashes and a stable external-key marker, creates
immutable version evidence, and emits the normal project audit, sequence, and
broadcast evidence. A destination selects either the backward-compatible new
board or a revision-checked existing board with an exact placement anchor. Both
paths only create new processes. Duplicate external keys, canonical definitions,
or Process XML IDs, and new-board name or marker/hash drift are rejected rather
than interpreted as replacement authority. The same atomic import may attach at
most 100 parameterized governance controls to exact task or gateway XML IDs. The
surface accepts only a bounded closed-object subset of JSON Schema Draft 2020-12,
validates an exact value for every declared field, and records deterministic
control/parameter-release identities plus a canonical content hash. Parameter
release content is part of the resulting ProjectVersion; changing a released
value requires a new governed process/control release rather than an in-place
MCP update.

Immutable BPMN reads also support processes created through native authoring.
The reader checks the exact project-version snapshot, project ownership, board
placement, process model identity, semantic process key, selected Process XML ID,
saved validation report and source hashes. Native definitions need no fabricated
MCP import marker. A malformed existing import marker is rejected, and a read
never falls back to the current definition or the first diagram. Both
`versions.read` and `bpmn.read` remain required. Reading a validated snapshot
does not publish, approve or activate the process.

Canonical BPMN relocation is a separate whole-process operation. A read-only
preview accepts 1-20 moves and returns the exact definition, process model,
root container, owned nodes, internal BPMN edges, board revisions, geometry,
content-link attention items, canonical digests, blockers, and a deterministic
plan SHA-256. Applying that exact plan through `bpmn.propose` creates an inert
review proposal; `bpmn.write` applies directly only with the existing explicit
administrator capability. The transaction locks every referenced board and
aggregate in stable ID order, rechecks the plan and all revisions, translates
the aggregate geometry and routing, advances each affected board once, and
creates one immutable project version and one relocation audit event. Canvas,
edge, model-object, definition, Process XML, activity, control, content-link,
and history identities remain unchanged. Process links follow the stable root
identity; board links to a source board are reported and never silently
retargeted. Any foreign project resource, missing edit/control access, stale
revision, external parent or boundary connector, conflicting batch input,
invalid anchor, changed plan, or conflicting idempotency reuse rejects the
whole batch. Source boards remain present even when empty. Generic canvas,
DBML, Timeline, and architecture relocation are intentionally out of scope.

Canonical DBML MCP authoring is native-only as well. Preview accepts the
specialist's bounded semantic schema rather than executable or trusted source
text, builds the native graph, and returns deterministic canonical DBML and a
semantic SHA-256. Optional native example rows and version documentation are
validated in the same bounded preview: table and column names are exact, values
are type/enum checked, unique constraints and supplied foreign keys are
enforced, and the complete input is capped at 1,000 rows and 5 MB. Creation uses
the existing specialist operation to persist the database model, root placement,
tables, relationships, examples and first immutable `DbmlVersion` atomically.
Reads are project-scoped and return the exact current version, version metadata,
examples and their digest together with board and placement revisions. Updates
require both optimistic preconditions and use the existing partial semantic
patch operation; omitted examples are preserved while a supplied snapshot is a
complete replacement. Direct calls use the standard project lock, idempotency,
audit, sequence, and realtime mutation boundary; proposal calls remain inert
until approved.

ProjectVersion candidate MCP operations use the native immutable version
service after project artifacts have been published. `read_project_version_candidate`
selects one exact label and returns only its ID, sequence, label, reconstructed
full-state checksum, release/review status, artifact checksum/kind, and per-section
entity counts. `create_project_version_candidate` captures the current full-state
checksum before proposal creation and fails closed if content drifts before apply.
The same idempotency key replays the original result; a new key may safely reuse
one exact-label candidate only when its reconstructed state still equals the
current project. Multiple exact-label versions are ambiguous and rejected. The
surface creates no reviews and exposes no review-decision, release, withdrawal,
snapshot, diff, or restore authority. Creation records project audit, monotonic
project sequence, immutable version artifact, and bounded post-commit broadcast
evidence in one project-locked transaction.

`apply_board_presentation_patch` is a separate explicit-opt-in direct-write
surface. It accepts at most 20 closed, typed edits against one exact board
revision. A board can be renamed to a non-duplicate project name. Only unlocked, unparented image and text annotations without model
object identity or specialist ownership markers may be moved, resized, relayered or deleted; deletion also
requires no attached links, children or edges. It can target existing layers by
ID to set name, visibility or the one visible default, and can set bounded
finite focus/zoom values in the saved board camera, resetting pan and projection
to a centred flat view. The client can instead restore a recent personal view
or fit visible content on opening, so saved-camera readback is not a screenshot
acceptance check. It never accepts arbitrary
node JSON, changes specialist DBML/BPMN semantics, or grants access by hiding a
layer. The project lock, node revision preconditions, idempotent replay,
project audit, sequence and realtime broadcast are shared with native content
mutations. Existing tokens do not gain this capability by default.

The authenticated MCP context carries an immutable capability set. Dynamic
server-cache keys include a stable digest of that set so reducing a token's
authority cannot reuse a broader cached tool catalogue. Every request continues
to revalidate token activity, expiry, user activity, and current project role.

## Rate and concurrency boundary

Rate state is high-cadence infrastructure and must not be persisted in project
content or `ProjectVersion`. The enforcement interface is keyed by token ID and
operation class:

- authentication/initialisation: 60 requests per minute;
- read tools/resources: 120 calls per minute;
- stored export requests: 10 calls per minute;
- proposal tools: 30 calls per minute;
- direct writes: 15 calls per minute; and
- at most four concurrent MCP requests per token.

Local development uses a bounded in-process adapter. Production uses the shared
PostgreSQL adapter selected by `MCP_RATE_LIMIT_BACKEND=postgres`; production
startup refuses the local adapter. One per-token row lock updates the relevant
fixed-window bucket, reaps expired leases, checks concurrency, and creates the
new lease atomically. Every request releases its lease in an ASGI `finally`
block, while ten-minute expiries recover capacity after worker termination.

Rejections return HTTP 429 with a bounded `Retry-After` before FastMCP receives
the request. The limiter stores only token IDs, operation classes, timestamps,
counters, and short expiries—never raw credentials, arguments, project content,
prompts, or responses. These two infrastructure tables are deliberately absent
from project snapshots and versions. Admin operations health reports the number
of unexpired MCP leases.

## Audit and acceptance

- token create/list responses expose capabilities but never the digest;
- capability reductions take effect on the next request;
- forbidden tools are absent from discovery rather than failing only after a
  client has constructed a call;
- role demotion still overrides stored capabilities;
- revocation and expiry remain immediate;
- concurrent workers share the production limit through PostgreSQL;
- 429 responses include request IDs and do not create proposals, idempotency
  records, versions, or audit mutations; and
- per-tool request counts, latency, request/response sizes, outcomes, and patch
  conflicts use fixed tool-name labels with no project or content labels; and
- MCP policy tests prove read-only, narrow proposal, narrow direct-write,
  demotion, cache invalidation, rate rejection, and concurrency release paths.
