import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../types'
import { isGenericCanvasItem } from './canvasItemPolicy'
import { isVisualGroup } from './visualGroups'

/**
 * Hand-built trees and grids for plain canvas items.
 * A tree is read from connectors: each connector runs from a parent (source) to a child (target).
 */

export const TREE_LEVEL_GAP = 72
export const TREE_SIBLING_GAP = 32
export const TREE_STACK_GAP = 12
export const TREE_STACK_INDENT = 24
export const GRID_DEFAULT_GAP = 16

export interface PositionPatch { x: number; y: number }
export interface SizedPatch extends PositionPatch { width?: number; height?: number }
export interface TreeLayoutOptions { stackLeaves?: boolean }
export interface ConnectorPortPatch { source: CanvasEdge['source']; target: CanvasEdge['target'] }
export interface TreeLayoutResult { nodes: Map<ID, PositionPatch>; connectors: Map<ID, ConnectorPortPatch>; branches: Set<ID> }
export interface GridLayoutOptions { columns: number; gap?: number; equalSize?: boolean }

const isTreeItem = (node: CanvasNode | undefined): node is CanvasNode => Boolean(node)
  && !node!.hidden
  && !isVisualGroup(node!)
  && isGenericCanvasItem(node!)

/** Parent → children and child → parents, read from connectors between plain canvas items. */
export function treeEdges(board: BoardDocument, branchesOnly = false) {
  const children = new Map<ID, ID[]>()
  const parents = new Map<ID, ID[]>()
  const edges = Object.values(board.edges)
    .filter((edge): edge is CanvasEdge & { source_node_id: ID; target_node_id: ID } => Boolean(
      edge.source_node_id && edge.target_node_id && edge.source_node_id !== edge.target_node_id
      && (!branchesOnly || edge.style.treeBranch === true)
      && isTreeItem(board.nodes[edge.source_node_id]) && isTreeItem(board.nodes[edge.target_node_id]),
    ))
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
  for (const edge of edges) {
    children.set(edge.source_node_id, [...(children.get(edge.source_node_id) || []), edge.target_node_id])
    parents.set(edge.target_node_id, [...(parents.get(edge.target_node_id) || []), edge.source_node_id])
  }
  return { children, parents }
}

/** The parent an item hangs from, if a connector leads into it. */
export function treeParent(board: BoardDocument, id: ID): ID | null {
  return treeEdges(board).parents.get(id)?.[0] || null
}

/** Follows connectors upwards to the top of the tree. Loops stop at the first repeat. */
export function treeRoot(board: BoardDocument, id: ID): ID {
  const { parents } = treeEdges(board)
  const seen = new Set<ID>([id])
  let current = id
  for (;;) {
    const parent = parents.get(current)?.[0]
    if (!parent || seen.has(parent)) return current
    seen.add(parent)
    current = parent
  }
}

interface TreeItem { node: CanvasNode; children: TreeItem[]; stacked: boolean; width: number; height: number }

function buildTree(board: BoardDocument, rootId: ID, children: Map<ID, ID[]>, claimed: Set<ID>, options: TreeLayoutOptions, depth = 0): TreeItem {
  const node = board.nodes[rootId]
  claimed.add(rootId)
  const childNodes = (children.get(rootId) || [])
    .filter((id) => !claimed.has(id) && isTreeItem(board.nodes[id]))
  for (const id of childNodes) claimed.add(id)
  const items = childNodes
    .map((id) => board.nodes[id])
    .sort((left, right) => left.x - right.x || left.y - right.y)
  const built = items.map((child) => {
    claimed.delete(child.id)
    return buildTree(board, child.id, children, claimed, options, depth + 1)
  })
  // Below the top row, children are listed as an indented outline under their parent.
  const stacked = options.stackLeaves !== false && depth > 0 && built.length > 0
  if (stacked) built.sort((left, right) => left.node.y - right.node.y || left.node.x - right.node.x)
  const width = stacked
    ? Math.max(node.width, TREE_STACK_INDENT + Math.max(...built.map((child) => child.width)))
    : built.length
      ? Math.max(node.width, built.reduce((sum, child, index) => sum + child.width + (index ? TREE_SIBLING_GAP : 0), 0))
      : node.width
  const height = stacked
    ? node.height + 4 + built.reduce((sum, child) => sum + TREE_STACK_GAP + child.height, 0)
    : node.height + (built.length ? TREE_LEVEL_GAP + Math.max(...built.map((child) => child.height)) : 0)
  return { node, children: built, stacked, width, height }
}

