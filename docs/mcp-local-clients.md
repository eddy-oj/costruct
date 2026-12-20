# Local MCP clients

The application exposes one Streamable HTTP MCP endpoint per project:

```text
http://localhost:8010/mcp/<project-id>/mcp
```

The generated client snippets set an explicit MCP user agent so production
ingress does not reject otherwise valid non-browser requests before they reach
project-token authentication.

The easiest setup is **AI access** in the board header. Create a named token,
copy the secret while it is visible, and copy the configuration for your
client. Tokens are project-bound and revocable. The database stores only a
SHA-256 digest, not the raw secret. Every request also re-checks expiry, the
creating user's active state, and that user's current project role.

Choose only the capabilities that client needs. Read, proposal, and direct-write
access remain hard ceilings; selecting a capability can never elevate a token.
Tool and resource discovery is filtered to the selected capabilities, so a
client does not see unavailable operations. Current project role is rechecked
on every request and overrides stored capabilities after a demotion.

### Persistent local development access

In a server running with `ENVIRONMENT=development`, a project administrator may
explicitly request `"never_expires": true` when creating a token through
`POST /api/v1/projects/{project_id}/mcp-tokens`. Do not send an hours/days expiry
with that option. Its returned `expires_at` is null. Ordinary requests retain
the existing 90-day default. Test and production servers reject this option.
The development option does not change capabilities, project binding, current
user/role checks or revocation. Keep the raw token in an owner-only credential
file outside Git and use a file/environment reference in local tooling.

## Client configuration

Write the token to your shell environment for Codex and Claude Code:

```bash
export PROJECT_CANVAS_MCP_TOKEN='<token copied from AI access>'
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.project_canvas]
url = "http://localhost:8010/mcp/<project-id>/mcp"
bearer_token_env_var = "PROJECT_CANVAS_MCP_TOKEN"
http_headers = { "User-Agent" = "Mozilla/5.0 (compatible; Costruct MCP Client)" }
default_tools_approval_mode = "writes"
```

Claude Code (`.mcp.json`):

```json
{
  "mcpServers": {
    "project-canvas": {
      "type": "http",
      "url": "http://localhost:8010/mcp/<project-id>/mcp",
      "headers": {
        "Authorization": "Bearer ${PROJECT_CANVAS_MCP_TOKEN}",
        "User-Agent": "Mozilla/5.0 (compatible; Costruct MCP Client)"
      }
    }
  }
}
```

VS Code (`.vscode/mcp.json`) can prompt for the token without writing it to the
repository:

```json
{
  "inputs": [
    {
      "id": "project-mcp-token",
      "type": "promptString",
      "description": "Project Canvas MCP token",
      "password": true
    }
  ],
  "servers": {
    "project-canvas": {
      "type": "http",
      "url": "http://localhost:8010/mcp/<project-id>/mcp",
      "headers": {
        "Authorization": "Bearer ${input:project-mcp-token}",
        "User-Agent": "Mozilla/5.0 (compatible; Costruct MCP Client)"
      }
    }
  }
}
```

## Authoring model

The tool surface deliberately keeps semantic content separate from canvas
presentation:

- `get_project_context`, `list_model_objects`, and `get_board_snapshot` are
  read-only. Project context is an index, not a project dump: it returns compact
  board and managed-roadmap summaries plus counts. Use the filtered,
  cursor-paginated `list_model_objects` only when semantic objects are needed;
  its default `summary` detail omits large metadata payloads.
- `get_board_guide` returns the guide summary and up to three sections matched
  to the caller's query. Request `include_full: true` only when the complete
  guide is needed. Results include guide and board revisions, semantic
  freshness, resolved references and stable section citations, while remaining
  within an 8,000-character default or 30,000-character explicit-full bound.
- `read_project_folders` returns either the native board-folder tree or the
  native item-folder tree, its current assignments, and an exact state SHA-256.
  Pass that hash to `organize_board_folders` or `organize_item_folders` to
  create, rename, nest, reorder, or move existing content. A concurrent human
  or agent change makes the request stale and it fails without overwriting the
  newer layout. These operations do not delete folders or content.
- Board export is a server-side MCP workflow and never controls a browser:
  `get_board_export_capabilities` reports the formats and bounds available to
  the caller; `render_board_preview` returns an inline PNG image;
  `inspect_board_layout` returns geometry-linked conformance findings;
  `export_board` creates a short-lived project-token-scoped PNG, PDF, SVG,
  VSDX, or JSON resource; and `get_board_export_status` polls larger jobs.
  Every render requires an exact `expected_board_revision`. A stale revision
  fails closed. Preview and inspection are read-only. Export writes only a
  bounded security audit event and temporary artifact; it does not update the
  board, UI preferences, Timeline, or project versions.
