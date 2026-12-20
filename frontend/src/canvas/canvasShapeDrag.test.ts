import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument } from '../types'
import { createCanvasStore } from './engine/store'
import { createCanvasShapeAt, isCanvasPaletteShape } from './canvasShapeDrag'

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'ground', name: 'Ground' }, { id: 'upper', name: 'Upper' }], nodes: {}, edges: {}, order: [],
}

afterEach(() => vi.unstubAllGlobals())

describe('canvas palette shape placement', () => {
  it('accepts only palette shapes', () => {
    expect(isCanvasPaletteShape('rect')).toBe(true)
    expect(isCanvasPaletteShape('circle')).toBe(true)
    expect(isCanvasPaletteShape('text')).toBe(true)
  })

  it('creates transparent text on the active layer', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn(() => 'text-id') })
    const store = createCanvasStore(structuredClone(board))
    store.actions.setActiveLayer(1)
    createCanvasShapeAt(store, 'text', { x: 250, y: 120 })
    const created = Object.values(store.doc.board.nodes).at(-1)!
    expect(created).toMatchObject({ node_type: 'text', layer_index: 1, style: { fillOpacity: 0 }, label: { text: 'Double-click to edit', anchor: 'inside' } })
  })

  it('creates a centred shape using the current palette style and active layer', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn(() => 'shape-id') })
    const store = createCanvasStore(structuredClone(board))
    store.$style.set({ fill: '#123456', fontSize: 17 })
    store.actions.setActiveLayer(1)
    store.actions.setTool('circle')

    createCanvasShapeAt(store, 'circle', { x: 300, y: 240 })

    expect(store.doc.board.nodes['shape-id']).toMatchObject({
      node_type: 'circle', x: 245, y: 185, width: 110, height: 110, layer_index: 1,
      style: { fill: '#123456' }, label: { text: 'New activity', fontSize: 17 },
    })
    expect(store.$selection.get().nodes).toEqual(new Set(['shape-id']))
    expect(store.$tool.get()).toBe('select')
  })
})
