import type { BoardDocument, CanvasNode } from '../types'

export interface HierarchyOrderPair {
  ancestorOrder: -1 | 0 | 1
  leftBranch: CanvasNode
  rightBranch: CanvasNode
}

function nodePath(board: BoardDocument, node: CanvasNode): CanvasNode[] {
  const path: CanvasNode[] = [node]
  const seen = new Set([node.id])
  let parentId = node.parent_node_id
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId)
    const parent = board.nodes[parentId]
    if (!parent) break
    path.push(parent)
    parentId = parent.parent_node_id
  }
  return path.reverse()
}

/** Resolves the sibling branches that own paint order for two hierarchy nodes. */
export function hierarchyOrderPair(board: BoardDocument, left: CanvasNode, right: CanvasNode): HierarchyOrderPair {
  const leftPath = nodePath(board, left)
  const rightPath = nodePath(board, right)
  let index = 0
  while (index < leftPath.length && index < rightPath.length && leftPath[index].id === rightPath[index].id) index += 1
  if (index === leftPath.length) return { ancestorOrder: -1, leftBranch: left, rightBranch: right }
  if (index === rightPath.length) return { ancestorOrder: 1, leftBranch: left, rightBranch: right }
  return { ancestorOrder: 0, leftBranch: leftPath[index], rightBranch: rightPath[index] }
}
