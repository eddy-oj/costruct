# Browser import safety

Costruct2 has five browser file-entry points. They share explicit type and size
checks before expensive parsing or canvas mutation; the HTML `accept` hint is
not treated as validation.

| Import | Accepted input | Limits and checks |
| --- | --- | --- |
| Canvas image | PNG, JPEG, GIF, WebP | 5 MB; extension, MIME when supplied, and binary signature must agree. SVG is excluded because it can contain active or externally referenced content. |
| Database DDL | `.sql`, `.ddl` text | 2 MB for selected files and pasted content; rejects unsupported MIME and NUL/binary content. Databricks/Delta normalisation is lazy and browser-only. |
| DBML example data | `.csv`, `.json` | 10,000 rows per table; values are checked against the table columns and uniqueness rules. The encoded board update remains subject to the 8 MB request limit. |
| BPMN and draw.io | `.bpmn`, `.xml`, `.drawio` | 10 MB and 5,000 XML elements; rejects unsupported MIME, binary content, DTDs, and entity declarations before DOM parsing. |
| Timeline workbook | `.xlsx` | 10 MB compressed, 256 ZIP entries, 20 MB per member, 50 MB total declared expansion, 50,000 rows, and 512 columns. ZIP magic, duplicate entries, DTD/entity declarations, and XML parser errors are checked. Only the first worksheet and shared strings are extracted. |

DDL, BPMN, and XLSX files stay in the browser: their parsed content is
normalised into existing model objects, canvas nodes/edges, timelines, and
tasks. There is no generic upload table or copied file lifecycle. Canvas images
are encoded into the image node payload and therefore travel through the
existing governed board-operation and version path; the file itself is not
stored as a separate asset record.

These bounds protect memory, parsing time, archive expansion, and accidental
project bloat. They are product limits, not malware scanning. If the product
later needs arbitrary attachments or larger media, introduce a separately
scanned object-storage lifecycle with quotas and retention rather than placing
binary content in the canonical project model.
