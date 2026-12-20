import type { CanvasNode } from '../types'
import type { BpmnEditTarget } from './bpmn'
import type { BpmnContainerIssue } from './bpmnContainerState'
import type { CanvasStore } from './engine/store'
import { isCanvasLayerHidden } from './layers'

/** A node can be edited only when it and every ancestor are unlocked, visible and writable. */
export function canEditBpmnNode(store: CanvasStore, node: CanvasNode, readOnly = false) {
  if (readOnly) return false
  let current: CanvasNode | undefined = node
  const seen = new Set<string>()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    if (current.locked || current.hidden || (current.model_object_id && store.data.snapshot.access?.modelObjects?.[current.model_object_id] === 'view')) return false
    current = current.parent_node_id ? store.doc.board.nodes[current.parent_node_id] : undefined
  }
  return true
}

export function bpmnIssueNodes(store: CanvasStore, issue: BpmnContainerIssue) {
  return issue.nodeIds.map(id => store.doc.board.nodes[id]).filter((node): node is CanvasNode => Boolean(node && !node.hidden && !isCanvasLayerHidden(store.doc.board, node.layer_index)))
}

export function canHighlightBpmnIssue(store: CanvasStore, issue: BpmnContainerIssue) {
  return bpmnIssueNodes(store, issue).length > 0 || issue.edgeIds.some(id => store.doc.board.edges[id])
}

/** Select the affected nodes and connectors and bring the first one into view. */
export function highlightBpmnIssue(store: CanvasStore, issue: BpmnContainerIssue) {
  const nodes = bpmnIssueNodes(store, issue), edges = issue.edgeIds.filter(id => store.doc.board.edges[id])
  if (!nodes.length && !edges.length) return
  store.actions.setTool('select'); store.actions.setSelection(nodes.map(node => node.id), edges)
  const first = nodes[0] || (edges[0] ? store.doc.board.nodes[String(store.doc.board.edges[edges[0]].source_node_id)] : undefined)
  if (first) { store.actions.setActiveLayer(first.layer_index); store.actions.setCamera({ focusX: first.x + first.width / 2, focusY: first.y + first.height / 2, panX: 0, panY: 0 }) }
}

/** The first editable node for an issue, and which editor view fits it. */
export function bpmnIssueEditTarget(store: CanvasStore, issue: BpmnContainerIssue, readOnly = false): { node: CanvasNode; target: BpmnEditTarget } | null {
  const node = bpmnIssueNodes(store, issue).find(candidate => canEditBpmnNode(store, candidate, readOnly))
  if (!node) return null
  if (node.node_type === 'bpmnPool' || (node.node_type === 'bpmnContainer' && issue.code.startsWith('bpmn_primary_participant_'))) return { node, target: 'pool' }
  return { node, target: node.node_type === 'bpmnContainer' ? 'process' : 'element' }
}