- `apply_board_presentation_patch` is an explicitly opted-in direct-write tool
  requiring `boards.presentation.write`. It changes only the board name, ordinary image/text
  annotations, existing named layers and the saved board camera. The browser
  may restore a personal view or fit visible content when opening the board.
  Supply the
  exact board revision; annotation edits also supply the exact node revision.
  Up to 20 typed edits apply atomically, while stale revisions, protected nodes,
  invalid geometry or an invisible default layer fail without partial writes.
  Existing `canvas.write` and `boards.write` tokens do not discover this tool.
- `search_project_documents` searches project and item-linked documentation and
  returns bounded Markdown content suitable for cited agent context.
- `upsert_project_document` publishes a stable external-keyed document. Updates
  require the current `contentSha256`, so concurrent human or agent edits fail
  closed instead of being overwritten. `search_project_documents` returns that
  hash and `managedExternalKey` for managed standalone documents.
- `read_managed_roadmap` defaults to a compact `summary` containing counts and
  opaque entity/collection ETags. Use `view: "tasks"` with `task_keys`, status
  filters, cursor/limit, and optional deliverables/dependencies for the ordinary
  edit path. `document` and `diagram` views retrieve only those surfaces.
  Submit the returned ETags to `apply_managed_roadmap_patch`; updates/deletes use
  `if_match`, while creates/deletes/reorders also guard membership/order with
  `collection_if_match`. A conflict names only the stale target, so reread that
  target instead of the entire roadmap. Camera edits and unrelated task edits
  do not invalidate a task patch.
- `apply_managed_roadmap_patch` atomically creates, updates, deletes, and reorders
  diagram nodes/edges, lanes, tasks, dependencies, and task deliverables, and
  updates document/timeline settings. It accepts at most 1,000 operations and a
  512,000-byte payload. Deliverables retain stable external keys and their exact
  native, repository, CI, or external references. A no-op/replayed patch returns
  without new roadmap revisions or a realtime broadcast.
- `replace_managed_roadmap` is the lossless full-specification path for initial
  bootstrap and explicit recovery, not routine edits. `view: "full"` (or the
  compatibility `include_sync_spec: true` option) returns the complete canonical
  specification with board/timeline revisions. Full replacement reconciles the
  native records atomically and only increments surfaces whose managed content
  actually changes.
  In the Timeline UI, native documents, boards, BPMN definitions, and project
  versions are selected by name and stored by stable ID; XLSX export/import
  continues to round-trip those IDs in the dedicated Deliverables sheet.
- `read_managed_architecture_board` returns a caller-bounded native architecture
  diagram and its keyed design document. Set `include_sync_spec: true` only
  while preparing an edit. The returned `syncSpec` contains every managed node
  and edge field, the complete Markdown document, the current board revision,
  and the SHA-256 of the complete canonical managed specification. Add a fresh
  `idempotency_key`, edit only the intended fields, and send it directly to
  `sync_managed_architecture_board`.
- `sync_managed_architecture_board` creates one dedicated board atomically when
  both expected preconditions are null. It never adopts an existing same-name
  board. Updates require both `expected_board_revision` and
  `expected_spec_sha256`, reconcile by stable external keys, retain native IDs,
  and leave every unmanaged node, edge, camera value, and layer untouched. A
  hidden, locked canvas ownership node and an exact keyed document marker—not
  mutable camera state—bind the architecture key to its board. Duplicate or
  malformed ownership markers, changed content, stale revisions, and removal of
  a managed node referenced by unmanaged content all fail closed. This surface
  accepts generic canvas nodes only; BPMN remains exclusively canonical BPMN
  content managed by the BPMN tools.
- `preview_canonical_bpmn_import` validates at most 512,000 UTF-8 bytes of BPMN
  2.0 XML without writing and returns bounded blockers/warnings, stable semantic
  and diagram hashes, and no source or canonical XML. Its view tokens select an
  exact Process/Diagram projection for `import_canonical_bpmn`. Optional
  `catalog_definition_id` (a BPMN definition UUID in the same project) validates
  `bpmn:import` declarations, such as call activities to child processes, against
  that definition's stored offline import catalog; callers cannot supply catalog
  content. `revise_canonical_bpmn` always validates a successor with its managed
  predecessor's own stored catalog.
