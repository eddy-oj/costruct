import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import { timelineAutoFitPatch, timelineResizePatch, timelineTableAutoFitPatch, timelineTableResizePatch } from './timelineResize'

const node: CanvasNode = {
  id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 0, y: 0, width: 720, height: 320,
  style: {}, label: {}, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
}

describe('timelineResizePatch', () => {
  it('expands the rendered width from the visible edge', () => {
    expect(timelineResizePatch(node, 'width', 1162, 320, 80, 0)).toEqual({
      width: 1242,
      payload: { ...node.payload, widthMode: 'fixed' },
    })
  })

  it('stores chart height in the timeline payload', () => {
    expect(timelineResizePatch(node, 'height', 1162, 320, 0, 60)).toEqual({
      height: 380,
      payload: { ...node.payload, chartHeight: 380, chartHeightMode: 'fixed' },
    })
  })

  it('resizes both axes from the corner grip', () => {
    expect(timelineResizePatch(node, 'both', 1162, 320, 40, 30)).toEqual({
      width: 1202,
      height: 350,
      payload: { ...node.payload, widthMode: 'fixed', chartHeight: 350, chartHeightMode: 'fixed' },
    })
  })

  it('restores automatic sizing to the measured content bounds', () => {
    expect(timelineAutoFitPatch({ ...node, payload: { ...node.payload, widthMode: 'fixed', chartHeightMode: 'fixed' } }, 1800, 360)).toEqual({
      width: 1800,
      height: 360,
      payload: { ...node.payload, chartHeight: 360, widthMode: 'auto', chartHeightMode: 'auto' },
    })
  })

  it('stores an independently resized table height', () => {
    expect(timelineTableResizePatch(node, 240, -60)).toEqual({
      payload: { ...node.payload, tableHeight: 180, tableHeightMode: 'fixed' },
    })
  })

  it('restores the table to its measured content height', () => {
    expect(timelineTableAutoFitPatch({ ...node, payload: { ...node.payload, tableHeight: 180, tableHeightMode: 'fixed' } }, 420)).toEqual({
      payload: { ...node.payload, tableHeight: 420, tableHeightMode: 'auto' },
    })
  })
})
