import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../types'
import { canvasEdgeLayer } from '../layers'
import { createCanvasStore } from './store'

const node = (id: string, layer_index: number, parent_node_id: string | null = null): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 120, height: 70,
  style: {}, label: { text: id }, layer_index, lift: 0, parent_node_id, locked: false,
  hidden: false, payload: {}, sort_order: 0, revision: 0,
})

const edge = (id: string, layerIndex: number, source_node_id: string | null = null): CanvasEdge => ({
  id, board_id: 'board', source_node_id, target_node_id: null,
  source: source_node_id ? {} : { x: 0, y: 0 }, target: { x: 100, y: 100 }, waypoints: [], routing: 'straight',
  style: { layerIndex }, label: '', directed: false, rewirable: true, sort_order: 0, revision: 0,
})

const board = (): BoardDocument => ({
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [
    { id: 'ground', name: 'Ground' },
    { id: 'middle', name: 'Architecture' },
    { id: 'top', name: 'Delivery' },
  ],
  nodes: {
    parent: node('parent', 0),
    child: node('child', 0, 'parent'),
    top: node('top', 2),
  },
  edges: {
    free: edge('free', 2),
    connected: edge('connected', 0, 'top'),
  },
  order: ['parent', 'child', 'top', 'free', 'connected'],
})