- `import_canonical_bpmn` creates a new canonical BPMN definition, semantic
  catalogue objects, and BPMN DI through the same canonical import service as
  the application. `destination: "new_board"` retains the original behaviour;
  `destination: "existing_board"` additionally requires `board_id`, the exact
  `expected_board_revision`, and an `{x, y, layer_index}` anchor. Stable external
  key, actual destination board name, Process XML ID,
  hashes, and view token are recorded as governance evidence. Existing external
  keys, board names, or Process XML IDs fail closed; this MCP surface never
  performs replacement or imitates BPMN with generic canvas nodes. Its optional
  `governance_controls` list atomically attaches controls to exact task/gateway
  XML IDs. Each control carries a closed Draft 2020-12 parameter schema, one
  exact value set, effective dates, semantic process version, owner, evidence,
  assertions and testing status. Costruct generates stable control and parameter
  release identities, recomputes the canonical parameter SHA-256, rejects
  undeclared or invalid values, and includes the controls in the same immutable
  ProjectVersion. The bounded result returns identifiers and hashes, not BPMN
  XML. A retry with the same idempotency key returns the same release identities.
- Moving an existing canonical process is not an import or a semantic revision.
  Use this safe sequence: read both boards; call
  `preview_canonical_bpmn_relocation` with 1-20 exact definition/source/destination
  moves and their definition and board revisions; inspect its complete identity,
  bounds, digest, link-attention, final-state collision, and blocker evidence; call
  `relocate_canonical_bpmn` with the unchanged moves, returned `planSha256`, and
  a stable idempotency key; read both boards back; export the moved definitions;
  render and inspect every destination; then update any board-level links
  explicitly. Proposal capability stores this exact plan for review without
  changing content. Direct write remains an explicit administrator capability.
  Relocation preserves all process/definition/node/edge/model/activity/XML and
  digest identities, leaves source boards in place, and rejects the complete
  batch on stale, overlapping, or unsafe state. Atomic swaps are supported because
  collision inspection evaluates the final board state. Process-target links follow the preserved root
  identity, while board-target links to an old source board remain unchanged and
  are reported for deliberate follow-up.
- `read_project_version_candidate` reads one exact-label immutable candidate and
  returns bounded version ID/sequence/label, full-state checksum, release/review
  status, artifact evidence, and per-section entity counts. It never returns a
  snapshot, diff, document body, BPMN XML, or other project payload.
- `preview_canonical_dbml_schema` validates a bounded semantic database schema,
  lays it out with the native DBML specialist, and returns deterministic
  canonical DBML plus its semantic SHA-256 without writing project state. Its
  optional `examples` map uses exact `schema.table` keys and stable row keys;
  its optional `version` object supplies the title, description and change
  reason for the immutable database version. Preview validates types, enums,
  unique values and supplied foreign-key references and returns example and
  combined-document SHA-256 evidence without writing.
  `create_canonical_dbml_database` creates the native database model, canvas
  placement, tables, relationships, example rows, and immutable DBML version
  together. Example input is limited to 1,000 rows inside the existing 5 MB
  DBML payload boundary.
  `read_canonical_dbml_database` returns that exact version with the board and
  placement revisions needed for safe editing, documented version metadata,
  the example snapshot, total example count and its SHA-256. Its `tableGroups`
  array contains the current groups in patch format, including each stable
  `model_object_id`.
  `update_canonical_dbml_database` requires both revisions and applies a partial
  semantic patch through the same specialist service. Omitting `examples`
  preserves the current snapshot; supplying it replaces the complete snapshot.
  It never writes directly to DBML tables or creates a parallel document
  representation.

  To rename groups, first confirm that the MCP endpoint's project ID is the
  intended project's ID and that `get_project_context` names the expected board.
  Read each database by its exact `databaseModelObjectId`. Copy the complete
  `tableGroups` array from that readback into `patch.table_groups`, changing only
  the required `name` values. Keep every `model_object_id`, `schema_name`,
  `table_names`, `note`, and `color`. The array order is the user-selected
  navigation and DBML layout order; do not alphabetise it. Supply the readback's `databaseNodeId`,
  `databaseRevision`, and `boardRevision` with a new idempotency key. A group
  list is a complete replacement; omitting a group removes it. A group-only
  patch sends only group metadata, even when the saved DBML is larger than a
  canvas request. Re-read after the update and compare group IDs, table names,
  relationships, examples, and the new version. A stale revision must be
  re-read before retrying.
- `create_project_version_candidate` proposes or creates that exact-label,
  unreleased candidate from the current canonical project state. It fails closed
  on content drift, ambiguous duplicate labels, or reuse of a label for different
  state. It can safely replay an idempotency key or reuse an exact matching
  candidate, but cannot request or decide reviews, release/withdraw a version,
  or restore project state.
- `project-canvas://project/context` and the
  `project-canvas://boards/{board_id}` resource template expose the same
  project-bound context to clients that prefer MCP resources. Completed board
  exports are available for one hour from the returned
  `project-canvas://exports/{export_id}` link and can only be read by the same
  project token that created them.