function placeTree(item: TreeItem, left: number, top: number, out: Map<ID, PositionPatch>) {
  if (item.stacked) {
    out.set(item.node.id, { x: left, y: top })
    let y = top + item.node.height + TREE_STACK_GAP + 4
    for (const child of item.children) {
      placeTree(child, left + TREE_STACK_INDENT, y, out)
      y += child.height + TREE_STACK_GAP
    }
    return
  }
  out.set(item.node.id, { x: left + (item.width - item.node.width) / 2, y: top })
  if (!item.children.length) return
  const childrenWidth = item.children.reduce((sum, child, index) => sum + child.width + (index ? TREE_SIBLING_GAP : 0), 0)
  let x = left + (item.width - childrenWidth) / 2
  const childTop = top + item.node.height + TREE_LEVEL_GAP
  for (const child of item.children) {
    placeTree(child, x, childTop, out)
    x += child.width + TREE_SIBLING_GAP
  }
}

/**
 * Arranges every tree that a selected item belongs to, top-down. The top item stays where it is.
 * With stackLeaves (the default), a parent whose children have no children of their own lists them underneath it.
 */
export function calculateTreeLayout(board: BoardDocument, ids: Iterable<ID>, options: TreeLayoutOptions = {}): Map<ID, PositionPatch> {
  return calculateTreeArrangement(board, ids, options).nodes
}

/** Positions plus connector ends: listed children hang off the parent's left side, spread children off its bottom. */
export function calculateTreeArrangement(board: BoardDocument, ids: Iterable<ID>, options: TreeLayoutOptions = {}): TreeLayoutResult {
  const { children } = treeEdges(board)
  const pairs = new Map<string, boolean>()
  const collect = (item: TreeItem) => {
    for (const child of item.children) {
      pairs.set(`${item.node.id}>${child.node.id}`, item.stacked)
      collect(child)
    }
  }
  const roots = [...new Set([...ids].filter((id) => isTreeItem(board.nodes[id])).map((id) => treeRoot(board, id)))]
  const out = new Map<ID, PositionPatch>()
  const claimed = new Set<ID>()
  for (const rootId of roots) {
    if (claimed.has(rootId)) continue
    const tree = buildTree(board, rootId, children, claimed, options)
    if (!tree.children.length) continue
    collect(tree)
    const placed = new Map<ID, PositionPatch>()
    placeTree(tree, 0, 0, placed)
    const anchor = placed.get(rootId)!
    const root = board.nodes[rootId]
    for (const [id, patch] of placed) {
      const node = board.nodes[id]
      if (node.locked) continue
      out.set(id, { x: Math.round(patch.x - anchor.x + root.x), y: Math.round(patch.y - anchor.y + root.y) })
    }
  }
  for (const [id, patch] of out) {
    const node = board.nodes[id]
    if (node.x === patch.x && node.y === patch.y) out.delete(id)
  }
  const connectors = new Map<ID, ConnectorPortPatch>()
  const branches = new Set<ID>()
  for (const edge of Object.values(board.edges)) {
    const stacked = pairs.get(`${edge.source_node_id}>${edge.target_node_id}`)
    if (stacked === undefined) continue
    branches.add(edge.id)
    const want = stacked ? ['left', 'left'] : ['bottom', 'top']
    if (edge.source.port === want[0] && edge.target.port === want[1] && edge.routing === 'smoothstep') continue
    connectors.set(edge.id, {
      source: { ...edge.source, port: want[0], offset: undefined },
      target: { ...edge.target, port: want[1], offset: undefined },
    })
  }
  return { nodes: out, connectors, branches }
}

/** Items in reading order: rows from top to bottom, then left to right within a row. */
export function readingOrder(nodes: CanvasNode[]): CanvasNode[] {
  const byTop = [...nodes].sort((left, right) => left.y - right.y || left.x - right.x)
  const rows: CanvasNode[][] = []
  for (const node of byTop) {
    const row = rows[rows.length - 1]
    const rowTop = row?.[0].y ?? 0
    const rowHeight = row ? Math.min(...row.map((item) => item.height)) : 0
    if (row && node.y < rowTop + rowHeight / 2) row.push(node)
    else rows.push([node])
  }
  return rows.flatMap((row) => row.sort((left, right) => left.x - right.x || left.y - right.y))
}

/** Lays the selected items out in a grid of the given column count, keeping their reading order. */
export function calculateGridLayout(board: BoardDocument, ids: Iterable<ID>, options: GridLayoutOptions): Map<ID, SizedPatch> {
  const nodes = readingOrder([...new Set(ids)].map((id) => board.nodes[id])
    .filter((node): node is CanvasNode => isTreeItem(node) && !node.locked && !node.parent_node_id))
  const out = new Map<ID, SizedPatch>()
  if (nodes.length < 2) return out
  const columns = Math.max(1, Math.min(nodes.length, Math.round(options.columns) || 1))
  const gap = Math.max(0, Number.isFinite(options.gap) ? Number(options.gap) : GRID_DEFAULT_GAP)
  const rows = Math.ceil(nodes.length / columns)
  const maxWidth = Math.max(...nodes.map((node) => node.width))
  const maxHeight = Math.max(...nodes.map((node) => node.height))
  const columnWidths = Array.from({ length: columns }, (_, column) => options.equalSize
    ? maxWidth
    : Math.max(...nodes.filter((_, index) => index % columns === column).map((node) => node.width)))
  const rowHeights = Array.from({ length: rows }, (_, row) => options.equalSize
    ? maxHeight
    : Math.max(...nodes.slice(row * columns, (row + 1) * columns).map((node) => node.height)))
  const startX = Math.min(...nodes.map((node) => node.x))
  const startY = Math.min(...nodes.map((node) => node.y))
  nodes.forEach((node, index) => {
    const column = index % columns
    const row = Math.floor(index / columns)
    const x = startX + columnWidths.slice(0, column).reduce((sum, width) => sum + width + gap, 0)
    const y = startY + rowHeights.slice(0, row).reduce((sum, height) => sum + height + gap, 0)
    out.set(node.id, { x, y, ...(options.equalSize ? { width: maxWidth, height: maxHeight } : {}) })
  })
  return out
}

