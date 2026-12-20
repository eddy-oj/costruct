import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../types'
import { deleteSelectionLabel, objectForContextMenu, objectForDoubleClick, selectableObjectsOnLayer, selectionForObjectClick } from './objectSelection'

const node = (id: string, layer_index = 0, hidden = false): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 100, height: 60,
  style: {}, label: { text: id }, layer_index, lift: 0, parent_node_id: null,
  locked: false, hidden, payload: {}, sort_order: 0, revision: 0,
})

const edge = (id: string, layerIndex = 0): CanvasEdge => ({
  id, board_id: 'board', source_node_id: null, target_node_id: null,
  source: { x: 0, y: 0 }, target: { x: 100, y: 100 }, waypoints: [], routing: 'straight',
  style: { layerIndex }, label: '', directed: false, rewirable: true, sort_order: 0, revision: 0,
})

describe('canvas object selection', () => {
  it('names the exact object or larger selection that will be deleted', () => {
    const process = { ...node('process'), node_type: 'bpmnContainer' as const }
    const pool = { ...node('pool'), node_type: 'bpmnPool' as const }
    const connector = edge('connector')

    expect(deleteSelectionLabel(process, undefined, { nodes: new Set([process.id]), edges: new Set() })).toBe('Delete process')
    expect(deleteSelectionLabel(pool, undefined, { nodes: new Set([pool.id]), edges: new Set() })).toBe('Delete pool…')
    expect(deleteSelectionLabel(undefined, connector, { nodes: new Set(), edges: new Set([connector.id]) })).toBe('Delete connector')
    expect(deleteSelectionLabel(pool, undefined, { nodes: new Set([pool.id, process.id]), edges: new Set() })).toBe('Delete 2 selected objects')
  })

  it('opens the connector menu for a selected edge inside a node', () => {
    const container = node('container')
    const connector = edge('connector')
    const target = objectForContextMenu(container, connector, {
      nodes: new Set(),
      edges: new Set([connector.id]),
    })
    expect(target).toEqual({ kind: 'edge', value: connector })
  })

  it('keeps the node menu as the default for an unselected overlapping edge', () => {
    const container = node('container')
    const connector = edge('connector')
    const target = objectForContextMenu(container, connector, {
      nodes: new Set(),
      edges: new Set(),
    })
    expect(target).toEqual({ kind: 'node', value: container })
  })

  it('opens the connector menu when an edge has no overlapping node', () => {
    const connector = edge('connector')
    const target = objectForContextMenu(undefined, connector, {
      nodes: new Set(),
      edges: new Set(),
    })
    expect(target).toEqual({ kind: 'edge', value: connector })
  })

  it('toggles Ctrl/Command-click targets while preserving the rest of the selection', () => {
    const current = { nodes: new Set(['one']), edges: new Set(['edge']) }
    const added = selectionForObjectClick(current, 'node', 'two', { toggle: true, additive: false })
    expect([...added.nodes]).toEqual(['one', 'two'])
    expect([...added.edges]).toEqual(['edge'])

    const removed = selectionForObjectClick(added, 'node', 'one', { toggle: true, additive: false })
    expect([...removed.nodes]).toEqual(['two'])
    expect([...removed.edges]).toEqual(['edge'])
  })

  it('keeps a multi-selection when an already-selected object is pressed for dragging', () => {
    const current = { nodes: new Set(['one', 'two']), edges: new Set<string>() }
    const next = selectionForObjectClick(current, 'node', 'two', { toggle: false, additive: false })
    expect([...next.nodes]).toEqual(['one', 'two'])
  })

  it('finds every visible object on the active layer for Select All', () => {
    const board: BoardDocument = {
      id: 'board', name: 'Board', revision: 0,
      camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
      layers: [{ id: 'base', name: 'Base' }, { id: 'other', name: 'Other' }],
      nodes: { one: node('one'), hidden: node('hidden', 0, true), other: node('other', 1) },
      edges: { edge: edge('edge'), otherEdge: edge('otherEdge', 1) },
      order: ['one', 'hidden', 'other', 'edge', 'otherEdge'],
    }

    const selected = selectableObjectsOnLayer(board, 0)
    expect([...selected.nodes]).toEqual(['one'])
    expect([...selected.edges]).toEqual(['edge'])
  })

  it('uses visual paint order when a foreground node overlaps a later-created background image', () => {
    const foreground = { ...node('foreground', 1), lift: 2 }
    const background = { ...node('background', 0), node_type: 'image' as const }
    const board: BoardDocument = {
      id: 'board', name: 'Board', revision: 0,
      camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
      layers: [{ id: 'ground', name: 'Ground' }, { id: 'one', name: 'Layer 1' }],
      nodes: { foreground, background }, edges: {}, order: ['foreground', 'background'],
    }
    expect(objectForDoubleClick(board, [background, foreground], [], ['background', 'foreground'])).toEqual({ kind: 'node', value: foreground })
  })

  it('allows a foreground edge to beat a background node', () => {
    const background = { ...node('background'), node_type: 'image' as const }
    const foregroundEdge = edge('foreground-edge', 1)
    const board: BoardDocument = {
      id: 'board', name: 'Board', revision: 0,
      camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
      layers: [{ id: 'ground', name: 'Ground' }, { id: 'one', name: 'Layer 1' }],
      nodes: { background }, edges: { [foregroundEdge.id]: foregroundEdge }, order: ['background', foregroundEdge.id],
    }
    expect(objectForDoubleClick(board, [background], [foregroundEdge], board.order)).toEqual({ kind: 'edge', value: foregroundEdge })
  })
})
