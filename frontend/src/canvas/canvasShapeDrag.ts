import type { CanvasStore } from './engine/store'
import { defaultCanvasTokenSize } from './pedestalVisual'
import { canvasShapeStyle } from './nodeColourDefaults'

export const CANVAS_SHAPE_DRAG_TYPE = 'application/x-canvas-shape'

export type CanvasPaletteShape = 'rect' | 'circle' | 'text'

export function isCanvasPaletteShape(value: string): value is CanvasPaletteShape {
  return value === 'rect' || value === 'circle' || value === 'text'
}

export function createCanvasShapeAt(store: CanvasStore, shape: CanvasPaletteShape, point: { x: number; y: number }) {
  const id = crypto.randomUUID()
  const size = defaultCanvasTokenSize(shape)
  const text = shape === 'text'
  store.actions.createNode({
    id,
    board_id: store.doc.board.id,
    node_type: shape,
    x: point.x - size.width / 2,
    y: point.y - size.height / 2,
    ...size,
    style: canvasShapeStyle(shape, { fill: text ? '#111827' : store.$style.get().fill, fillOpacity: text ? 0 : 1, stroke: '#64748b', textColor: '#e2e8f0' }, store.$nodeColourDefaults.get()),
    label: { text: text ? 'Double-click to edit' : 'New activity', anchor: text ? 'inside' : shape === 'rect' ? 'center' : 'bottom', fontSize: store.$style.get().fontSize },
    layer_index: store.$activeLayer.get(),
    lift: 0,
    parent_node_id: null,
    locked: false,
    hidden: false,
    payload: {},
    sort_order: store.doc.board.order.length,
    revision: 0,
  })
  store.actions.setTool('select')
  return id
}
