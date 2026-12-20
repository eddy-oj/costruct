import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../types'
import { hierarchyOrderPair } from '../hierarchyOrder'
import { isCanvasEdgeHidden } from '../layers'
import { isHierarchyEdge } from '../relationships'
import { createCanvasStore } from './store'

const item = (id: string, extra: Partial<CanvasNode> = {}): CanvasNode => ({
  id,
  model_object_id: `model-${id}`,
  board_id: 'board',
  node_type: 'icon',
  x: 100,
  y: 100,
  width: 120,
  height: 80,
  style: {},
  label: { text: id },
  layer_index: 0,
  lift: 0,
  parent_node_id: null,
  locked: false,
  hidden: false,
  payload: { modelObjectReference: true },
  sort_order: 0,
  revision: 0,
  ...extra,
})

const board = (...nodes: CanvasNode[]): BoardDocument => ({
  id: 'board',
  name: 'Board',
  revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'ground', name: 'Ground' }],
  nodes: Object.fromEntries(nodes.map((node) => [node.id, node])),
  edges: {},
  order: nodes.map((node) => node.id),
})

const legacyHierarchyEdge = (id: string, parentId: string, childId: string): CanvasEdge => ({
  id,
  board_id: 'board',
  source_node_id: parentId,
  target_node_id: childId,
  source: {},
  target: {},
  waypoints: [],
  routing: 'smoothstep',
  style: { hierarchyRelationship: true },
  label: 'Contains',
  directed: true,
  rewirable: true,
  sort_order: 0,
  revision: 0,
})

describe('automatic canvas item hierarchy', () => {
  it('creates parentage without a redundant Contains edge as one undoable action', () => {
    const parent = item('parent', { x: 200, y: 180, width: 100, height: 70 })
    const child = item('child', { x: 170, y: 165, width: 140, height: 90 })
    const store = createCanvasStore(board(parent, child))

    const created = store.actions.makeCanvasItemChild(child.id, parent.id)

    expect(created).toBe(true)
    expect(store.doc.board.nodes.child.parent_node_id).toBe(parent.id)
    expect(Object.values(store.doc.board.edges).filter(isHierarchyEdge)).toHaveLength(0)
    expect(store.doc.board.nodes.parent.x).toBeLessThanOrEqual(child.x - 24)
    expect(store.doc.board.nodes.parent.y).toBeLessThanOrEqual(child.y - 58)

    store.actions.undo()
    expect(store.doc.board.nodes.child.parent_node_id).toBeNull()
    expect(Object.values(store.doc.board.edges)).toHaveLength(0)
  })

  it('makes multiple semantic items children as one undoable action', () => {
    const parent = item('parent', { x: 300, y: 180 })
    const first = item('first', { x: 80, y: 80 })
    const second = item('second', { x: 520, y: 80 })
    const store = createCanvasStore(board(parent, first, second))

    expect(store.actions.makeCanvasItemsChildren(['first', 'second'], 'parent')).toBe(true)
    expect(store.doc.board.nodes.first).toMatchObject({ parent_node_id: 'parent', x: 80, y: 80 })
    expect(store.doc.board.nodes.second).toMatchObject({ parent_node_id: 'parent', x: 520, y: 80 })
    expect([...store.$selection.get().nodes]).toEqual(['first', 'second'])

    store.actions.undo()
    expect(store.doc.board.nodes.first.parent_node_id).toBeNull()
    expect(store.doc.board.nodes.second.parent_node_id).toBeNull()
    expect(store.actions.canUndo()).toBe(false)
  })

  it('reparents without another confirmation and removes a legacy hierarchy edge', () => {
    const store = createCanvasStore(board(item('first'), item('second', { x: 400 }), item('child', { x: 250 })))
    expect(store.actions.makeCanvasItemChild('child', 'first')).toBe(true)
    store.actions.createEdge(legacyHierarchyEdge('legacy-contains', 'first', 'child'))
    const reparented = store.actions.makeCanvasItemChild('child', 'second', { x: 430, y: 140 })

    expect(reparented).toBe(true)
    expect(store.doc.board.nodes.child.parent_node_id).toBe('second')
    expect(store.doc.board.nodes.child).toMatchObject({ x: 430, y: 140 })
    expect(store.doc.board.edges['legacy-contains']).toBeUndefined()
    expect(Object.values(store.doc.board.edges).filter(isHierarchyEdge)).toHaveLength(0)
  })

  it('rejects cycles without changing the valid hierarchy', () => {
    const store = createCanvasStore(board(item('parent'), item('child')))
    store.actions.makeCanvasItemChild('child', 'parent')
    const snapshot = structuredClone(store.doc.board)

    expect(store.actions.makeCanvasItemChild('parent', 'child')).toBe(false)
    expect(store.doc.board).toEqual(snapshot)
  })

  it('removes a legacy hierarchy edge without detaching the child', () => {
    const parent = item('parent', { lift: 12, payload: { modelObjectReference: true, hierarchyContainer: true } })
    const child = item('child', { lift: -5, parent_node_id: parent.id })
    const cover = item('cover', { lift: 20 })
    const value = board(parent, child, cover)
    const edge = legacyHierarchyEdge('legacy-contains', parent.id, child.id)
    value.edges[edge.id] = edge
    value.order.push(edge.id)
    const store = createCanvasStore(value)

    expect(isCanvasEdgeHidden(store.doc.board, edge)).toBe(true)
    expect(store.doc.board.nodes.child.parent_node_id).toBe(parent.id)

    store.actions.setSelection(['child'])
    expect(store.actions.ungroupSelection()).toBe(true)
    expect(store.doc.board.nodes.child.parent_node_id).toBeNull()
    expect(store.doc.board.nodes.child).toMatchObject({ layer_index: 0, lift: 21 })
    expect(Object.values(store.doc.board.edges).filter(isHierarchyEdge)).toHaveLength(0)

    store.actions.undo()
    expect(store.doc.board.nodes.child).toMatchObject({ parent_node_id: parent.id, lift: -5 })
  })

})