- `create_model_object`, `place_model_object`, `create_canvas_node`,
  `connect_nodes`, and the administrator-only `create_board` describe governed
  changes. With the default proposal token, calls create an inert proposal that
  a project administrator can inspect, approve, or reject in **AI access**.
- Approval records before/after project versions and audit events. Rejection
  leaves the project unchanged.
- Explicit direct-write tokens are restricted to administrators and apply the
  same operations immediately. They are intended for controlled automation,
  not ordinary agents.

Roadmap, architecture-board, standalone-document, canonical-BPMN and canonical-DBML publishing, and version-candidate creation stay proposal-first
even when a token has the broad `write` access ceiling. `roadmaps.write`,
`architecture.write`, `documents.write`, `bpmn.write`, `dbml.write`, and `versions.write` must be selected explicitly; otherwise
their mutation tools create reviewable proposals. BPMN proposal responses omit
the source XML while retaining its byte count and SHA-256 evidence. Compact
roadmap task reads default to 50 tasks and are capped at 100 per page. The full
recovery view retains the existing caps of 100 diagram nodes, 200 edges, 200
tasks, 400 dependencies, and 30,000 document characters. A full `syncSpec`
never includes an idempotency key.

The routine roadmap edit is intentionally two calls:

```text
read_managed_roadmap(
  roadmap_key,
  view="tasks",
  task_keys=["task-key"],
  include_deliverables=true
)

apply_managed_roadmap_patch(
  roadmap_key,
  operations=[{
    "entity": "task",
    "action": "update",
    "external_key": "task-key",
    "if_match": "<task ETag from the read>",
    "changes": {"progress": 75}
  }],
  idempotency_key="<fresh key>"
)
```

Architecture-board reads are independently capped at 100 managed nodes, 200
managed edges, and 12,000 document characters by default. The document bound
may be raised to the 30,000-character write ceiling. `include_sync_spec` rejects
the entire read if any requested bound would truncate the result. Each accepted
payload, including node styles/payloads, label configuration, containment,
edge ports, waypoints, routing, and ordering, is capped at 512,000 UTF-8 bytes;
individual JSON fields are capped at 8,000 bytes and an edge at 100 waypoints.

The architecture tool signatures are intentionally compact and symmetric:

```text
read_managed_architecture_board(
  architecture_key,
  max_nodes=100,
  max_edges=200,
  document_char_limit=12000,
  include_sync_spec=false
)

sync_managed_architecture_board(
  architecture_key,
  board_name,
  document_title,
  document_markdown,
  nodes,
  edges,
  idempotency_key,
  expected_board_revision=null,
  expected_spec_sha256=null
)
```

For creation, both expected values must be null. For an update, obtain both
values from a fresh complete `syncSpec`; supplying only one is rejected.

All write tools require an `idempotency_key`. Repeating the same tool call with
the same key returns the original result; reusing a key with different input is
rejected. Token permissions are also intersected with the creator's current
project role, so a proposal or direct-write token automatically loses change
tools if its owner is downgraded to viewer.

Read tokens expose only inspection, documentation search, and proposal-status
tools. Change tools are not merely
blocked at execution time; they are absent from MCP discovery for read-only
credentials.

## Visual export workflow

Use this sequence so visual defects are corrected before a downloadable file is
created:

1. Read `get_board_snapshot` and retain its board revision.
2. Call `render_board_preview` with that exact revision and inspect the returned
   image.
3. Call `inspect_board_layout` for overflow, clipping, contrast, overlap,
   connector routing, label, empty-space, and model/decorative-object findings.
4. Correct real architecture entities through canonical model-object tools and
   adjust their board placements. Use decorative canvas nodes only for headings,
   boundaries, and annotations.
5. Read the new revision, render and inspect again.
6. Call `export_board` with a stable idempotency key. If it is queued, poll
   `get_board_export_status`, then read the returned resource link.

The renderer does not fetch external URLs. Hidden layers require an explicit
request, dimensions and object counts are bounded, document metadata is
sanitised, and the artifact includes its exact revision, renderer version,
SHA-256 digest, byte size, MIME type, and expiry.

## Admission limits

Every authenticated request is admitted before the MCP server or tool sees it.
Per token, initialisation/authentication is limited to 60 requests per minute,
reads to 120, proposals to 30, direct writes to 15, and concurrency to four
requests. Stored exports have a separate limit of 10 requests per minute. A
rejected request returns HTTP 429 with `Retry-After`; it does not
create content, proposals, versions, idempotency records, or audit mutations.
Local development coordinates these limits in-process. Production startup
requires `MCP_RATE_LIMIT_BACKEND=postgres`, which coordinates all API workers
through compact operational rate buckets and expiring request leases.