/** Where a new child of `parentId` goes: right of its last child, or centred below it. */
export function childPlacement(board: BoardDocument, parentId: ID): PositionPatch {
  const parent = board.nodes[parentId]
  const kids = (treeEdges(board).children.get(parentId) || []).map((id) => board.nodes[id]).filter(isTreeItem)
  if (!kids.length) return { x: parent.x, y: parent.y + parent.height + TREE_LEVEL_GAP }
  const last = kids.reduce((right, node) => node.x + node.width > right.x + right.width ? node : right)
  return { x: last.x + last.width + TREE_SIBLING_GAP, y: last.y }
}

/** Where a new sibling of `nodeId` goes: just to its right, on the same row. */
export function siblingPlacement(board: BoardDocument, nodeId: ID): PositionPatch {
  const node = board.nodes[nodeId]
  return { x: node.x + node.width + TREE_SIBLING_GAP, y: node.y }
}

/** A card copied from `template` with empty text, ready to be typed into. */
export function treeItemFrom(template: CanvasNode, id: ID, position: PositionPatch, sortOrder: number): CanvasNode {
  const label: CanvasNode['label'] = { ...template.label, text: '' }
  delete label.subtitle
  const payload = { ...template.payload }
  delete payload.contentLinks
  delete payload.linkDisplay
  delete payload.presentationStatus
  return {
    ...structuredClone(template),
    id,
    model_object_id: null,
    source_model_object_id: null,
    x: Math.round(position.x),
    y: Math.round(position.y),
    label,
    payload,
    parent_node_id: template.parent_node_id,
    locked: false,
    hidden: false,
    sort_order: sortOrder,
    revision: 0,
    node_semantics: 'canvas_annotation',
  }
}

/** An elbow connector from the bottom of `parent` to the top of `child`. */
export function treeConnector(boardId: ID, id: ID, parentId: ID, childId: ID, sortOrder: number, stroke = '#3a4260'): CanvasEdge {
  return {
    id,
    board_id: boardId,
    source_node_id: parentId,
    target_node_id: childId,
    source: { port: 'bottom' },
    target: { port: 'top' },
    waypoints: [],
    routing: 'smoothstep',
    style: { stroke, strokeWidth: 2, treeBranch: true },
    label: '',
    directed: false,
    rewirable: true,
    sort_order: sortOrder,
    revision: 0,
  }
}

/** Plain cards, circles and text can grow a tree; managed items (BPMN, databases, timelines, org charts) cannot. */
export function canGrowTree(node: CanvasNode): boolean {
  return ['rect', 'circle', 'text', 'icon'].includes(node.node_type)
    && !node.locked
    && !node.model_object_id
    && isGenericCanvasItem(node)
    && !isVisualGroup(node)
}

export interface LinkedItemRef { id: ID; name: string }

/** The item a card stands for, if it was added from the model explorer. */
export function linkedItemId(node: Pick<CanvasNode, 'payload'>): ID | null {
  return typeof node.payload.linkedItemId === 'string' ? node.payload.linkedItemId : null
}

/**
 * The look for new cards under `parent`: its first existing child if it has one,
 * otherwise a slimmer version of the parent itself.
 */
export function childTemplate(board: BoardDocument, parentId: ID): CanvasNode {
  const parent = board.nodes[parentId]
  const firstChild = (treeEdges(board, true).children.get(parentId) || []).map((id) => board.nodes[id]).find(isTreeItem)
  if (firstChild) return firstChild
  return {
    ...parent,
    width: Math.max(200, parent.width - TREE_STACK_INDENT),
    height: 52,
    label: { ...parent.label, fontSize: 14, fontWeight: 'normal', textAlign: 'left', verticalAlign: 'middle' },
  }
}

/** A child card standing for a model-explorer item: the item's name as its title, linked back to the item. */
export function linkedItemCard(template: CanvasNode, item: LinkedItemRef, id: ID, position: PositionPatch, sortOrder: number): CanvasNode {
  const node = treeItemFrom(template, id, position, sortOrder)
  node.label = { ...node.label, text: item.name }
  node.payload = { ...node.payload, linkedItemId: item.id, linkedItemName: item.name }
  return node
}
