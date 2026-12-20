# Editable Visio export acceptance

`payroll.json` is a sanitised snapshot of the payroll acceptance board: 48 objects
(40 catalogue items, five rectangles, two containers and one text object),
42 routed connectors, and 25 dashed lines. IDs, labels and project metadata are
replaced; geometry, styles, label anchors and stacking are retained.

`payroll-geometry.json` records the expected pixel geometry and appearance before
conversion to Visio inches. The frontend adapter and costruct server adapter must
both match it. Keep both fixture files, the frontend writer/tests and the import
validator in step with each other. Review expected changes rather than
regenerating this file simply to make a failing test pass.

## Automated checks

From `frontend`, run:

```sh
npm test -- --run src/canvas/vsdxWriter.test.ts src/canvas/exportDocument.test.ts src/canvas/CanvasExportModal.test.tsx src/canvas/exportSettings.test.ts src/canvas/engine/edgePath.test.ts
npm run build
```

In costruct, also run from the repository root using its Python environment:

```sh
python -m pytest backend/tests/test_visio_export.py backend/tests/test_mcp_exports.py -q
```

CI installs LibreOffice Draw. Import acceptance opens the VSDX in an isolated
profile, converts to SVG, and requires actual page content and at least 48 text
objects. This catches the original blank-page defect that ZIP-only tests missed.
The structural validator also checks relationship targets, XML placement, native
font declarations, finite cached geometry, unique IDs and live connection
references. Scope, visibility, shape variants, themes and empty drawings have
regression coverage. The website endpoint retains its revision checks.

To check a real download without changing application data:

```sh
python scripts/check-visio-import.py /path/to/payroll.vsdx --minimum-texts 48
```

## Manual acceptance and remaining limitation

The corrected payroll files from the frontend and server open visibly in
LibreOffice. An actual browser download was also imported and compared
with the board. Exporting with “Create a project version first” disabled left
the project version count unchanged; both frontend modal suites cover that flow.

LibreOffice's SVG conversion displays the dashed connectors as solid even though
its editable ODG conversion retains dash styles and the VSDX has `LinePattern=2`.
Do not flatten the diagram or replace editable connectors to compensate for that
reader-specific preview behaviour.

Microsoft Visio is unavailable on the implementation machine. Before release,
open actual downloads from the frontend and the server in Microsoft Visio, confirm no
repair prompt, compare dash patterns, text, transparent containers and routes,
edit labels, move connected shapes, then save and reopen. In particular, verify
the live connection formulas after moving or resizing grouped catalogue items.
This check is still outstanding; LibreOffice import is not a substitute for it.

## Format references

- [Microsoft page structure](https://learn.microsoft.com/en-us/openspecs/sharepoint_protocols/ms-vsdx/6b73fe7e-68a4-4f26-846a-891950e0329e)
- [FaceName schema](https://learn.microsoft.com/en-us/office/client-developer/visio/facename-element-facenames_type-complextypevisio-xml)
- [Connection points](https://learn.microsoft.com/en-us/office/client-developer/visio/connection-points-row-connection-points-section)
- [Parent coordinate conversion](https://learn.microsoft.com/en-us/office/client-developer/visio/par-function)
