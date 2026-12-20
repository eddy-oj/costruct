import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import {
  TREE_LEVEL_GAP, TREE_SIBLING_GAP, TREE_STACK_GAP, TREE_STACK_INDENT,
  calculateGridLayout, calculateTreeArrangement, calculateTreeLayout, childPlacement, readingOrder,
  siblingPlacement, treeConnector, treeItemFrom, treeParent, treeRoot,
} from './treeLayout'

const node = (id: string, x: number, y: number, width = 100, height = 40, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'b', node_type: 'rect', x, y, width, height, style: {}, label: { text: id },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})
const link = (id: string, source: string, target: string): CanvasEdge => treeConnector('b', id, source, target, 0)
const board = (nodes: CanvasNode[], edges: CanvasEdge[] = []): BoardDocument => ({
  id: 'b', name: 'B', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: Object.fromEntries(edges.map((item) => [item.id, item])),
  order: [...nodes.map((item) => item.id), ...edges.map((item) => item.id)],
})

describe('tree structure', () => {
  it('follows connectors from parent to child and up to the top', () => {
    const doc = board([node('root', 0, 0), node('a', 0, 100), node('a1', 0, 200)], [link('e1', 'root', 'a'), link('e2', 'a', 'a1')])
    expect(treeParent(doc, 'a1')).toBe('a')
    expect(treeRoot(doc, 'a1')).toBe('root')
    expect(treeRoot(doc, 'root')).toBe('root')
  })

  it('stops at a loop instead of walking forever', () => {
    const doc = board([node('a', 0, 0), node('b', 0, 100)], [link('e1', 'a', 'b'), link('e2', 'b', 'a')])
    expect(['a', 'b']).toContain(treeRoot(doc, 'a'))
  })
})

describe('tidy tree', () => {
  it('centres spread children under their parent and keeps the top item still', () => {
    const doc = board([node('root', 500, 50), node('a', 0, 400), node('b', 900, 400)], [link('e1', 'root', 'a'), link('e2', 'root', 'b')])
    const layout = calculateTreeLayout(doc, ['a'], { stackLeaves: true })
    expect(layout.has('root')).toBe(false)
    const a = layout.get('a')!
    const b = layout.get('b')!
    expect(a.y).toBe(50 + 40 + TREE_LEVEL_GAP)
    expect(b.x - a.x).toBe(100 + TREE_SIBLING_GAP)
    expect((a.x + b.x + 100) / 2).toBe(500 + 50)
  })

  it('lists end items under a mid-level parent and keeps their order', () => {
    const doc = board([
      node('root', 0, 0, 200), node('domain', 0, 200, 200, 80),
      node('second', 50, 900, 160), node('first', 50, 500, 160),
    ], [link('e1', 'root', 'domain'), link('e2', 'domain', 'second'), link('e3', 'domain', 'first')])
    const { nodes, connectors } = calculateTreeArrangement(doc, ['root'])
    const domain = { ...doc.nodes.domain, ...nodes.get('domain') }
    const first = nodes.get('first')!
    const second = nodes.get('second')!
    expect(first.x).toBe(domain.x + TREE_STACK_INDENT)
    expect(first.y).toBe(domain.y + 80 + TREE_STACK_GAP + 4)
    expect(second.y).toBe(first.y + 40 + TREE_STACK_GAP)
    expect(connectors.get('e2')).toMatchObject({ source: { port: 'left' }, target: { port: 'left' } })
    expect(connectors.has('e1')).toBe(false)
  })

  it('spreads end items sideways when listing is switched off', () => {
    const doc = board([node('root', 0, 0), node('mid', 0, 200), node('x', 0, 400), node('y', 300, 400)], [link('e1', 'root', 'mid'), link('e2', 'mid', 'x'), link('e3', 'mid', 'y')])
    const layout = calculateTreeLayout(doc, ['root'], { stackLeaves: false })
    expect(layout.get('x')!.y).toBe(layout.get('y')!.y)
  })

  it('never moves locked items', () => {
    const doc = board([node('root', 0, 0), node('a', 999, 999, 100, 40, { locked: true })], [link('e1', 'root', 'a')])
    expect(calculateTreeLayout(doc, ['root']).has('a')).toBe(false)
  })
})

describe('grid', () => {
  it('keeps reading order and can make every cell the same size', () => {
    const doc = board([node('c', 300, 0, 120), node('a', 0, 5), node('b', 150, -4, 80, 60), node('d', 0, 200)])
    expect(readingOrder(Object.values(doc.nodes)).map((item) => item.id)).toEqual(['a', 'b', 'c', 'd'])
    const layout = calculateGridLayout(doc, ['a', 'b', 'c', 'd'], { columns: 2, gap: 10, equalSize: true })
    expect(layout.get('a')).toEqual({ x: 0, y: -4, width: 120, height: 60 })
    expect(layout.get('b')).toEqual({ x: 130, y: -4, width: 120, height: 60 })
    expect(layout.get('c')).toEqual({ x: 0, y: 66, width: 120, height: 60 })
  })

  it('uses each column’s widest item when sizes are left alone', () => {
    const doc = board([node('a', 0, 0, 100), node('b', 200, 0, 50), node('c', 0, 100, 140)])
    const layout = calculateGridLayout(doc, ['a', 'b', 'c'], { columns: 2, gap: 20 })
    expect(layout.get('b')!.x).toBe(140 + 20)
    expect(layout.get('a')).not.toHaveProperty('width')
  })
})

describe('adding to a tree', () => {
  it('places a first child below and the next one to the right', () => {
    const doc = board([node('p', 100, 100)])
    expect(childPlacement(doc, 'p')).toEqual({ x: 100, y: 100 + 40 + TREE_LEVEL_GAP })
    const withChild = board([node('p', 100, 100), node('c', 100, 300)], [link('e', 'p', 'c')])
    expect(childPlacement(withChild, 'p')).toEqual({ x: 100 + 100 + TREE_SIBLING_GAP, y: 300 })
    expect(siblingPlacement(withChild, 'c')).toEqual({ x: 232, y: 300 })
  })

  it('copies the look of the template but not its text, links or status', () => {
    const template = node('t', 0, 0, 200, 90, {
      style: { fill: '#121621', borderStyle: 'dashed' },
      label: { text: 'Old', subtitle: 'Old sub', fontWeight: 'bold', fontSize: 20 },
      payload: { contentLinks: [{ id: 'l', label: 'L', kind: 'board', boardId: 'x' }], linkDisplay: 'list', presentationStatus: { label: 'Draft' } },
      model_object_id: 'mo',
    })
    const copy = treeItemFrom(template, 'new', { x: 10.4, y: 20.6 }, 7)
    expect(copy).toMatchObject({ id: 'new', x: 10, y: 21, width: 200, height: 90, sort_order: 7, model_object_id: null, style: { fill: '#121621', borderStyle: 'dashed' } })
    expect(copy.label).toEqual({ text: '', fontWeight: 'bold', fontSize: 20 })
    expect(copy.payload).toEqual({})
  })
})
