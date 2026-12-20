import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import { canvasNodeSemantics, isModelObjectPlacement, isSemanticCanvasItem } from './relationships'

const node = (model_object_id: string | null, payload: Record<string, unknown>): CanvasNode => ({
  id: 'node', board_id: 'board', node_type: 'icon', model_object_id,
  x: 0, y: 0, width: 120, height: 80, style: {}, label: { text: 'Provider Hypervisor' },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload, sort_order: 0, revision: 0,
})

describe('canvas node semantics', () => {
  it('does not treat a stock node with model identity as a placement', () => {
    const hybrid = node('model', { canvasStockItem: true })
    expect(canvasNodeSemantics(hybrid)).toBe('invalid_hybrid')
    expect(isModelObjectPlacement(hybrid)).toBe(false)
    expect(isSemanticCanvasItem(hybrid)).toBe(false)
  })

  it('keeps annotations and reusable placements mutually exclusive', () => {
    expect(canvasNodeSemantics(node(null, { canvasStockItem: true }))).toBe('canvas_annotation')
    expect(canvasNodeSemantics(node('model', { modelObjectReference: true, modelObjectType: 'item' }))).toBe('model_object_placement')
  })
})
