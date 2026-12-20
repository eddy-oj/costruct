# BPMN activity names and execution classification

An activity name tells a reviewer what business work occurs. It must not double as an execution badge or an
implementation-status message.

Use a short verb-led business label, such as:

- `Prepare the proposed reference data change`
- `Check type, version and effective dates`
- `Publish the approved version`

Do not prefix a task with `Manual`, `Assisted`, `Assistant`, `Deterministic` or `Non-deterministic`. Those words
make diagrams harder to compare and can imply that an unbound design is already running.

Use the activity classification control for execution metadata:

- `deterministic` means the intended result is fixed by versioned inputs and rules;
- `non-deterministic` means model output may vary and must remain a reviewable proposal.

The classification is independent of the business label. Equivalent human-prepared and AI-proposed variants
should reuse the same task name when they produce the same business outcome.

Classification is also independent of implementation state. A classification-only binding does not prove that
an agent, model, tool, registered action or workflow runtime exists. Costruct does not attach implementation state
to individual AI-classified tasks. Diagram-level readiness or task-planning status needs a separate design before
it is introduced. Do not describe a classified activity as executable automation without separate runtime evidence.

Before publishing a comparison board, check that:

1. the manual variant completes the same business outcome without AI;
2. task names contain business actions only;
3. every AI-proposed activity has deterministic or non-deterministic metadata;
4. human decisions and manual takeover remain explicit;
5. classification is not presented as proof of implementation; and
6. exports and the saved server readback retain the same classification metadata.
