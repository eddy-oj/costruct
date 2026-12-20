import { describe, expect, it } from 'vitest'
import {
  NODE_FOUR_CORNER_RESIZE_MIN_HEIGHT_PX,
  NODE_FOUR_CORNER_RESIZE_MIN_WIDTH_PX,
  nodeResizeHandleCorners,
  resizedNodeBounds,
} from './nodeResizeHandles'

describe('canvas node resize handles', () => {
  it('shows all corners only when the selected node is large enough on screen', () => {
    expect(nodeResizeHandleCorners(
      NODE_FOUR_CORNER_RESIZE_MIN_WIDTH_PX,
      NODE_FOUR_CORNER_RESIZE_MIN_HEIGHT_PX,
    )).toEqual(['top-left', 'top-right', 'bottom-left', 'bottom-right'])
    expect(nodeResizeHandleCorners(NODE_FOUR_CORNER_RESIZE_MIN_WIDTH_PX - 1, 200)).toEqual(['bottom-right'])
    expect(nodeResizeHandleCorners(300, 200, false)).toEqual(['bottom-right'])
  })

  it('keeps the opposite corner fixed while resizing from any corner', () => {
    expect(resizedNodeBounds({ x: 100, y: 80, width: 300, height: 200, deltaX: 40, deltaY: 30, corner: 'bottom-right' }))
      .toEqual({ x: 100, y: 80, width: 340, height: 230 })
    expect(resizedNodeBounds({ x: 100, y: 80, width: 300, height: 200, deltaX: 40, deltaY: 30, corner: 'top-left' }))
      .toEqual({ x: 140, y: 110, width: 260, height: 170 })
    expect(resizedNodeBounds({ x: 100, y: 80, width: 300, height: 200, deltaX: -500, deltaY: 500, corner: 'top-right' }))
      .toEqual({ x: 100, y: 252, width: 40, height: 28 })
  })
})
