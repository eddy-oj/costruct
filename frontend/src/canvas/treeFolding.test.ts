import { afterEach, describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { TREE_STACK_GAP, TREE_STACK_INDENT, calculateTreeLayout, treeConnector } from './treeLayout'
import {
  calculateFoldPresentation, clickFoldsCard, foldBadgeText, foldsForBranch, isTreeNodeFolded, readTreeFolds, toggledFolds, treeDescendants, writeTreeFolds,
} from './treeFolding'

const card = (id: string, x: number, y: number, payload: Record<string, unknown> = {}): CanvasNode => ({
  id, board_id: 'b', node_type: 'rect', x, y, width: 200, height: 50, style: {}, label: { text: id },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload, sort_order: 0, revision: 0,
})
const link = (source: string, target: string): CanvasEdge => treeConnector('b', `${source}>${target}`, source, target, 0)
const board = (nodes: CanvasNode[], edges: CanvasEdge[]): BoardDocument => ({
  id: 'b', name: 'B', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: Object.fromEntries(nodes.map((n) => [n.id, n])), edges: Object.fromEntries(edges.map((e) => [e.id, e])),
  order: [...nodes.map((n) => n.id), ...edges.map((e) => e.id)],
})

// root → domain → [areaA → [p1, p2], areaB]
const outline = () => {
  const nodes = [card('root', 0, 0), card('domain', 0, 150), card('areaA', 24, 230), card('p1', 48, 300), card('p2', 48, 360), card('areaB', 24, 420)]
  const edges = [link('root', 'domain'), link('domain', 'areaA'), link('domain', 'areaB'), link('areaA', 'p1'), link('areaA', 'p2')]
  return board(nodes, edges)
}

afterEach(() => localStorage.clear())

describe('outline layout below the top row', () => {
  it('lists every level below the top row as an indented outline', () => {
    const doc = outline()
    const layout = calculateTreeLayout(doc, ['root'])
    const pos = (id: string) => ({ ...doc.nodes[id], ...layout.get(id) })
    expect(pos('areaA').x).toBe(pos('domain').x + TREE_STACK_INDENT)
    expect(pos('p1').x).toBe(pos('areaA').x + TREE_STACK_INDENT)
    expect(pos('p2').y).toBe(pos('p1').y + 50 + TREE_STACK_GAP)
    expect(pos('areaB').y).toBe(pos('p2').y + 50 + TREE_STACK_GAP)
  })
})

describe('folding', () => {
  it('uses the viewer’s own fold first, then the card’s saved default', () => {
    const startsFolded = card('a', 0, 0, { treeStartsFolded: true })
    expect(isTreeNodeFolded(startsFolded, {})).toBe(true)
    expect(isTreeNodeFolded(startsFolded, { a: false })).toBe(false)
    expect(isTreeNodeFolded(card('b', 0, 0), {})).toBe(false)
    expect(toggledFolds(startsFolded, {})).toEqual({ a: false })
  })

  it('hides everything under a folded card, counts its children and closes the gap', () => {
    const doc = outline()
    const shown = calculateFoldPresentation(doc, { areaA: true })
    expect([...shown.hidden].sort()).toEqual(['p1', 'p2'])
    expect(shown.badges.get('areaA')).toEqual({ count: 2, folded: true })
    expect(shown.badges.get('domain')).toEqual({ count: 2, folded: false })
    expect(foldBadgeText(shown.badges.get('areaA')!)).toBe('2 ▸')
    const areaAy = shown.positions.get('areaA')?.y ?? doc.nodes.areaA.y
    expect(shown.positions.get('areaB')?.y).toBe(areaAy + 50 + TREE_STACK_GAP)
  })

  it('drops badges for cards that are themselves hidden', () => {
    const shown = calculateFoldPresentation(outline(), { domain: true })
    expect(shown.hidden.has('areaA')).toBe(true)
    expect(shown.badges.has('areaA')).toBe(false)
    expect(shown.badges.get('domain')).toEqual({ count: 2, folded: true })
  })

  it('shows nothing extra when no tree is folded', () => {
    const shown = calculateFoldPresentation(outline(), {})
    expect(shown.hidden.size).toBe(0)
    expect(shown.positions.size).toBe(0)
    expect(shown.badges.size).toBe(3)
  })

  it('folds or unfolds a whole branch', () => {
    const doc = outline()
    expect([...treeDescendants(doc, 'domain')].sort()).toEqual(['areaA', 'areaB', 'p1', 'p2'])
    expect(foldsForBranch(doc, 'domain', true, {})).toEqual({ domain: true, areaA: true })
  })

  it('folds on click below the top card unless the card says otherwise', () => {
    const doc = outline()
    expect(clickFoldsCard(doc, doc.nodes.root)).toBe(false)
    expect(clickFoldsCard(doc, doc.nodes.areaA)).toBe(true)
    expect(clickFoldsCard(doc, { ...doc.nodes.root, payload: { treeClickToFold: true } })).toBe(true)
    expect(clickFoldsCard(doc, { ...doc.nodes.areaA, payload: { treeClickToFold: false } })).toBe(false)
  })

  it('ignores ordinary connectors that were not made as tree branches', () => {
    const plain = { ...link('a', 'b'), style: { stroke: '#334155' } }
    const shown = calculateFoldPresentation(board([card('a', 0, 0), card('b', 0, 100)], [plain]), { a: true })
    expect(shown.badges.size).toBe(0)
    expect(shown.hidden.size).toBe(0)
  })

  it('remembers folds per board on this device', () => {
    writeTreeFolds('board-1', { areaA: true })
    expect(readTreeFolds('board-1')).toEqual({ areaA: true })
    expect(readTreeFolds('board-2')).toEqual({})
    writeTreeFolds('board-1', {})
    expect(localStorage.getItem('canvas.treeFolds.board-1')).toBeNull()
  })
})
