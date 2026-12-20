import type { BoardDocument, CanvasNode, ID } from '../types'
import { calculateTreeArrangement, treeEdges, treeRoot, type PositionPatch } from './treeLayout'

/**
 * Folding branches of hand-built trees.
 * A viewer's own folds win; otherwise a card's saved "starts folded" default applies.
 * Folding never changes the saved board: hidden cards are skipped and the visible part
 * of an affected tree is laid out again for display only.
 */

export type TreeFolds = Readonly<Record<ID, boolean>>

export interface FoldBadge { count: number; folded: boolean }

export interface FoldPresentation {
  hidden: ReadonlySet<ID>
  badges: ReadonlyMap<ID, FoldBadge>
  positions: ReadonlyMap<ID, PositionPatch>
}

export const EMPTY_FOLD_PRESENTATION: FoldPresentation = { hidden: new Set(), badges: new Map(), positions: new Map() }

export function nodeStartsFolded(node: Pick<CanvasNode, 'payload'>): boolean {
  return node.payload.treeStartsFolded === true
}

export function nodeClickToFold(node: Pick<CanvasNode, 'payload'>): boolean {
  return node.payload.treeClickToFold !== false
}

/**
 * Whether a click on this card folds it. A saved choice wins; otherwise every card
 * except the top of its tree folds on click, so selecting the top card never hides the whole tree.
 */
export function clickFoldsCard(board: BoardDocument, node: Pick<CanvasNode, 'id' | 'payload'>): boolean {
  if (typeof node.payload.treeClickToFold === 'boolean') return node.payload.treeClickToFold
  return Boolean(treeEdges(board, true).parents.get(node.id)?.length)
}

export function isTreeNodeFolded(node: Pick<CanvasNode, 'id' | 'payload'>, folds: TreeFolds): boolean {
  return Object.prototype.hasOwnProperty.call(folds, node.id) ? folds[node.id] === true : nodeStartsFolded(node)
}

/** Direct children of each card that has any, following tree-branch connectors only. */
export function treeChildCounts(board: BoardDocument): Map<ID, number> {
  const { children } = treeEdges(board, true)
  return new Map([...children].map(([id, list]) => [id, new Set(list).size]))
}

/** Every card below `id`, following connectors downwards. Loops stop at the first repeat. */
export function treeDescendants(board: BoardDocument, id: ID, children = treeEdges(board, true).children): Set<ID> {
  const out = new Set<ID>()
  const queue = [...(children.get(id) || [])]
  while (queue.length) {
    const next = queue.shift()!
    if (out.has(next) || next === id) continue
    out.add(next)
    queue.push(...(children.get(next) || []))
  }
  return out
}

/** What a viewer sees: which cards are hidden, the count badges, and display-only positions. */
export function calculateFoldPresentation(board: BoardDocument, folds: TreeFolds): FoldPresentation {
  const { children } = treeEdges(board, true)
  if (!children.size) return EMPTY_FOLD_PRESENTATION
  const hidden = new Set<ID>()
  const badges = new Map<ID, FoldBadge>()
  const foldedRoots = new Set<ID>()
  for (const [id, list] of children) {
    const node = board.nodes[id]
    if (!node) continue
    const folded = isTreeNodeFolded(node, folds)
    badges.set(id, { count: new Set(list).size, folded })
    if (!folded) continue
    for (const descendant of treeDescendants(board, id, children)) hidden.add(descendant)
  }
  for (const id of hidden) badges.delete(id)
  if (!hidden.size) return { hidden, badges, positions: new Map() }
  for (const [id, badge] of badges) if (badge.folded) foldedRoots.add(treeRoot(board, id))

  const visible: BoardDocument = {
    ...board,
    nodes: Object.fromEntries(Object.entries(board.nodes).filter(([id]) => !hidden.has(id))),
    edges: Object.fromEntries(Object.entries(board.edges).filter(([, edge]) => (
      !(edge.source_node_id && hidden.has(edge.source_node_id)) && !(edge.target_node_id && hidden.has(edge.target_node_id))
    ))),
  }
  const positions = calculateTreeArrangement(visible, foldedRoots, { stackLeaves: true }).nodes
  return { hidden, badges, positions }
}

/** The folds after the viewer clicks a card: flip its current state. */
export function toggledFolds(node: Pick<CanvasNode, 'id' | 'payload'>, folds: TreeFolds): Record<ID, boolean> {
  return { ...folds, [node.id]: !isTreeNodeFolded(node, folds) }
}

/** Fold or unfold a card and everything below it. */
export function foldsForBranch(board: BoardDocument, id: ID, folded: boolean, folds: TreeFolds): Record<ID, boolean> {
  const { children } = treeEdges(board, true)
  const next: Record<ID, boolean> = { ...folds }
  for (const target of [id, ...treeDescendants(board, id, children)]) if (children.get(target)?.length) next[target] = folded
  return next
}

const storageKey = (boardId: ID) => `canvas.treeFolds.${boardId}`

export function readTreeFolds(boardId: ID): Record<ID, boolean> {
  try {
    const parsed = JSON.parse(localStorage.getItem(storageKey(boardId)) || '{}')
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? Object.fromEntries(Object.entries(parsed).filter(([, value]) => typeof value === 'boolean')) as Record<ID, boolean>
      : {}
  } catch {
    return {}
  }
}

export function writeTreeFolds(boardId: ID, folds: TreeFolds) {
  try {
    if (Object.keys(folds).length) localStorage.setItem(storageKey(boardId), JSON.stringify(folds))
    else localStorage.removeItem(storageKey(boardId))
  } catch { /* storage unavailable: folds last for this visit only */ }
}

export function foldBadgeText(badge: FoldBadge): string {
  return `${badge.count} ${badge.folded ? '▸' : '▾'}`
}
