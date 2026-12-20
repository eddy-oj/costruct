# Page-load performance plan

Measured 28 September 2026 against the largest production project and a
sanitised local copy of the same content shape.

## Goal

Every routable page must become usable in less than 500 ms. For a canvas page,
"usable" means that the application shell, board title, controls, current
viewport, and objects in that viewport are painted and interactive. Objects
outside the viewport and editor-only detail may continue to hydrate in the
background, provided that buffering does not block navigation or input.

The release target is:

| Measure | Budget |
| --- | ---: |
| Controlled cold page-ready time, every page in the reference project | < 500 ms |
| Production page-ready p50 | < 600 ms |
| Initial page API work, p95 | < 150 ms |
| Initial decoded board payload | <= 250 KiB |
| Initial workspace JavaScript and CSS | <= 300 KiB gzip |
| Main-thread task during startup | <= 25 ms |
| Buffered object/detail response after user demand, p95 | < 500 ms |

The one-second target applies to page readiness, not to downloading all hidden
or off-screen canonical detail. A user action against buffered content must
respond immediately with a local selection or loading state and complete within
the separate 500 ms detail budget.

## Baseline

Browser timings measure navigation/reload until the canvas object navigator is
visible. API timings are the median of repeated authenticated requests.

| Case | Production | Local copy |
| --- | ---: | ---: |
| Linked page: Receipt or service confirmation - agent-assisted | 2.85 s | 0.67 s |
| Largest page: large Data Model | 5.32 s | 1.76 s |
| Service-map page: large Service Map | 4.79 s | 1.43 s |
| Project item catalogue, 606,190 bytes | 1.15 s | 252 ms |
| Linked-page snapshot, about 70 KiB | 143 ms | 34 ms |
| Largest-page snapshot, about 10.37 MiB | 2.37 s | 617 ms |
| Service-map snapshot, about 1.25 MiB | 3.02 s | 805 ms |
| Page catalogue, 6,752 bytes | 136 ms | 108 ms |

Across all 25 live pages, production snapshot API time has a 162 ms median and
358 ms p95; seven pages exceed the 250 ms initial-API budget. The local copy has
a 39 ms median and 65 ms p95, with two pages above budget. This sweep measures
the API only, so browser parsing and rendering are additional.

The local copy contains 30 board rows (25 live and visible through the current
API), 2,123 stored model objects, 2,196 canvas nodes, 9,058 canvas edges, and 287
DBML versions. The current project catalogue returns 1,204 live explorer items,
including 717 DBML tables.

The largest board returns 813 nodes and 1,529 edges. Its compact snapshot is
still dominated by:

| Snapshot component | Decoded size |
| --- | ---: |
| Node records | 8.79 MiB |
| Edge records | 1.55 MiB |
| Access map | 37 KiB |

The largest repeated fields inside DBML node payloads are approximately
2.55 MiB of columns, 2.01 MiB of example rows, 1.87 MiB of applied DBML source,
275 KiB of checks, 247 KiB of notes, 244 KiB of indexes, and 151 KiB of
governance detail. Most of this is not needed to paint the opening viewport.

The large Service Map has only 45 nodes and eight edges, but its snapshot
contains all 18 related BPMN definitions. Those definitions contribute about
1.20 MiB and make this small visual page the slowest server-side snapshot.

The production build passes the current bundle check, but its measured workspace
graph is 492.4 KiB gzip. That is close to the present 493 KiB enforcement limit
and above the new 400 KiB startup goal.

## Diagnosis

1. Every board eagerly requests and serialises the whole project item catalogue,
   even when the item explorer is closed. This is the main avoidable blocker on
   small boards.
2. The compact board snapshot is not a paint-oriented projection. DBML source,
   examples, notes, checks, indexes, governance data, and full column detail are
   duplicated into the initial response. A service-map page also receives full
   BPMN semantic documents and canonical XML for all 18 referenced definitions.
