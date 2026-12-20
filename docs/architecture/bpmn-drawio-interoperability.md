# BPMN and draw.io interoperability

Costruct2 treats draw.io as an interchange adapter, not as a canonical model.
The browser accepts bounded `.bpmn`, `.xml`, and `.drawio` XML files through
one hardened boundary: 10 MB maximum, 5,000 XML elements maximum, matching
extension/MIME metadata, no binary NUL bytes, and no DTD or entity declarations.
Both nested/uncompressed and standard base64 raw-deflate diagram bodies are
accepted. Compressed bodies are inflated incrementally and stopped above 10 MB;
the decoded XML is then checked again for unsafe declarations and element count.

`mxGraphModel` cells are normalised directly into the existing BPMN
`CanvasNode` and `CanvasEdge` representation. The adapter:

- accepts explicit `data-node-type` or `data-bpmn-node-type` annotations;
- recognises conservative BPMN-like draw.io styles for pools, lanes, events,
  gateways, data objects, annotations, and tasks;
- resolves nested mxGeometry coordinates into absolute board positions;
- preserves the original cell identifier and style as payload metadata;
- imports valid source/target connectors as BPMN sequence or message flows; and
- reports unsupported shapes and broken connector endpoints instead of
  creating generic semantic objects.

Files without usable geometry use the existing BPMN layout calculation. The
preview and placement flows are the same as BPMN 2.0 XML imports, including
destination-page choice and the completion report.

Canonical BPMN import begins in **Strict** mode. If validation fails, the preview
exposes two explicit recovery policies instead of silently changing the source:

- **Repair layout and recheck** accepts only repairable BPMN DI/layout findings,
  regenerates a clean orthogonal native layout, and validates that generated
  canonical document before enabling import.
- **Import anyway with errors** performs a best-effort native conversion when the
  BPMN can still be parsed and represented. It regenerates the layout and stores
  the original source validation report, selected policy, and accepted error
  codes on the saved BPMN definition.

Neither recovery policy bypasses the hardened XML boundary. Unsafe declarations,
malformed or oversized XML, unavailable normative validation, parse failures,
and BPMN semantics that cannot be represented remain blocking and make no writes.

The separate **Export draw.io** action serialises the selected process and its
existing descendants and BPMN flows to an uncompressed `mxGraphModel`. Nested
coordinates are written relative to their existing parent, while edge
waypoints remain absolute. Explicit node- and flow-kind attributes preserve
semantics when the result is imported back into Costruct2. No draw.io document
is persisted and BPMN 2.0 export remains unchanged.

The separate **Export PDF** action lazy-loads a presentation-only adapter. It
projects the same BPMN nodes, nested containers, flows, labels, and waypoints to
a fitted top-down A4 landscape page, rasterised at 144 DPI and wrapped in a
portable PDF 1.4 document with title metadata. The adapter adds no server round
trip, saved export record, `ViewNode`, `Concept`, or `ProjectModel` hierarchy.
