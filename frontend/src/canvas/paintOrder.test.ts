import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { edgeNodePaintOrder, nestedEdgePaintOrder } from './paintOrder'

const node = (id: string, parent_node_id: string | null = null, layer_index = 0): CanvasNode => ({
  id, parent_node_id, layer_index, board_id: 'board', node_type: 'rect', x: 0, y: 0,
  width: 100, height: 100, lift: 0, style: {}, label: {}, locked: false, hidden: false,
  payload: {}, sort_order: 0, revision: 0,
})
const edge = (style: CanvasEdge['style'] = {}): CanvasEdge => ({
  id: 'edge', board_id: 'board', source_node_id: 'external', target_node_id: 'child',
  source: {}, target: {}, waypoints: [], routing: 'straight', style, label: '', directed: true,
  rewirable: true, sort_order: 0, revision: 0,
})
const board = (connector = edge()): BoardDocument => ({
  id: 'board', name: 'Board', camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], revision: 0,
  nodes: { parent: node('parent'), child: node('child', 'parent'), external: node('external') },
  edges: { edge: connector }, order: ['edge', 'parent', 'child', 'external'],
})

describe('nested edge paint order', () => {
  it('paints a connector above the parent and below its child endpoint', () => {
    const value = board()
    const result = nestedEdgePaintOrder(value, value.order)
    expect(result).toEqual(['parent', 'edge', 'child', 'external'])
  })

  it('places a direct parent endpoint below the connector without a cycle', () => {
    const value = board({ ...edge(), source_node_id: 'parent' })
    const result = nestedEdgePaintOrder(value, value.order)
    expect(result.filter((id) => ['parent', 'edge', 'child'].includes(id))).toEqual(['parent', 'edge', 'child'])
  })

  it('honours an explicit connector layer instead of applying same-layer nesting', () => {
    const value = board(edge({ layerOverride: 1 }))
    const baseline = ['parent', 'child', 'external', 'edge']
    expect(nestedEdgePaintOrder(value, baseline)).toEqual(baseline)
  })
})

describe('edge and node paint order', () => {
  it('keeps ordinary nodes above connectors', () => {
    expect(edgeNodePaintOrder(node('node'), true)).toBe(-1)
    expect(edgeNodePaintOrder(node('node'), false)).toBe(1)
  })

  it('paints connectors above a node explicitly sent to the back', () => {
    const backdrop = { ...node('backdrop'), lift: -1 }
    expect(edgeNodePaintOrder(backdrop, true)).toBe(1)
    expect(edgeNodePaintOrder(backdrop, false)).toBe(-1)
  })
})
