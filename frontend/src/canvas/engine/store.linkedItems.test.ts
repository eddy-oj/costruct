import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../../types'
import { createCanvasStore } from './store'

const card = (id: string, x: number, y: number, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x, y, width: 240, height: 80,
  style: { fill: '#121621', stroke: '#2b3144' }, label: { text: id, fontWeight: 'bold' },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})
const board = (nodes: CanvasNode[]): BoardDocument => ({
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: {}, order: nodes.map((item) => item.id),
})

describe('cards linked to model-explorer items', () => {
  it('adds one linked card per item under the parent, skips items already there, and undoes in one step', () => {
    const store = createCanvasStore(board([card('area', 0, 0)]))
    const created = store.actions.addLinkedTreeChildren('area', [{ id: 'svc-1', name: 'Invoice capture' }, { id: 'svc-2', name: 'Supplier payments' }])
    expect(created).toHaveLength(2)
    const nodes = created.map((id) => store.doc.board.nodes[id])
    expect(nodes.map((node) => node.label.text)).toEqual(['Invoice capture', 'Supplier payments'])
    expect(nodes.map((node) => node.payload.linkedItemId)).toEqual(['svc-1', 'svc-2'])
    const edges = Object.values(store.doc.board.edges)
    expect(edges.every((edge) => edge.source_node_id === 'area' && edge.style.treeBranch === true)).toBe(true)
    expect(store.actions.addLinkedTreeChildren('area', [{ id: 'svc-1', name: 'Invoice capture' }])).toEqual([])
    store.actions.undo()
    expect(Object.keys(store.doc.board.nodes)).toEqual(['area'])
    expect(Object.keys(store.doc.board.edges)).toHaveLength(0)
  })

  it('updates titles from item names unless someone renamed the card, and marks deleted items', () => {
    const store = createCanvasStore(board([card('area', 0, 0)]))
    const [kept, renamed, gone] = store.actions.addLinkedTreeChildren('area', [
      { id: 'a', name: 'Old A' }, { id: 'b', name: 'Old B' }, { id: 'c', name: 'Old C' },
    ])
    store.actions.updateNode(renamed, { label: { ...store.doc.board.nodes[renamed].label, text: 'My own title' } })
    const changed = store.actions.refreshLinkedItemNames(new Map([['a', 'New A'], ['b', 'New B'], ['c', null]]))
    expect(changed).toBe(3)
    const nodes = store.doc.board.nodes
    expect(nodes[kept].label.text).toBe('New A')
    expect(nodes[renamed].label.text).toBe('My own title')
    expect(nodes[renamed].payload.linkedItemName).toBe('New B')
    expect(nodes[gone].payload.linkedItemMissing).toBe(true)
    expect(store.actions.refreshLinkedItemNames(new Map([['a', 'New A'], ['b', 'New B'], ['c', null]]))).toBe(0)
  })
})
