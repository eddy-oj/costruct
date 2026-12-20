import type { BoardDocument, BpmnNormativeMutationResult } from '../types'
import type { CanvasStore } from './engine/store'
import type { PendingBpmnCreation } from './bpmnCreationRecovery'
import { applyCanonicalBpmnReceipt } from './canonicalBpmnReceipt'
import { applyCapturedBpmnChanges } from './bpmnRecoveryPatches'
import { mergeSavedCanvasRow } from './mergeSavedCanvasRow'
import { creationRequestCapture } from './bpmnCreationCapture'

/** A geometry acknowledgement did not save simultaneous formatting. Compare
 * against only the request-owned changes, keeping unsent appearance on both
 * the live canvas and the captured board used by the next generic batch. */
export function applyBpmnCanvasReceipt(store: CanvasStore, baseline: BoardDocument, captured: BoardDocument,
  entry: PendingBpmnCreation, result: BpmnNormativeMutationResult) {
  if (result.project_id !== entry.projectId || result.definition_id !== entry.definitionId
    || result.board_id !== entry.request.board_id || result.board_id !== baseline.id
    || result.process_id !== entry.request.process_id
    || !Array.isArray(result.changed_nodes) || !Array.isArray(result.changed_edges)) return false
  // Retire only a complete acknowledgement of this request, even when other
  // batches and unrelated local edits still remain on the canvas.
  if (entry.mode === 'remove') {
    const nodes=new Set(result.deleted_node_ids || []),edges=new Set(result.deleted_edge_ids || [])
    if(entry.nodes.some(node=>!nodes.has(node.id))||entry.edges.some(edge=>!edges.has(edge.id)))return false
    return applyCanonicalBpmnReceipt(store, baseline, captured, result)
  }
  if (entry.mode !== 'change') {
    const nodes=new Set(result.changed_nodes.map(node=>node.id)),edges=new Set(result.changed_edges.map(edge=>edge.id))
    if(entry.nodes.some(node=>!nodes.has(node.id))||entry.edges.some(edge=>!edges.has(edge.id))
      ||entry.request.operations.some(operation=>
        (operation.kind==='create_node'||operation.kind==='restore_node')&&!nodes.has(operation.client_node_id)
        ||operation.kind==='create_flow'&&!edges.has(operation.client_edge_id)
        ||operation.kind==='restore_elements'&&(operation.node_ids.some(id=>!nodes.has(id))||operation.flows.some(flow=>!edges.has(flow.client_edge_id)))))return false
  }
  const requestCapture = entry.mode === 'change' ? structuredClone(baseline) : creationRequestCapture(baseline, entry, result, captured)
  if (entry.mode === 'change') applyCapturedBpmnChanges(requestCapture, entry.changes || [], baseline)
  const nodes = result.changed_nodes.map(node => {
    const before = requestCapture.nodes[node.id], current = captured.nodes[node.id]
    return before && current ? mergeSavedCanvasRow(before, current, node) : node
  })
  const edges = (result.changed_edges || []).map(edge => {
    const before = requestCapture.edges[edge.id], current = captured.edges[edge.id]
    return before && current ? mergeSavedCanvasRow(before, current, edge) : edge
  })
  if (!applyCanonicalBpmnReceipt(store, baseline, requestCapture, result)) return false
  for (const node of nodes) if (captured.nodes[node.id]) captured.nodes[node.id] = node
  for (const edge of edges) if (captured.edges[edge.id]) captured.edges[edge.id] = edge
  captured.revision = result.board_revision
  return true
}
