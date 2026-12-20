# Realtime project collaboration

Costruct2 retains one authenticated WebSocket channel per existing `Project`.
Development uses the in-process adapter. Production requires the PostgreSQL
adapter through `REALTIME_BACKEND=postgres`.

Each committed mutation is delivered immediately to sockets on the handling
API process, then published through PostgreSQL `LISTEN`/`NOTIFY`. Every API
process has a random runtime origin, ignores its own notification echo, and
relays remote events only to sockets already authorised and connected to that
project. Listener failures reconnect with bounded exponential backoff. Publish
failure never rolls back a committed user mutation; operations health reports
the adapter as degraded and clients continue to reconcile canonical HTTP state.

Durable project mutations carry a monotonic `projectSequence` and a normalized
`source` of `user`, `mcp`, `agent`, or `system`. Board snapshots and WebSocket
heartbeats report the current sequence. A client that reconnects, observes a
gap, or discovers a newer server sequence invalidates project queries and
reloads canonical HTTP state. Reconnection uses bounded exponential backoff and
also resumes on browser online, focus, and visibility signals. This makes the
WebSocket a low-latency invalidation channel rather than a second source of
truth; there is intentionally no durable client outbox.

PostgreSQL notifications have a bounded payload. Events under 7,500 bytes keep
their existing shape. Larger events become a small `project.invalidate` signal
containing only project ID, sequence, and event reason. The workspace already
handles unknown project events by invalidating project queries and reloading
the current board, so a large board snapshot is never copied into another
durable system.

## Presence and pointers

`ProjectPresenceLease` stores only short-lived connection metadata: project,
user, current board, connection time, heartbeat time, and activity time. The
roster filters leases after 90 seconds, marks a user idle after 60 seconds, and
aggregates all of one user's browser tabs into a single person with a connection
count and board list. The scheduler deletes expired leases. This table is
operational state, not project history.

The workspace header shows the active/idle project roster and board details.
MCP activity has a separate transient indicator and is never represented as a
human user.

Live pointers require both controls to be true:

- a project Administrator or Owner enables shared pointers for the project;
- each member opts in to sharing their own pointer.

Both controls default off. The server rechecks them, accepts at most eight
pointer samples per second per connection, and relays samples only to other
sockets viewing the same board. Pointer coordinates are never written to the
database. Selections, camera/viewport state, editing locks, and keystrokes are
not shared.

## Verification boundary

The regression boundary covers representative mutation families rather than
duplicating the same transport assertion for every visual node type:

- two isolated Chromium contexts signed in as different users prove roster,
  pointer, and committed timeline propagation;
- the real Streamable HTTP MCP client proves governed MCP writes emit
  `mcp.content.committed` through the project broadcast manager;
- API tests cover ordinary document and linked-record mutation broadcasts;
- a guarded PostgreSQL test publishes from a spawned process and receives on an
  independent listener, proving delivery across a real process boundary;
- unit tests cover event normalization, board-scoped cursor routing, tab
  deduplication, idle state, and the dual opt-in gate.

The PostgreSQL listener uses a dedicated async autocommit connection, as recommended by
the official [Psycopg asynchronous notification guidance](https://www.psycopg.org/psycopg3/docs/advanced/async.html#asynchronous-notifications).
