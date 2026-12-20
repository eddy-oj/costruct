import type { BoardDocument, CanvasNode, ID } from '../types'
import { canvasEdgeLayer } from './layers'

/**
 * Nodes explicitly sent behind the canvas edge band use a negative lift.
 * Ordinary nodes keep covering connectors at their endpoints, while a large
 * backdrop sent to the back no longer blocks connector selection.
 */
export function edgeNodePaintOrder(node: CanvasNode, edgeIsLeft: boolean): number {
  const nodeIsBehindEdges = (Number(node.lift) || 0) < 0
  if (nodeIsBehindEdges) return edgeIsLeft ? 1 : -1
  return edgeIsLeft ? -1 : 1
}

function ancestorIds(board: BoardDocument, node: CanvasNode): ID[] {
  const result: ID[] = []
  const seen = new Set<ID>([node.id])
  let parentId = node.parent_node_id
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId)
    const parent = board.nodes[parentId]
    if (!parent) break
    result.push(parent.id)
    parentId = parent.parent_node_id
  }
  return result
}

/** Keeps connectors to nested nodes above their containers and below their endpoints. */
export function nestedEdgePaintOrder(board: BoardDocument, baseline: readonly ID[]): ID[] {
  const rank = new Map(baseline.map((id, index) => [id, index]))
  const requiredBefore = new Map<ID, Set<ID>>()
  const ancestors = new Map<ID, ID[]>()
  const ancestorsFor = (node: CanvasNode) => {
    const existing = ancestors.get(node.id)
    if (existing) return existing
    const result = ancestorIds(board, node)
    ancestors.set(node.id, result)
    return result
  }

  for (const edge of Object.values(board.edges)) {
    if (!rank.has(edge.id)) continue
    const edgeLayer = canvasEdgeLayer(board, edge)
    const prerequisites = requiredBefore.get(edge.id) || new Set<ID>()
    const endpoints = [edge.source_node_id, edge.target_node_id]
      .map((id) => id ? board.nodes[id] : undefined)
      .filter((node): node is CanvasNode => Boolean(node))
    for (const endpoint of endpoints) {
      if (endpoint.layer_index !== edgeLayer) continue
      for (const ancestorId of ancestorsFor(endpoint)) {
        const ancestor = board.nodes[ancestorId]
        if (ancestor?.layer_index === edgeLayer && rank.has(ancestorId)) prerequisites.add(ancestorId)
      }
    }
    if (prerequisites.size) requiredBefore.set(edge.id, prerequisites)
  }

  const result: ID[] = []
  const emitted = new Set<ID>()
  const visit = (id: ID) => {
    if (emitted.has(id)) return
    for (const prerequisite of [...(requiredBefore.get(id) || [])]
      .sort((left, right) => (rank.get(left) || 0) - (rank.get(right) || 0))) visit(prerequisite)
    emitted.add(id)
    result.push(id)
  }
  for (const id of baseline) visit(id)
  return result
}
