import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { movedConnectorPatches } from './spaceGeometry'
import { protectedNodeReason } from './canvasProtection'
export { movedConnectorPatches } from './spaceGeometry'
export { protectedNodeReason } from './canvasProtection'

export type Geometry = Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>
export interface SpacePlan {
  nodes: Record<string, Geometry>
  edges: Record<string, Partial<CanvasEdge>>
  delta: number
}
export interface SpaceGesture {
  board: BoardDocument
  layer: number
  origin: { x: number; y: number }
  scopeId: string | null
  axis: 'x' | 'y'
  reverse: boolean
  protectedIds: ReadonlySet<string>
}
export const spaceContainer = (n: CanvasNode) => ['container', 'bpmnContainer', 'bpmnPool', 'bpmnLane', 'group'].includes(n.node_type)
export function spaceScope(board: BoardDocument, point: { x: number; y: number }, layer: number): string | null {
  return Object.values(board.nodes).filter(n => spaceContainer(n) && !n.hidden && n.layer_index === layer && point.x >= n.x && point.x <= n.x + n.width && point.y >= n.y && point.y <= n.y + n.height)
    .sort((a, b) => a.width * a.height - b.width * b.height)[0]?.id || null
}
/** All previews and commits are calculated from the immutable pointer-down board. */
export function planSpace(gesture: SpaceGesture, requestedDelta: number): SpacePlan {
  const { board, axis, reverse, layer, origin, scopeId, protectedIds } = gesture
  const size = axis === 'x' ? 'width' : 'height'
  const line = origin[axis]
  // By default the drag direction chooses the side of the guide that moves:
  // left/up moves content before the guide, right/down moves content after it.
  // The reverse modifier intentionally flips that side so space can be removed.
  const moveBeforeLine = (requestedDelta < 0) !== reverse
  const children = new Map<string | null, CanvasNode[]>()
  for (const n of Object.values(board.nodes)) { const key = n.parent_node_id && board.nodes[n.parent_node_id] ? n.parent_node_id : null; children.set(key, [...(children.get(key) || []), n]) }
  const movable = new Map<string, boolean>()
  const canMove = (n: CanvasNode): boolean => {
    if (movable.has(n.id)) return movable.get(n.id)!
    movable.set(n.id, false)
    const allowed = !protectedNodeReason(board, n, layer, protectedIds) && (children.get(n.id) || []).every(canMove)
    movable.set(n.id, allowed)
    return allowed
  }
  const attempt = (delta: number): SpacePlan | null => {
    const nodes: Record<string, Geometry> = {}
    const geometry = (n: CanvasNode): Geometry => nodes[n.id] || { x: n.x, y: n.y, width: n.width, height: n.height }
    let invalid = false
    const translate = (n: CanvasNode, amount: number) => {
      if (!canMove(n)) { invalid = true; return }
      const g = geometry(n); nodes[n.id] = { ...g, [axis]: g[axis] + amount }
      for (const child of children.get(n.id) || []) translate(child, amount)
    }
    const visit = (n: CanvasNode, isScope = false) => {
      if (protectedNodeReason(board, n, layer, protectedIds)) return
      const lo = n[axis], hi = lo + n[size]
      if (!isScope && (moveBeforeLine ? hi <= line : lo >= line)) { if (canMove(n)) translate(n, delta); return }
      if (spaceContainer(n) && lo < line && hi > line) {
        nodes[n.id] = { ...geometry(n), [axis]: lo + (moveBeforeLine ? delta : 0), [size]: n[size] + (moveBeforeLine ? -delta : delta) }
        for (const child of children.get(n.id) || []) visit(child)
      }
    }
    if (scopeId) { const scope = board.nodes[scopeId]; if (scope) visit(scope, true) }
    else for (const root of children.get(null) || []) {
      // A parent on a different layer is never implicitly moved or resized.
      if (root.layer_index === layer) visit(root)
      else for (const n of Object.values(board.nodes)) if (n.parent_node_id === root.id && n.layer_index === layer && !spaceContainer(root)) visit(n)
    }
    // Sibling lanes form one partition. A local horizontal operation expands
    // their frames together while leaving the other lanes' content in place.
    if (axis === 'x') for (const [id, g] of Object.entries(nodes)) {
      const n = board.nodes[id]
      if (n.node_type !== 'bpmnLane' || g.width === n.width) continue
      for (const sibling of children.get(n.parent_node_id) || []) {
        if (sibling.id === id || sibling.node_type !== 'bpmnLane' || Math.abs(sibling.x-n.x) > .01 || Math.abs(sibling.width-n.width) > .01) continue
        if (protectedNodeReason(board,sibling,layer,protectedIds)) { invalid=true; continue }
        nodes[sibling.id] = { ...geometry(sibling), x:g.x, width:g.width }
      }
    }
    // Grow ancestors only as needed. Moving structural rows makes room for growth,
    // without repacking the diagram or consuming deliberate empty space.
    const fit = (n: CanvasNode) => {
      const parent = n.parent_node_id ? board.nodes[n.parent_node_id] : undefined
      if (!parent || !spaceContainer(parent)) return
      const g = geometry(n), p = geometry(parent)
      const end = Math.max(p[axis] + p[size], g[axis] + g[size] + 12)
      const start = Math.min(p[axis], g[axis] - (axis === 'x' && parent.node_type === 'bpmnLane' ? 86 : axis === 'y' && ['bpmnContainer', 'bpmnPool'].includes(parent.node_type) ? 48 : 12))
      if (end !== p[axis] + p[size] || start !== p[axis]) {
        if (protectedNodeReason(board, parent, layer, protectedIds)) { invalid = true; return }
        nodes[parent.id] = { ...p, [axis]: start, [size]: end - start }
      }
      if (axis === 'y' && ['bpmnLane', 'bpmnPool'].includes(n.node_type)) {
        for (const sibling of (children.get(n.parent_node_id) || []).filter(s => s.id !== n.id && ['bpmnLane', 'bpmnPool'].includes(s.node_type) && s.y >= n.y + n.height - .01).sort((a,b) => a.y-b.y)) {
          const s = geometry(sibling), required = g.y + g.height + Math.max(0, sibling.y - n.y - n.height)
          if (s.y < required || (g.height < n.height && s.y > required)) { translate(sibling, required - s.y); fit(sibling) }
        }
      }
      fit(parent)
    }
    for (const id of Object.keys(nodes)) fit(board.nodes[id])
    const overlap = (a: Geometry, b: Geometry) => Math.min(a.x+a.width,b.x+b.width)-Math.max(a.x,b.x) > .01 && Math.min(a.y+a.height,b.y+b.height)-Math.max(a.y,b.y) > .01
    for (const n of Object.values(board.nodes)) {
      if (!nodes[n.id] && (!n.parent_node_id || !nodes[n.parent_node_id])) continue
      const id = n.id, g = geometry(n)
      if (g.width < Math.min(n.width, n.node_type === 'bpmnLane' ? 100 : 40) || g.height < Math.min(n.height, 40)) invalid = true
      const parent = n.parent_node_id ? board.nodes[n.parent_node_id] : undefined
      if (parent && spaceContainer(parent) && n.node_type !== 'bpmnBoundaryEvent') {
        const p = geometry(parent)
        const inset = axis === 'x' && parent.node_type === 'bpmnLane' ? 86 : axis === 'y' && ['bpmnContainer', 'bpmnPool'].includes(parent.node_type) ? 48 : 12
        const beforeClearance = n[axis] - parent[axis]
        if (g[axis] < p[axis] + Math.min(inset, beforeClearance) - .01 || g[axis]+g[size] > p[axis]+p[size] - Math.min(12, parent[axis]+parent[size]-n[axis]-n[size]) + .01) invalid = true
      }
      for (const sibling of children.get(n.parent_node_id) || []) {
        if (sibling.id !== id && sibling.layer_index === layer && !sibling.hidden && n.node_type !== 'bpmnBoundaryEvent' && sibling.node_type !== 'bpmnBoundaryEvent' && !overlap(n,sibling) && overlap(g,geometry(sibling))) invalid = true
      }
    }
    if (invalid) return null
    for (const id of Object.keys(nodes)) if (['x','y','width','height'].every(key => nodes[id][key as keyof Geometry] === board.nodes[id][key as keyof Geometry])) delete nodes[id]
    const transform = (p: {x:number;y:number}) => (moveBeforeLine ? p[axis] <= line : p[axis] >= line) ? { ...p, [axis]: p[axis] + delta } : p
    return { nodes, edges: movedConnectorPatches(board, nodes, layer, scopeId ? (p) => {
      const s = board.nodes[scopeId]; return p.x >= s.x && p.x <= s.x+s.width && p.y >= s.y && p.y <= s.y+s.height ? transform(p) : p
    } : transform), delta }
  }
  const direct = attempt(requestedDelta)
  if (direct) return direct
  let low = 0, high = 1
  for (let i = 0; i < 24; i++) { const mid = (low+high)/2; if (attempt(requestedDelta*mid)) low=mid; else high=mid }
  return attempt(requestedDelta*low) || { nodes:{}, edges:{}, delta:0 }
}
