import type { BoardDocument, BpmnNormativeMutationResult, CanvasNode, CanvasEdge } from '../types'
import type { PendingBpmnCreation } from './bpmnCreationRecovery'

const provenance = 'bpmn_draft_restored_from'
function originalProvenance(target: Record<string, unknown>, original: Record<string, unknown>) {
  if (Object.hasOwn(original, provenance)) target[provenance] = original[provenance]
  else delete target[provenance]
}
export function creationNodeCapture(entry: PendingBpmnCreation, original: CanvasNode, accepted: CanvasNode) {
  const restore = entry.request.operations.some(op => op.kind === 'restore_node' && op.client_node_id === original.id || op.kind === 'restore_elements' && op.node_ids.includes(original.id))
  if (!restore) return structuredClone(original)
  // Restore-node sends an identity, not the user's newer geometry/appearance.
  // Compare those values with the original restored image supplied by server.
  const comparison = structuredClone(accepted)
  originalProvenance(comparison.payload, original.payload)
  return comparison
}
export function creationEdgeCapture(entry: PendingBpmnCreation, original: CanvasEdge, accepted: CanvasEdge, result: BpmnNormativeMutationResult, baseline?: BoardDocument, current?: BoardDocument) {
  const restoring = typeof original.style.bpmn_semantic_key === 'string'
  const comparison = structuredClone(restoring ? accepted : original)
  comparison.style = structuredClone(accepted.style)
  if (!restoring) {
    // A new flow can acquire server defaults the client never supplied.
    // Those absences are not explicit removals of older visual properties.
    for (const key of Object.keys(comparison.style)) if (!Object.hasOwn(original.style, key)) delete comparison.style[key]
  }
  // Create-flow owns these fields; its body does not contain visual styles.
  for (const key of ['source_node_id', 'target_node_id', 'source', 'target', 'waypoints', 'routing', 'label'] as const) {
    ;(comparison as unknown as Record<string, unknown>)[key] = structuredClone(original[key])
  }
  for (const key of ['bpmnFlow', 'bpmnFlowKind', 'manualRoute', 'bpmn_semantic_key']) {
    if (Object.hasOwn(original.style, key)) comparison.style[key] = structuredClone(original.style[key])
    else delete comparison.style[key]
  }
  const pendingEndpointGeometry = [original.source_node_id, original.target_node_id].some(id => {
    if (!id) return false
    const wanted = entry.nodes.find(node => node.id === id) || current?.nodes[id]
    const saved = result.changed_nodes.find(node => node.id === id) || baseline?.nodes[id]
    return wanted && saved && (saved.x !== wanted.x || saved.y !== wanted.y || saved.width !== wanted.width || saved.height !== wanted.height)
  })
  if (pendingEndpointGeometry) {
    // Restore-node revives the last tombstone position, which can differ from
    // the user's Undo. Route points generated at that intermediate position
    // must not replace the bends awaiting the following move transaction.
    comparison.source = structuredClone(accepted.source)
    comparison.target = structuredClone(accepted.target)
    comparison.waypoints = structuredClone(accepted.waypoints)
  }
  originalProvenance(comparison.style, original.style)
  return comparison
}
export function creationRequestCapture(baseline: BoardDocument, entry: PendingBpmnCreation, result: BpmnNormativeMutationResult, current?: BoardDocument) {
  const captured = structuredClone(baseline)
  for (const node of entry.nodes) {
    const accepted = result.changed_nodes.find(item => item.id === node.id)
    if (accepted) captured.nodes[node.id] = creationNodeCapture(entry, node, accepted)
  }
  for (const edge of entry.edges) {
    const accepted = result.changed_edges?.find(item => item.id === edge.id)
    if (accepted) captured.edges[edge.id] = creationEdgeCapture(entry, edge, accepted, result, baseline, current)
  }
  return captured
}
