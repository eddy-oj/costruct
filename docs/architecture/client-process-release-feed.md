# Client process-release feed

`GET /api/v1/process-release-feeds/{project_id}` projects canonical BPMN from
released `ProjectVersion` snapshots for downstream client applications.

The endpoint requires a project-scoped MCP bearer token with both `bpmn.read`
and `versions.read`. It accepts `after` and `limit` parameters and returns a
stable, ordered cursor. Each entry contains the exact canonical XML/DI,
semantic document, validation report, definition revision, ProjectVersion
identity, approved review IDs and a canonical content digest.

Only definitions whose stored validation report is valid are emitted. Current
working-copy rows are never substituted for the immutable version snapshot.
Consumers must use their own database and transport inbox; direct cross-product
database access is not supported.

## Diagram layout gate

The canvas auto-layout action is available for governed canonical BPMN. Its
shape moves and connector routes are partitioned from generic board writes and
saved through the canonical normative-operation API with Board revision,
definition revision and graph-digest preconditions. The server updates the
canonical XML, semantic projection, validation evidence and canvas projection
in one transaction; a conflict restores the authoritative snapshot.

Client applications must not repair released coordinates locally. A release
with any peer-shape or label overlap is rejected, so the effective overlap
threshold is zero. The correction workflow is to auto-layout in Costruct2,
review the result and release a successor `ProjectVersion`.
