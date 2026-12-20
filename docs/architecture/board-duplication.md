# Board duplication

Board duplication copies live canvas nodes and the valid edges between them. An active edge is copied only when every non-null endpoint is among the copied nodes after any BPMN endpoint mapping.

If historical data contains an active edge that points to a soft-deleted or otherwise missing node, the duplicate omits that edge. The source board is not repaired or changed as part of duplication.
