# Browser, mobile, accessibility, and canvas gates

The Playwright suite creates a fresh, repository-local SQLite database for each
run, applies every Alembic migration, and seeds a known project before starting
the API and web development servers. Tests run sequentially because they
exercise one shared collaborative project. A custom `E2E_DATABASE_URL` is
refused unless `E2E_DATABASE_CONFIRM=use-e2e-database` is also present.

The CI browser gate covers:

- public home, sign-in, project picker, and workspace accessibility scans;
- constant-size keyboard/screen-reader canvas object navigation that selects and
  frames nodes or edges in authoritative 2D without materialising a DOM scene;
- desktop and 390×844 touch/mobile viewport behaviour;
- BPMN create/import/governance, compressed draw.io import, and BPMN
  2.0/draw.io/PDF export journeys, plus DBML create/import/governance journeys;
- isolated organisation-chart creation, reusable-role discovery, direct-report
  insertion, deterministic layout, collaboration-safe selection, and cleanup;
- pointer-based timeline scheduling and container movement;
- canvas image and structured XLSX export/import;
- fitted top-down PNG export with restoration of the user's 3D camera;
- cross-session collaboration plus an isolated, distinct-user journey proving
  the project roster, dual-opt-in board pointers, and committed edit delivery;
- zero idle frames and transform-only panning; and
- a mixed 2,500-node/1,000-edge culling, proxy, detail, scene-build, and actual
  WebGL draw-submission budget.

Automated accessibility uses axe WCAG 2.0/2.1 A/AA rules and fails on serious
or critical findings. This is a regression gate, not a claim of conformance.
Before public launch, complete keyboard-only and screen-reader journeys,
contrast/magnification review, reduced-motion checks, and testing on owned
desktop and mobile browser/device combinations. Record tool versions, findings,
exceptions, remediation owners, and retest evidence.

Run locally with:

```bash
make test-e2e
```

The mixed-scene journey attaches its three measured phases as
`mixed-scene-performance.json`. CI always uploads `frontend/test-results` as a
14-day quality-evidence artifact; failures additionally include retained
screenshots and traces. These measurements identify regressions on CI hardware
but do not replace representative production-device evidence.
