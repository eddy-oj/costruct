import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../../types'
import { createCanvasStore } from './store'
import { TREE_LEVEL_GAP } from '../treeLayout'

const card = (id: string, x: number, y: number, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x, y, width: 200, height: 80,
  style: { fill: '#121621', stroke: '#2b3144' }, label: { text: id, fontWeight: 'bold', subtitle: 'Sub' },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})
const board = (nodes: CanvasNode[]): BoardDocument => ({
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: {}, order: nodes.map((item) => item.id),
})

describe('tree editing', () => {
  it('adds a connected child, selects it, asks for its text, and undoes in one step', () => {
    const store = createCanvasStore(board([card('root', 100, 100)]))
    const childId = store.actions.addTreeChild('root')!
    const child = store.doc.board.nodes[childId]
    expect(child).toMatchObject({ x: 100, y: 100 + 80 + TREE_LEVEL_GAP, width: 200, height: 80, style: { fill: '#121621' } })
    expect(child.label).toEqual({ text: '', fontWeight: 'bold' })
    const edges = Object.values(store.doc.board.edges)
    expect(edges).toHaveLength(1)
    expect(edges[0]).toMatchObject({ source_node_id: 'root', target_node_id: childId, routing: 'smoothstep', source: { port: 'bottom' }, target: { port: 'top' } })
    expect([...store.$selection.get().nodes]).toEqual([childId])
    expect(store.$labelEditRequest.get()).toBe(childId)
    store.actions.undo()
    expect(store.doc.board.nodes[childId]).toBeUndefined()
    expect(Object.keys(store.doc.board.edges)).toHaveLength(0)
  })

  it('adds a sibling under the same parent with a matching connector', () => {
    const store = createCanvasStore(board([card('root', 0, 0)]))
    const first = store.actions.addTreeChild('root')!
    const second = store.actions.addTreeSibling(first)!
    const edges = Object.values(store.doc.board.edges)
    expect(edges.map((edge) => [edge.source_node_id, edge.target_node_id])).toEqual([['root', first], ['root', second]])
    expect(store.doc.board.nodes[second].x).toBeGreaterThan(store.doc.board.nodes[first].x)
  })

  it('tidies a whole tree from any selected card and lists end items under their parent', () => {
    const store = createCanvasStore(board([card('root', 400, 0)]))
    const domain = store.actions.addTreeChild('root')!
    const areaA = store.actions.addTreeChild(domain)!
    const areaB = store.actions.addTreeSibling(areaA)!
    store.actions.setSelection([areaB])
    expect(store.actions.arrangeSelectionAsTree({ stackLeaves: true })).toBe(true)
    const nodes = store.doc.board.nodes
    expect(nodes[areaA].x).toBe(nodes[areaB].x)
    expect(nodes[areaB].y).toBeGreaterThan(nodes[areaA].y)
    expect(nodes.root.x).toBe(400)
    const toArea = Object.values(store.doc.board.edges).find((edge) => edge.target_node_id === areaA)!
    expect(toArea.source.port).toBe('left')
    expect(Object.values(store.doc.board.edges).every((edge) => edge.style.treeBranch === true)).toBe(true)
  })

  it('arranges a selection into an equal-size grid', () => {
    const store = createCanvasStore(board([card('a', 0, 0), card('b', 500, 10, { width: 260 }), card('c', 0, 300)]))
    store.actions.setSelection(['a', 'b', 'c'])
    expect(store.actions.arrangeSelectionAsGrid({ columns: 2, gap: 20, equalSize: true })).toBe(true)
    expect(store.doc.board.nodes.b).toMatchObject({ x: 280, y: 0, width: 260 })
    expect(store.doc.board.nodes.c).toMatchObject({ x: 0, y: 100, width: 260 })
  })
})
