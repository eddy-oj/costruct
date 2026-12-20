import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { canvasEdgeLayer, isCanvasEdgeHidden } from './layers'
export type Geometry = Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>

/** Route patches preserve endpoint anchors and manual intermediate bends. */
export function movedConnectorPatches(board: BoardDocument, nodes: Record<string, Geometry>, layer?: number, transform?: (p: { x: number; y: number }) => { x: number; y: number }): Record<string, Partial<CanvasEdge>> {
  const result: Record<string, Partial<CanvasEdge>> = {}
  for (const edge of Object.values(board.edges)) {
    if (isCanvasEdgeHidden(board, edge) || edge.style.locked || (layer !== undefined && canvasEdgeLayer(board, edge) !== layer)) continue
    const movement = (id: string | null, endpoint: CanvasEdge['source']) => {
      const before = id ? board.nodes[id] : undefined, after = id ? nodes[id] : undefined
      if (!before || !after) return { x: 0, y: 0 }
      const offset = endpoint.offset ?? .5
      const u = endpoint.port === 'left' ? 0 : endpoint.port === 'right' ? 1 : typeof endpoint.x === 'number' ? (endpoint.x-before.x)/before.width : offset
      const v = endpoint.port === 'top' ? 0 : endpoint.port === 'bottom' ? 1 : typeof endpoint.y === 'number' ? (endpoint.y-before.y)/before.height : offset
      return { x: after.x-before.x + u*(after.width-before.width), y: after.y-before.y + v*(after.height-before.height) }
    }
    const a = movement(edge.source_node_id, edge.source), b = movement(edge.target_node_id, edge.target)
    const source = edge.source_node_id ? (a.x || a.y ? { ...edge.source, ...(typeof edge.source.x === 'number' ? { x: edge.source.x + a.x } : {}), ...(typeof edge.source.y === 'number' ? { y: edge.source.y + a.y } : {}) } : edge.source) : transform && typeof edge.source.x === 'number' && typeof edge.source.y === 'number' ? { ...edge.source, ...transform({ x: edge.source.x, y: edge.source.y }) } : edge.source
    const target = edge.target_node_id ? (b.x || b.y ? { ...edge.target, ...(typeof edge.target.x === 'number' ? { x: edge.target.x + b.x } : {}), ...(typeof edge.target.y === 'number' ? { y: edge.target.y + b.y } : {}) } : edge.target) : transform && typeof edge.target.x === 'number' && typeof edge.target.y === 'number' ? { ...edge.target, ...transform({ x: edge.target.x, y: edge.target.y }) } : edge.target
    const sameMove = a.x === b.x && a.y === b.y && (a.x || a.y)
    const waypoints = edge.waypoints.map((p, index) => {
      if (sameMove) return { x: p.x + a.x, y: p.y + a.y }
      if (!(a.x || a.y || b.x || b.y)) return !edge.source_node_id && !edge.target_node_id && transform ? transform(p) : p
      if (transform) return transform(p)
      const weight = (index + 1) / (edge.waypoints.length + 1)
      return { x: p.x + a.x * (1 - weight) + b.x * weight, y: p.y + a.y * (1 - weight) + b.y * weight }
    })
    if (JSON.stringify([source, target, waypoints]) !== JSON.stringify([edge.source, edge.target, edge.waypoints])) result[edge.id] = { source, target, waypoints }
  }
  return result
}