describe('canvas store named layers', () => {
  it('starts on the visible shared default and changes the default without changing current focus', () => {
    const value = board()
    value.layers[1].isDefault = true
    const store = createCanvasStore(value)

    expect(store.$activeLayer.get()).toBe(1)

    store.actions.setDefaultLayer(2)

    expect(store.$activeLayer.get()).toBe(1)
    expect(store.doc.board.layers.map((layer) => Boolean(layer.isDefault))).toEqual([false, false, true])
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.layers[1].isDefault).toBe(true)
  })

  it('falls back to the first visible layer when the shared default is hidden', () => {
    const value = board()
    value.layers[0].hidden = true
    value.layers[0].isDefault = true

    expect(createCanvasStore(value).$activeLayer.get()).toBe(1)
  })

  it('preserves the active named layer during reconciliation and the default through reorder and deletion', () => {
    const value = board()
    value.layers[1].isDefault = true
    const store = createCanvasStore(value)
    store.actions.setActiveLayer(2)
    const reordered = board()
    reordered.layers = [reordered.layers[2], reordered.layers[0], { ...reordered.layers[1], isDefault: true }]

    store.actions.loadBoard(reordered)

    expect(store.doc.board.layers[store.$activeLayer.get()].id).toBe('top')
    expect(store.$activeLayer.get()).toBe(0)
    store.actions.reorderLayer(2, 1)
    expect(store.doc.board.layers[1]).toMatchObject({ id: 'middle', isDefault: true })
    store.actions.deleteLayer(1)
    expect(store.doc.board.layers[0].isDefault).toBe(true)
  })

  it('adds, renames, colors, activates, and assigns a selected hierarchy', () => {
    const store = createCanvasStore(board())
    store.actions.setSelection(['parent'])
    store.actions.assignSelectionToLayer(1)

    expect(store.doc.board.nodes.parent.layer_index).toBe(1)
    expect(store.doc.board.nodes.child.layer_index).toBe(1)
    expect(store.$activeLayer.get()).toBe(1)

    const added = store.actions.addLayer('Controls')
    store.actions.renameLayer(added, 'Governance')
    store.actions.setLayerColor(added, '#fb7185')

    expect(added).toBe(3)
    expect(store.doc.board.layers[added]).toMatchObject({ name: 'Governance', color: '#fb7185' })
    expect(store.$activeLayer.get()).toBe(added)
  })

  it('assigns a selected connected edge without moving its endpoint nodes', () => {
    const store = createCanvasStore(board())
    store.actions.setSelection([], ['connected'])
    store.actions.assignSelectionToLayer(1)

    expect(store.doc.board.nodes.top.layer_index).toBe(2)
    expect(store.doc.board.edges.connected.style.layerOverride).toBe(1)
    expect(canvasEdgeLayer(store.doc.board, store.doc.board.edges.connected)).toBe(1)
    expect(store.$activeLayer.get()).toBe(1)
  })

  it('reorders the named stack while preserving every item and the active layer assignment', () => {
    const store = createCanvasStore(board())
    store.actions.setActiveLayer(1)
    store.actions.reorderLayer(0, 2)

    expect(store.doc.board.layers.map((layer) => layer.name)).toEqual(['Architecture', 'Delivery', 'Ground'])
    expect(store.doc.board.nodes.parent.layer_index).toBe(2)
    expect(store.doc.board.nodes.child.layer_index).toBe(2)
    expect(store.doc.board.nodes.top.layer_index).toBe(1)
    expect(store.doc.board.edges.free.style.layerIndex).toBe(1)
    expect(canvasEdgeLayer(store.doc.board, store.doc.board.edges.connected)).toBe(1)
    expect(store.$activeLayer.get()).toBe(0)
  })

  it('hides and solos layers while pruning selections and keeping an active visible layer', () => {
    const store = createCanvasStore(board())
    store.actions.setActiveLayer(2)
    store.actions.setSelection(['top'], ['free'])
    store.actions.setLayerHidden(2, true)

    expect(store.doc.board.layers[2].hidden).toBe(true)
    expect(store.$activeLayer.get()).toBe(0)
    expect(store.$selection.get().nodes.size).toBe(0)
    expect(store.$selection.get().edges.size).toBe(0)

    store.actions.soloLayer(1)
    expect(store.doc.board.layers.map((layer) => Boolean(layer.hidden))).toEqual([true, false, true])
    expect(store.$activeLayer.get()).toBe(1)
    store.actions.soloLayer(1)
    expect(store.doc.board.layers.map((layer) => Boolean(layer.hidden))).toEqual([false, false, false])
  })

  it('clears canvas and timeline selections when the active named layer changes', () => {
    const store = createCanvasStore(board())
    store.actions.setSelection(['parent'])
    store.actions.setTimelineTaskSelection(['timeline-row'], 'timeline-row')

    store.actions.setActiveLayer(1)

    expect(store.$selection.get()).toEqual({ nodes: new Set(), edges: new Set() })
    expect(store.$timelineTaskSelections.get()).toEqual(new Set())
    expect(store.$timelineTaskSelection.get()).toBeNull()
  })

  it('drops surviving content and free connectors down when deleting a layer', () => {
    const store = createCanvasStore(board())
    store.actions.deleteLayer(1, 'drop')

    expect(store.doc.board.layers.map((layer) => layer.name)).toEqual(['Ground', 'Delivery'])
    expect(store.doc.board.nodes.top.layer_index).toBe(1)
    expect(store.doc.board.edges.free.style.layerIndex).toBe(1)
  })

  it('keeps front/back ordering within the selected sibling scope', () => {
    const value = board()
    value.nodes.sibling = node('sibling', 0, 'parent')
    value.nodes.sibling.lift = 1
    value.order.splice(2, 0, 'sibling')
    const store = createCanvasStore(value)
    store.actions.setSelection(['child'])

    store.actions.moveSelectionOrder('front')
    expect(store.doc.board.nodes.child.lift).toBe(1)
    expect(store.doc.board.nodes.sibling.lift).toBe(0)
    expect(store.doc.board.nodes.top.lift).toBe(0)

    store.actions.moveSelectionOrder('back')
    expect(store.doc.board.nodes.child.lift).toBe(-1)
    expect(store.doc.board.nodes.sibling.lift).toBe(0)
  })

  it('reorders selected edges within their canvas layer', () => {
    const value = board()
    value.edges.free.sort_order = 3
    value.edges.connected.sort_order = 4
    value.edges.other = edge('other', 2)
    value.edges.other.sort_order = 5
    value.order.push('other')
    const store = createCanvasStore(value)
    store.actions.setSelection([], ['free'])

    store.actions.moveSelectionOrder('front')

    expect(store.doc.board.order.filter((id) => Boolean(store.doc.board.edges[id]))).toEqual(['connected', 'other', 'free'])
    expect(store.doc.board.edges.free.sort_order).toBe(2)
    expect(store.doc.board.edges.free.revision).toBe(1)

    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.order.filter((id) => Boolean(store.doc.board.edges[id]))).toEqual(['free', 'connected', 'other'])
  })

  it('purges layer content, descendants, and their connectors', () => {
    const value = board()
    value.nodes.parent.layer_index = 1
    value.nodes.child.layer_index = 2
    value.edges.connected.source_node_id = 'parent'
    const store = createCanvasStore(value)

    store.actions.deleteLayer(1, 'purge')

    expect(store.doc.board.nodes.parent).toBeUndefined()
    expect(store.doc.board.nodes.child).toBeUndefined()
    expect(store.doc.board.edges.connected).toBeUndefined()
    expect(store.doc.board.order).not.toContain('parent')
  })
})
