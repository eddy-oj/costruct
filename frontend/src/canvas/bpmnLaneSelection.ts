import type { BoardDocument, CanvasNode } from '../types'
import { bpmnProcessForNode, nodeDescendants } from './bpmn'
import { protectedNodeReason } from './canvasProtection'

export function laneAdoptionReason(board: BoardDocument, lane: CanvasNode, readOnly: ReadonlySet<string> = new Set()): string | null {
  for (const n of [lane, ...nodeDescendants(board, lane.id)]) {
    const reason = protectedNodeReason(board, n, lane.layer_index, readOnly)
    if (reason) return n.id === lane.id ? reason : `${reason} content in this lane`
  }
  return null
}
export function selectedPoolLanes(board: BoardDocument, ids: Iterable<string>, edgeIds: Iterable<string>): CanvasNode[] {
  const nodes = [...ids].map(id => board.nodes[id])
  if ([...edgeIds].length || nodes.length < 2 || nodes.some(n => !n || n.node_type !== 'bpmnLane')) return []
  const process = bpmnProcessForNode(board, nodes[0])
  return process && nodes.every(n => bpmnProcessForNode(board, n)?.id === process.id) ? nodes.sort((a,b) => a.y-b.y || a.x-b.x || a.sort_order-b.sort_order) : []
}
