import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import { boardBoundsForNodes, EMPTY_BOARD_BOUNDS } from './boardBounds'

const node = (id: string, x: number, y: number, width: number, height: number): CanvasNode => ({
  id,
  board_id: 'board',
  node_type: 'rect',
  x,
  y,
  width,
  height,
  style: {},
  label: {},
  layer_index: 0,
  lift: 0,
  parent_node_id: null,
  locked: false,
  hidden: false,
  payload: {},
  sort_order: 0,
  revision: 0,
})

describe('boardBoundsForNodes', () => {
  it('uses a finite default board when no objects have been placed', () => {
    expect(boardBoundsForNodes([])).toEqual(EMPTY_BOARD_BOUNDS)
  })

  it('adds the minimum working margin around a small content extent', () => {
    expect(boardBoundsForNodes([node('one', 100, 200, 300, 100)])).toEqual({
      minX: -420,
      minY: -220,
      maxX: 920,
      maxY: 720,
    })
  })

  it('grows proportionally with large object extents', () => {
    expect(boardBoundsForNodes([
      node('left', -1000, -200, 200, 100),
      node('right', 800, 700, 200, 100),
    ])).toEqual({
      minX: -1900,
      minY: -650,
      maxX: 1900,
      maxY: 1250,
    })
  })

  it('uses rendered geometry so dynamic objects resize the board', () => {
    const item = node('timeline', 40, 60, 500, 200)
    expect(boardBoundsForNodes([item], () => ({ width: 1400, height: 900 }))).toEqual({
      minX: -590,
      minY: -360,
      maxX: 2070,
      maxY: 1380,
    })
  })
})
