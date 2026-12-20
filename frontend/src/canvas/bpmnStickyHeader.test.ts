import { describe, expect, it } from 'vitest'
import {
  BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
  BPMN_LANE_HEADER_BADGE_WIDTH,
  BPMN_LANE_HEADER_DEFAULT_FONT_SIZE,
  BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE,
  BPMN_POOL_HEADER_WIDTH,
  BPMN_STICKY_HEADER_LEFT_INSET,
  bpmnLaneHeaderFontSize,
  bpmnLaneHeaderTextLayout,
  bpmnCollapsedPoolDragHandlePlacement,
  bpmnNodeSupportsStickyPoolStrip,
  bpmnNodeTitleIsStickyPoolStrip,
  bpmnContainerLeftExtensionPlacement,
  bpmnStickyPoolHeaderPlacement,
  bpmnStickyHeaderPlacement,
} from './bpmnStickyHeader'

describe('BPMN sticky lane header placement', () => {
  it('keeps a legacy container pool strip without replacing its top title', () => {
    expect(bpmnNodeSupportsStickyPoolStrip('bpmnContainer')).toBe(true)
    expect(bpmnNodeTitleIsStickyPoolStrip('bpmnContainer')).toBe(false)
    expect(bpmnNodeSupportsStickyPoolStrip('bpmnPool')).toBe(true)
    expect(bpmnNodeTitleIsStickyPoolStrip('bpmnPool')).toBe(true)
  })

  it('starts at the lane edge while that edge remains visible', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: 120, minY: 80, maxX: 900, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
    })).toMatchObject({ left: 128, top: 88, width: 196, height: 64 })
  })

  it('pins beside the tool rail after the lane edge scrolls off screen', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: -640, minY: 80, maxX: 520, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
    })).toMatchObject({ left: 76, top: 88, maxWidth: 444, width: 196, height: 64 })
  })

  it('keeps an attached pool strip immediately before a sticky lane badge', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: -640, minY: 80, maxX: 520, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
      leadingWidth: BPMN_POOL_HEADER_WIDTH,
    })).toMatchObject({ left: 112, top: 88, width: 196, height: 64 })
    expect(bpmnStickyPoolHeaderPlacement({
      bounds: { minX: -640, minY: 80, maxX: 520, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
    })).toEqual({ left: 76, top: 88, width: 36, height: 204 })
  })

  it('places a child lane after its pool and parent-lane headers', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: 120, minY: 80, maxX: 900, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: 150,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leadingWidth: BPMN_POOL_HEADER_WIDTH * 2,
      groupStartX: 92,
    })?.left).toBe(164)
  })

  it('preserves the existing lane badge position while the pool is on canvas', () => {
    const bounds = { minX: 120, minY: 80, maxX: 900, maxY: 300 }
    expect(bpmnStickyHeaderPlacement({
      bounds,
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leadingWidth: BPMN_POOL_HEADER_WIDTH,
    })?.left).toBe(128)
    expect(bpmnStickyPoolHeaderPlacement({ bounds, viewportWidth: 1000, viewportHeight: 700 })?.left).toBe(92)
  })

  it('extends the visible process frame to contain fixed-width pool strips at any canvas scale', () => {
    expect(bpmnContainerLeftExtensionPlacement({
      containerBounds: { minX: 120, minY: 40, maxX: 900, maxY: 560 },
      poolHeaderBounds: [{ minX: 92, minY: 88, maxX: 128, maxY: 300 }],
      viewportWidth: 1000,
      viewportHeight: 700,
    })).toEqual({ left: 92, top: 40, right: 122, bottom: 560 })

    expect(bpmnContainerLeftExtensionPlacement({
      containerBounds: { minX: 55, minY: -40, maxX: 440, maxY: 900 },
      poolHeaderBounds: [{ minX: 27, minY: 10, maxX: 63, maxY: 220 }],
      viewportWidth: 800,
      viewportHeight: 600,
    })).toEqual({ left: 27, top: 0, right: 57, bottom: 600 })
  })

  it('does not draw an extension after the process edge has panned off screen', () => {
    expect(bpmnContainerLeftExtensionPlacement({
      containerBounds: { minX: -140, minY: 40, maxX: 600, maxY: 560 },
      poolHeaderBounds: [{ minX: 76, minY: 88, maxX: 112, maxY: 300 }],
      viewportWidth: 1000,
      viewportHeight: 700,
    })).toBeNull()
  })

  it('hides when the complete lane is outside the viewport', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: -800, minY: 80, maxX: -20, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
    })).toBeNull()
  })

  it('keeps labels readable across camera scales', () => {
    expect(bpmnLaneHeaderFontSize(undefined, 1)).toBe(14)
    expect(bpmnLaneHeaderFontSize(undefined, .4)).toBe(12)
    expect(bpmnLaneHeaderFontSize(20, 1)).toBe(14)
  })

  it('keeps its readable width before becoming sticky at reduced canvas zoom', () => {
    expect(bpmnStickyHeaderPlacement({
      bounds: { minX: 120, minY: 80, maxX: 900, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
    })).toMatchObject({ left: 128, width: 196 })
  })

  it('keeps the same readable width before and after crossing the sticky threshold', () => {
    const before = bpmnStickyHeaderPlacement({
      bounds: { minX: 80, minY: 80, maxX: 900, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
    })
    const after = bpmnStickyHeaderPlacement({
      bounds: { minX: 60, minY: 80, maxX: 880, maxY: 300 },
      viewportWidth: 1000,
      viewportHeight: 700,
      headerWidth: BPMN_LANE_HEADER_BADGE_WIDTH,
      headerHeight: BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
    })
    expect(before?.width).toBe(BPMN_LANE_HEADER_BADGE_WIDTH)
    expect(after?.width).toBe(BPMN_LANE_HEADER_BADGE_WIDTH)
  })

  it('keeps a fixed collapsed-pool handle centred on a thin projected row', () => {
    expect(bpmnCollapsedPoolDragHandlePlacement({
      bounds: { minX: 120, minY: 200, maxX: 900, maxY: 214 },
      viewportWidth: 1000,
      viewportHeight: 700,
    })).toEqual({ left: 128, top: 191, width: BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE, height: BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE })
  })

  it('pins a collapsed-pool handle beside the desktop tool rail', () => {
    expect(bpmnCollapsedPoolDragHandlePlacement({
      bounds: { minX: -240, minY: 200, maxX: 900, maxY: 214 },
      viewportWidth: 1000,
      viewportHeight: 700,
      leftInset: BPMN_STICKY_HEADER_LEFT_INSET,
    })?.left).toBe(BPMN_STICKY_HEADER_LEFT_INSET)
  })

  it('wraps long labels into at most three horizontal lines', () => {
    const layout = bpmnLaneHeaderTextLayout('Client invoice review and approval specialist', 152, 14)
    expect(layout.lineCount).toBeLessThanOrEqual(3)
    expect(layout.text).toContain('\n')
    expect(layout.truncated).toBe(true)
  })
})
