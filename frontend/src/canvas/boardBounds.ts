import type { CanvasNode } from '../types'

export interface BoardBounds {
  minX: number
  minY: number
  maxX: number
  maxY: number
}

interface VisualSize {
  width: number
  height: number
}

export const EMPTY_BOARD_BOUNDS: BoardBounds = { minX: -900, minY: -680, maxX: 900, maxY: 680 }

/**
 * Finite, content-driven board bounds matching SketchLab and CoStruct. Small
 * boards retain useful working room; large boards grow proportionally.
 */
export function boardBoundsForNodes(
  nodes: CanvasNode[],
  visualSize: (node: CanvasNode) => VisualSize = (node) => ({ width: node.width, height: node.height }),
): BoardBounds {
  if (!nodes.length) return { ...EMPTY_BOARD_BOUNDS }

  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const node of nodes) {
    const size = visualSize(node)
    minX = Math.min(minX, node.x)
    minY = Math.min(minY, node.y)
    maxX = Math.max(maxX, node.x + size.width)
    maxY = Math.max(maxY, node.y + size.height)
  }

  const marginX = Math.max(520, (maxX - minX) * .45)
  const marginY = Math.max(420, (maxY - minY) * .45)
  return {
    minX: minX - marginX,
    minY: minY - marginY,
    maxX: maxX + marginX,
    maxY: maxY + marginY,
  }
}