3. The client waits for a complete snapshot, converts it into the canvas store,
   fits the full scene, and builds the scene before declaring the page ready.
   The 1.76 s local result on the largest board proves that network latency is
   not the only constraint.
4. Board and folder listings calculate permissions per row. This is visible in
   the roughly 108 ms local board-catalogue request for only 25 live boards.
5. Current transfer budgets prevent accidental bundle growth, but there is no
   automated end-to-end page-ready budget for representative project data.

## Delivery plan

### 1. Add a repeatable gate

- Check in a generated, non-sensitive performance fixture shaped like that project.
- Add browser marks for shell paint, first viewport paint, page ready, and full
  background hydration.
- Add `Server-Timing` for authorisation, database work, serialisation, and total
  request time on workspace endpoints.
- Run every live board in the fixture through cold and warm navigation tests.
  Fail CI when any controlled page-ready sample exceeds 500 ms.
- Record p50 and p95 production timings by route and board-size band without
  recording project content.

### 2. Remove project-wide work from the critical path

- Do not request model objects, model-object folders, database instances, or
  the project roster until the corresponding explorer section or feature opens.
- Replace the current eager model-object response with paginated/searchable
  explorer summaries. Fetch editor detail by object id only when selected.
- Cache page/folder/project summaries by project revision and reuse them during
  board switches.
- Resolve all visible page and folder permissions in one database query rather
  than one request per row.

This phase should bring small-board production loads below one second without
changing the canvas data model.

### 3. Introduce an initial board projection

- Add an initial snapshot endpoint containing board metadata, revision, bounds,
  layers, paint geometry, labels, styles, and only the objects needed for the
  opening viewport.
- Move DBML source, example rows, full columns, checks, indexes, notes, and
  governance data to cacheable detail endpoints keyed by object id and revision.
- Move BPMN semantic documents, validation reports, and canonical XML behind a
  definition-detail endpoint. Keep only the id, revision, digest, and paint
  summary in the initial board projection.
- Return lightweight table and database summaries for zoomed-out rendering.
- Order or page remaining geometry by viewport relevance. Fetch off-screen
  chunks after page ready and cancel them when the user changes board.
- Do not send off-screen relationship detail until its endpoints enter the
  overscanned viewport or the user requests a project-wide relationship view.

The large Data Model initial response must fall from 10.37 MiB to less than
250 KiB decoded.

### 4. Make canvas startup progressive

- Paint the workspace shell immediately, then commit the first viewport as soon
  as the initial projection arrives.
- Build visible render records first. Process buffered chunks in bounded batches
  or a worker so no startup task occupies the main thread for more than 25 ms.
- Avoid `response.json()` on multi-megabyte startup responses; use bounded
  chunks or transfer an `ArrayBuffer` to a worker for deferred detail parsing.
- Store board bounds and the preferred opening camera with the board revision so
  opening does not scan the whole scene before first paint.
- Preserve the current demand-driven renderer and scene budgets after hydration.

### 5. Reduce transfer and repeated server work

- Add revision-based `ETag` handling for project catalogues and board chunks.
- Verify gzip/Brotli at the public edge and set immutable caching for revisioned
  data and existing static assets.
- Profile the PostgreSQL plans after payload reduction, then add or adjust
  composite indexes only where query evidence still exceeds the 150 ms API
  budget.
- Cache immutable serialised board projections by board revision; invalidate on
  the same revision boundary already used by collaboration.
- Reduce the workspace startup graph below 300 KiB gzip by deferring closed
  panels and editor-only adapters.

## Acceptance and rollout

1. Run the reference-project sweep on the smallest, median, and largest boards,
   with cold cache, warm cache, and a throttled mainstream laptop profile.
2. Require seven consecutive controlled runs below 500 ms for every live page.
3. Deploy instrumentation first, then the lazy catalogue, then the board
   projection and progressive renderer behind separate rollout flags.
4. Keep each change only when production p95 improves and error, cancellation,
   memory, and interaction metrics do not regress.
5. The goal is complete only when every live reference page passes the hard
   local gate and production measurements show no regression for seven days.
