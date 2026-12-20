import type { BoardDocument, CanvasNode, ID } from '../types'
import { isGenericCanvasItem } from './canvasItemPolicy'
import { isVisualGroup } from './visualGroups'

export interface GenericLayoutPatch {
  x: number
  y: number
}

const HORIZONTAL_GAP = 96
const VERTICAL_GAP = 54
const COMPONENT_GAP = 96

function candidates(board: BoardDocument, ids: Iterable<ID>) {
  return [...new Set(ids)]
    .map((id) => board.nodes[id])
    .filter((node): node is CanvasNode => Boolean(node)
      && !node.locked
      && !node.hidden
      && !node.parent_node_id
      && !isVisualGroup(node)
      && isGenericCanvasItem(node))
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
}

function packedGrid(nodes: CanvasNode[], startX: number, startY: number) {
  const columns = Math.ceil(Math.sqrt(nodes.length))
  const rows = Array.from({ length: Math.ceil(nodes.length / columns) }, (_, row) => nodes.slice(row * columns, (row + 1) * columns))
  const columnWidths = Array.from({ length: columns }, (_, column) => Math.max(...rows.map((row) => row[column]?.width || 0)))
  const rowHeights = rows.map((row) => Math.max(...row.map((node) => node.height)))
  const columnX: number[] = []
  const rowY: number[] = []
  for (let index = 0; index < columnWidths.length; index += 1) columnX[index] = index ? columnX[index - 1] + columnWidths[index - 1] + HORIZONTAL_GAP : startX
  for (let index = 0; index < rowHeights.length; index += 1) rowY[index] = index ? rowY[index - 1] + rowHeights[index - 1] + VERTICAL_GAP : startY
  return new Map(nodes.map((node, index) => [node.id, { x: columnX[index % columns], y: rowY[Math.floor(index / columns)] }]))
}

function weakComponents(nodes: CanvasNode[], links: Array<[ID, ID]>) {
  const neighbours = new Map(nodes.map((node) => [node.id, new Set<ID>()]))
  for (const [source, target] of links) {
    neighbours.get(source)?.add(target)
    neighbours.get(target)?.add(source)
  }
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const seen = new Set<ID>()
  const components: CanvasNode[][] = []
  for (const node of nodes) {
    if (seen.has(node.id)) continue
    const queue = [node.id]
    let queueIndex = 0
    const component: CanvasNode[] = []
    seen.add(node.id)
    while (queueIndex < queue.length) {
      const id = queue[queueIndex++]
      const item = byId.get(id)
      if (item) component.push(item)
      for (const neighbour of neighbours.get(id) || []) {
        if (seen.has(neighbour)) continue
        seen.add(neighbour)
        queue.push(neighbour)
      }
    }
    components.push(component.sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id)))
  }
  return components
}

function ranksForComponent(nodes: CanvasNode[], directedLinks: Array<[ID, ID]>) {
  const ids = new Set(nodes.map((node) => node.id))
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const outgoing = new Map(nodes.map((node) => [node.id, [] as ID[]]))
  const indegree = new Map(nodes.map((node) => [node.id, 0]))
  for (const [source, target] of directedLinks) {
    if (!ids.has(source) || !ids.has(target) || source === target) continue
    outgoing.get(source)!.push(target)
    indegree.set(target, (indegree.get(target) || 0) + 1)
  }
  const rank = new Map(nodes.map((node) => [node.id, 0]))
  const queue = nodes.filter((node) => indegree.get(node.id) === 0)
  let queueIndex = 0
  const visited = new Set<ID>()
  while (queueIndex < queue.length) {
    const node = queue[queueIndex++]
    visited.add(node.id)
    for (const target of outgoing.get(node.id) || []) {
      rank.set(target, Math.max(rank.get(target) || 0, (rank.get(node.id) || 0) + 1))
      indegree.set(target, (indegree.get(target) || 0) - 1)
      if (indegree.get(target) === 0) queue.push(byId.get(target)!)
    }
  }
  // A directed cycle has no unambiguous hierarchy. Keep its members together
  // in a stable column instead of repeatedly relaxing ranks.
  for (const node of nodes) if (!visited.has(node.id)) rank.set(node.id, 0)
  return rank
}

export function calculateGenericAutoLayout(board: BoardDocument, ids: Iterable<ID>): Map<ID, GenericLayoutPatch> {
  const nodes = candidates(board, ids)
  if (nodes.length < 2) return new Map()
  const selected = new Set(nodes.map((node) => node.id))
  const links = Object.values(board.edges)
    .filter((edge) => edge.source_node_id && edge.target_node_id && selected.has(edge.source_node_id) && selected.has(edge.target_node_id))
    .map((edge) => [edge.source_node_id!, edge.target_node_id!] as [ID, ID])
  const directedLinks = Object.values(board.edges)
    .filter((edge) => edge.directed && edge.source_node_id && edge.target_node_id && selected.has(edge.source_node_id) && selected.has(edge.target_node_id))
    .map((edge) => [edge.source_node_id!, edge.target_node_id!] as [ID, ID])
  const startX = Math.min(...nodes.map((node) => node.x))
  const startY = Math.min(...nodes.map((node) => node.y))
  if (!directedLinks.length) return packedGrid(nodes, startX, startY)

  const patches = new Map<ID, GenericLayoutPatch>()
  let componentY = startY
  for (const component of weakComponents(nodes, links)) {
    const ranks = ranksForComponent(component, directedLinks)
    const levels = new Map<number, CanvasNode[]>()
    for (const node of component) {
      const level = ranks.get(node.id) || 0
      levels.set(level, [...(levels.get(level) || []), node])
    }
    const orderedLevels = [...levels.entries()].sort(([left], [right]) => left - right)
    const columnWidths = orderedLevels.map(([, levelNodes]) => Math.max(...levelNodes.map((node) => node.width)))
    const columnHeights = orderedLevels.map(([, levelNodes]) => levelNodes.reduce((height, node, index) => height + node.height + (index ? VERTICAL_GAP : 0), 0))
    const componentHeight = Math.max(...columnHeights)
    let x = startX
    orderedLevels.forEach(([, levelNodes], column) => {
      let y = componentY + (componentHeight - columnHeights[column]) / 2
      for (const node of levelNodes) {
        patches.set(node.id, { x, y })
        y += node.height + VERTICAL_GAP
      }
      x += columnWidths[column] + HORIZONTAL_GAP
    })
    componentY += componentHeight + COMPONENT_GAP
  }
  return patches
}