describe('hierarchy-safe stacking', () => {
  it('moves one step among siblings without changing another hierarchy scope', () => {
    const parent = item('parent')
    const first = item('first', { parent_node_id: parent.id, lift: 0 })
    const second = item('second', { parent_node_id: parent.id, lift: 1 })
    const third = item('third', { parent_node_id: parent.id, lift: 2 })
    const root = item('root', { x: 500, lift: 20 })
    const store = createCanvasStore(board(parent, first, second, third, root))
    store.actions.setSelection(['second'])

    store.actions.moveSelectionOrder('backward')

    expect(store.doc.board.nodes.second.lift).toBe(0)
    expect(store.doc.board.nodes.first.lift).toBe(1)
    expect(store.doc.board.nodes.third.lift).toBe(2)
    expect(store.doc.board.nodes.root.lift).toBe(20)
  })

  it('always orders an ancestor behind its descendant regardless of lift', () => {
    const parent = item('parent', { lift: 99 })
    const child = item('child', { parent_node_id: parent.id, lift: -99 })
    const value = board(parent, child)

    expect(hierarchyOrderPair(value, parent, child).ancestorOrder).toBe(-1)
    expect(hierarchyOrderPair(value, child, parent).ancestorOrder).toBe(1)
  })

  it('orders separate parent subtrees as units', () => {
    const left = item('left', { lift: 0 })
    const leftChild = item('left-child', { parent_node_id: left.id, lift: 50 })
    const right = item('right', { lift: 1 })
    const rightChild = item('right-child', { parent_node_id: right.id, lift: -50 })
    const value = board(left, leftChild, right, rightChild)
    const pair = hierarchyOrderPair(value, leftChild, rightChild)

    expect(pair.ancestorOrder).toBe(0)
    expect(pair.leftBranch.id).toBe(left.id)
    expect(pair.rightBranch.id).toBe(right.id)
  })
})
