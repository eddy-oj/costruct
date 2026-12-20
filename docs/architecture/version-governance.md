# Version governance without a second hierarchy

`ProjectVersion` is Costruct2's only generic version primitive. Release
governance adds four metadata fields to that existing immutable chain:
`release_status`, `release_notes`, `released_at`, and `released_by_id`. It does
not add a release, checkpoint, scoped-version, or project-model table, and it
does not duplicate snapshot content.

## Lifecycle

```text
unreleased ── approved publish ──> released ── reasoned withdrawal ──> withdrawn
     ^                                                                    │
     └──────────────────────────── approved re-publish ───────────────────┘
```

A new version starts `unreleased`. An owner or administrator may publish it
only after at least one review exists, every assigned project review is
approved, and every governed item changed in that checkpoint has approval from
all of its currently required signers on that item version.
The server evaluates this policy atomically; client-side readiness is guidance,
not authorization.

While a version is `released`:

- its snapshot/diff content remains immutable as it always was;
- its release name cannot be renamed;
- review requests and decisions are locked, preserving the evidence that
  satisfied the release gate;
- review evidence remains readable.

Withdrawal requires an owner or administrator, explicit `WITHDRAW`
confirmation, and a reason. It changes only the release state. The version,
original release time, publisher, notes, reviews, and audit events remain. A
withdrawn version may be renamed, reviewed again, and re-published if all
reviews are approved.

## Search and item sign-offs

`ProjectVersionSubject` is an immutable search index over each checkpoint. It
records which project, board, BPMN definition, database, timeline, document,
or activity changed, together with its stable ID, historical name, local
sequence, and added/changed/removed state. It is built with `ProjectVersion`
and can be rebuilt idempotently from existing checkpoints. It is metadata over
the checkpoint chain, not another snapshot or version hierarchy.

`VersionSignoffPolicy` and `VersionSubjectSignoff` are also governance metadata
over indexed subjects. They retain historical decisions across versions, but
only approvals attached to the newest changed item version satisfy release.
Different latest approval versions produce drift; a signer with no approval or
a later request for changes produces a gap. Removed signers remain historical
evidence and no longer affect the current gate.

Search and matrix reads filter inaccessible subjects before matching, counting,
or pagination so protected names and counts are not disclosed.

## API and audit

- `POST /api/v1/projects/{project_id}/versions/{version_id}/release`
  requires `RELEASE` confirmation and optional release notes.
- `POST /api/v1/projects/{project_id}/versions/{version_id}/release/withdraw`
  requires `WITHDRAW` confirmation and a non-empty reason.
- version list and detail responses expose the four release fields, so no
  second release query or client cache is needed.
- publication and withdrawal append `project_version.released` and
  `project_version.release_withdrawn` events and emit project WebSocket events.

Project reviews remain the whole-project approval stage. Item sign-offs add
scope-specific evidence without replacing the project checkpoint chain.
