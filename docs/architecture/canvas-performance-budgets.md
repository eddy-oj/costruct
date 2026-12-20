# Canvas performance budgets

Costruct uses a demand-driven canvas. The Pixi ticker stays stopped
while idle, and invalidations are coalesced into bounded render requests. Large
scenes add projected viewport culling and low-detail proxies without adding new
canonical model objects.

## Authenticated page-load budgets

The controlling measurement is an authenticated navigation in a new browser
context, so every sample starts with an empty HTTP cache. A page is ready only
after the canvas reports its first interactive viewport paint; rendering the
workspace toolbar alone does not satisfy the budget.

| Budget | Limit |
| --- | ---: |
| Every controlled cold page sample | less than 500 ms |
| Warm board switch | less than 250 ms |
| Paint snapshot API p95 | less than 150 ms |
| Decoded initial board payload | at most 250 KiB |
| Critical JavaScript and CSS | at most 300 KiB gzip |
| Startup main-thread task | no task over 25 ms |

`npm run profile:load` enforces these limits against production or a staging
deployment. Set `COSTRUCT_PROFILE_BASE_URL`, `COSTRUCT_PROFILE_PROJECT_ID`,
`COSTRUCT_PROFILE_ACCESS_TOKEN`, and `COSTRUCT_PROFILE_USER_JSON`, then set one
of `COSTRUCT_PROFILE_BOARD_ID` for repeated samples of one board or
`COSTRUCT_PROFILE_PROJECT_SWEEP=1` for seven cold samples of every project board.
The profiler paces samples by one second by default so it measures navigation
rather than deliberately overflowing the public API request budget. Override
that interval with `COSTRUCT_PROFILE_SAMPLE_DELAY_MS` when testing a different
edge policy.

The report includes shell-ready, paint-snapshot-ready, interactive-ready,
background-hydration, scene-build, visible-object, API, compression, payload,
and deferred-detail measurements. Non-empty boards must expose at least one
visible object before they may report interactive-ready. Empty boards must
still reach the same canvas milestone. Large inline image sources and editor-
only data are revision-keyed deferred details: their geometry is painted
first, then the original content is restored without blocking interaction.
On a revision cache miss, the in-memory paint snapshot becomes available
immediately and its durable disk copy is written after the response is sent;
cache-volume latency is therefore excluded from the first-paint path.
When a previously permission-validated revision exists, it may provide the
first paint while the current revision rebuilds on the isolated hydration API.
The client replaces it immediately after that background response. Access
changes invalidate this fallback, and first-ever boards still use the
authoritative synchronous path.

## Runtime policy

| Budget | Limit |
| --- | ---: |
| Viewport overscan | 640 CSS pixels |
| Minimum projected size for full detail | 22 CSS pixels |
| Fully detailed nodes per scene build | 900 |
| Readable proxy labels per scene build | 240 |
| Animated edges per scene build | 180 |
| Animated edge particles per scene build | 600 |
| Edge labels per scene build | 320 |
| Actual GPU draw submissions per presented frame | 300 |
| Pan, zoom, and drag frame time | p95 at most 16.7 ms; p99 at most 33.3 ms |
| Input-to-present latency | p95 at most 33.3 ms |
| Interaction long task | none over 50 ms |
| Visible stall | no three consecutive frames over 33.3 ms |
| Quiet period before cull-window maintenance | 250 ms without input |
| Idle canvas after settling | zero frames and zero irrelevant Workspace commits |

Retained node dragging has a separate gesture-local budget. These limits are
inclusive: the real Pixi objects remain live at the limit and the lightweight
outline is selected only after a limit is exceeded.

| Live-drag budget | Limit |
| --- | ---: |
| Moving nodes, including non-rendered descendants | 100 |
| Retained moving-node Pixi display parts | 300 |
| Incident edges | 120 |

Supported visual groups and multi-node selections use their real Pixi parts
when all renderable moving nodes have an available display and the gesture fits
these limits. Selected edges, visible structural/timeline descendants,
unavailable displays, or an exceeded limit use the outline. The mode is locked
for the gesture so camera or scene rebuilds cannot switch representation under
the pointer. A live gesture that loses a required display after activation is
cancelled and redrawn from canonical state.

The 300-part limit counts node display records (body, projected face,
nameplate/label, and selection container parts). Incident edge records are
bounded independently by the 120-edge limit.

Selection overrides level-of-detail so the active object remains fully
interactive. Objects outside the overscanned viewport are omitted. Small or
over-budget objects inside it use interactive Pixi graphics proxies. Edge
animation, animation particles, and labels have independent budgets. DBML table
proxies keep a title-only header at overview scale, while relationship labels
are reserved for selected or fully detailed endpoints. React timeline overlays
plus their internal lanes, grid lines, and task bars are viewport-filtered.

The canvas exposes current scene counts, scene-build/present time, renderer
backend, actual last/maximum frame draw submissions, physical canvas-buffer
bytes, and tracked image-texture bytes as `data-*` attributes on its DOM
element in development and automated-test builds. Production input paths do
not serialize per-object diagnostic data. WebGL instrumentation wraps Pixi's geometry submission point; WebGPU
uses its encoder submission point. Canvas fallback reports instrumentation as
unavailable instead of inventing a number. These are test and diagnostics
signals, not a second persisted model or analytics contract. Texture bytes are
an explicit estimate for application-loaded canvas images only, not a claim to
measure browser, font-atlas, driver, or total GPU memory.

## Automated evidence

These browser checks run in the required CI browser job against a fresh,
migrated and seeded database.

- The static-canvas browser test requires zero new renderer frames after a
  250 ms idle interval and verifies that a small pan uses the camera transform
  without rebuilding the scene.
- The pure 10,000-node grid test requires more than 9,700 nodes to be culled and
  fewer than 300 to be visible at its test camera, while enforcing the 900-node
  detail budget.
- The mixed browser fixture creates 2,500 rectangles, circles, text/code items,
  and icons across four projected layers plus 1,000 straight/smoothstep edges.
  It first exercises automatic fit: more than 1,000 objects must render as
  proxies, no more than 900 may render in full detail, and actual WebGL draw
  submissions must remain within the 300-per-frame ceiling. Every frame seen
  during fit, zoom, and refit must remain below the deliberately hardware-loose
  frame-time and stall budgets above.
  After zooming into an editing viewport, more than 2,000 must be culled and
  fewer than 500 remain visible. Fit must restore the proxy overview.
- The large DBML-shaped browser fixture also verifies that DBML relationships
  allocate zero animation particles by default and that the scene presents no
  frames while idle. During a 24-event table drag, the retained preview must
  advance without a full scene rebuild or board commit; pointer release must
  produce exactly one render rebuild and one board commit.
- A 100,000-object project and board fixture keeps startup payload, rendered
  scene size, and interaction cost bounded by the visible viewport.

Before public launch, capture browser performance traces and target-device
memory evidence, then agree p50/p95 interaction budgets on representative
owned devices. The CI draw-call ceiling is a regression gate, not a substitute
for that device evidence.
