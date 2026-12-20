import type { BoardDocument, CanvasNode } from '../types'
import { isCanvasLayerHidden } from './layers'

export function protectedNodeReason(board: BoardDocument, node: CanvasNode, layer = node.layer_index, readOnly: ReadonlySet<string> = new Set()): string | null {
  let current: CanvasNode | undefined = node
  const visited = new Set<string>()
  while (current && !visited.has(current.id)) {
    visited.add(current.id)
    if (current.locked) return 'Locked'
    if (current.hidden || isCanvasLayerHidden(board, current.layer_index)) return 'Hidden'
    if (current.layer_index !== layer) return 'On another layer'
    if (readOnly.has(current.id)) return 'Read-only'
    current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
  }
  return null
}
