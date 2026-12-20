# Route-load and feature-runtime budgets

Costruct2 treats transfer and JavaScript execution as separate performance
budgets from canvas frame time. A stopped ticker makes an open canvas efficient;
it does not compensate for downloading or evaluating unrelated product code
during startup.

## Boundaries

The public and account shell is the entry bundle. `Workspace` is loaded only
after an authenticated user opens a board. Pixi renderer implementations remain
dynamically selected by Pixi. The public homepage's guided product demo is also
deferred until its reserved section approaches the viewport; its component and
stylesheet do not enter the initial public graph. Database modelling has two
further boundaries:

- ordinary DBML opening, validation, and canvas projection use the dedicated
  `@dbml/parse` v2 compiler;
- DDL import and SQL export load `@dbml/core` only after the user explicitly
  requests conversion.

Version history/preview, project documents, invitations, MCP setup, and DBML
dialogs/panels are also lazy workspace features. Their controls provide a small
loading status while the corresponding chunk arrives. In the measured 20
August 2026 production build, the public static graph is 100.2 KiB gzip and the
workspace static graph (including the cached entry and CSS) is 325.7 KiB gzip.

This matters because `@dbml/core` includes multiple SQL grammars and exporters.
In the measured 20 August 2026 budget check it is 2,625.1 KiB gzip, while the dedicated
DBML parser is 71.5 KiB gzip. The multi-dialect runtime therefore does not delay
the public page, normal workspace startup, or ordinary DBML editing.

## Enforced production budgets

`npm run build` runs `scripts/check-bundle-budgets.mjs` after Vite. The check
walks static import graphs and fails the build when:

| Boundary | Maximum gzip transfer |
| --- | ---: |
| Public initial graph, including global CSS | 145 KiB |
| Deferred homepage demo, incremental JavaScript and CSS | 35 KiB |
| Workspace static graph, including the cached entry and CSS | 460 KiB |
| On-demand DBML parser | 100 KiB |

The check uses Vite's build manifest to fail if the homepage demo loses its
dynamic-import or deferred-stylesheet boundary. It also fails if the
multi-dialect conversion runtime enters either static graph, or if the DBML
parser loses its dynamic-import boundary. The large
conversion chunk is reported rather than hidden; reducing it further requires a
different dialect-specific conversion library or a server/worker service, not a
canvas-model change.
