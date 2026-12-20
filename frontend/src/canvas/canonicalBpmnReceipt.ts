import type { BoardDocument, BpmnNormativeMutationResult } from '../types'
import type { CanvasStore } from './engine/store'
import { mergeSavedCanvasRow } from './mergeSavedCanvasRow'

/** Apply a BPMN acknowledgement without downloading the whole board.
 * The caller suppresses autosave notifications while this runs. Newer local
 * edits remain visible and are saved by the next autosave iteration.
 */
export function applyCanonicalBpmnReceipt(store: CanvasStore, baseline: BoardDocument, captured: BoardDocument, result: BpmnNormativeMutationResult): boolean {
  // Another editor's update can arrive before our older save response.
  // Reconcile from fresh state instead of rolling that update backwards.
  if (result.board_revision < Math.max(baseline.revision, captured.revision,
    store.doc.board.revision, store.data.snapshot.board.revision)) return false
  if (!Array.isArray(result.changed_edges)) return false // Older server: use snapshot reconciliation.
  const structural = result.operation === 'draft_canvas_patch' && result.requires_validation === true
    && Array.isArray(result.deleted_edge_ids)
  const deletedEdges = structural ? [...new Set(result.deleted_edge_ids)] : []
  const deletedNodes = structural && Array.isArray(result.deleted_node_ids) ? [...new Set(result.deleted_node_ids)] : []
  const createdNodes=result.changed_nodes.filter(node=>!baseline.nodes[node.id])
  if (result.changed_nodes.some(node => !captured.nodes[node.id] || (!baseline.nodes[node.id]
      && (!structural || node.board_id!==captured.id || !node.node_type.startsWith('bpmn'))))
    || result.changed_edges.some(edge => !captured.edges[edge.id] || (!baseline.edges[edge.id]
      && (!structural || edge.board_id !== captured.id || edge.style.bpmnFlow !== true)))
    || deletedEdges.some(id => !baseline.edges[id] || baseline.edges[id].style.bpmnFlow !== true || captured.edges[id])
    || deletedNodes.some(id=>!baseline.nodes[id]||!baseline.nodes[id].node_type.startsWith('bpmn')||captured.nodes[id])) return false
  if(createdNodes.length)store.actions.reconcileBpmnNodeIdentities(createdNodes)
  const nodes = result.changed_nodes.flatMap(node => {
    const current = store.doc.board.nodes[node.id]
    return current ? [mergeSavedCanvasRow(captured.nodes[node.id], current, node)] : []
  })
  const edges = result.changed_edges.flatMap(edge => {
    const current = store.doc.board.edges[edge.id]
    return current ? [mergeSavedCanvasRow(captured.edges[edge.id], current, edge)] : []
  })
  for (const node of result.changed_nodes) {
    baseline.nodes[node.id] = structuredClone(node)
    captured.nodes[node.id] = structuredClone(node)
  }
  for (const edge of result.changed_edges) {
    baseline.edges[edge.id] = structuredClone(edge)
    captured.edges[edge.id] = structuredClone(edge)
  }
  for (const id of deletedEdges) { delete baseline.edges[id]; delete captured.edges[id] }
  for (const id of deletedNodes) { delete baseline.nodes[id]; delete captured.nodes[id] }
  for (const board of [baseline, captured]) {
    board.order = board.order.filter(id => !deletedEdges.includes(id)&&!deletedNodes.includes(id))
    for (const row of [...result.changed_nodes,...result.changed_edges]) if (!board.order.includes(row.id)) board.order.push(row.id)
  }
  baseline.revision = captured.revision = result.board_revision
  store.actions.reconcileCanonicalEdges(edges, result.board_revision)
  store.actions.reconcileCanonicalNodes(nodes, result.board_revision)
  const nodeMap = new Map(result.changed_nodes.map(node => [node.id, node]))
  const edgeMap = new Map(result.changed_edges.map(edge => [edge.id, edge]))
  const snapshot = store.data.snapshot
  const definitions = snapshot.bpmnDefinitions?.map(definition => definition.id === result.definition_id ? {
    ...definition, revision: result.definition_revision, validatedVersionId: result.current_version_id,
    normativeAuthority: definition.normativeAuthority ? { ...definition.normativeAuthority,
      graphSha256: result.result_graph_sha256, semanticSha256: result.semantic_sha256, diagramSha256: result.diagram_sha256 } : null,
  } : definition)
  store.actions.loadSnapshot({ ...snapshot, board: { ...snapshot.board, revision: result.board_revision },
    ...(definitions ? { bpmnDefinitions: definitions } : {}),
    nodes: [...snapshot.nodes.filter(node=>!deletedNodes.includes(node.id)).map(node => nodeMap.get(node.id) || node),
      ...result.changed_nodes.filter(node=>!snapshot.nodes.some(saved=>saved.id===node.id))],
    edges: [...snapshot.edges.filter(edge => !deletedEdges.includes(edge.id)).map(edge => edgeMap.get(edge.id) || edge),
      ...result.changed_edges.filter(edge => !snapshot.edges.some(saved => saved.id === edge.id))],
  })
  return true
}
