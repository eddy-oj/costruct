import { describe, expect, it } from 'vitest'
import { CanvasWheelInputTracker, clampedWheelScroll, isDiscreteMouseWheel, normalizedWheelZoom, shouldRouteOverlayWheelToCanvas, shouldZoomCanvasWheel, wheelAxisScrollDelta, wheelScrollDelta } from './wheelInput'

describe('canvas wheel input', () => {
  it('recognises two-axis and vertical trackpad scrolling as continuous input for canvas pan', () => {
    expect(isDiscreteMouseWheel({ deltaMode: 0, deltaX: 8, deltaY: 13 })).toBe(false)
    expect(isDiscreteMouseWheel({ deltaMode: 0, deltaY: 8 })).toBe(false)
    expect(isDiscreteMouseWheel({ deltaMode: 0, deltaX: 8, deltaY: 72, wheelDeltaY: -86 })).toBe(false)
    expect(shouldZoomCanvasWheel({ deltaMode: 0, deltaX: 8, deltaY: 13 })).toBe(false)
    expect(shouldZoomCanvasWheel({ deltaMode: 0, deltaY: 8 })).toBe(false)
    expect(shouldZoomCanvasWheel({ deltaMode: 0, deltaY: 2, ctrlKey: true })).toBe(false)
  })

  it('recognises a physical mouse-wheel notch and normalises its zoom', () => {
    expect(isDiscreteMouseWheel({ deltaMode: 0, deltaY: 100, wheelDeltaY: -120 })).toBe(true)
    expect(shouldZoomCanvasWheel({ deltaMode: 0, deltaY: 100, wheelDeltaY: -120 })).toBe(true)
    expect(normalizedWheelZoom({ deltaY: 100, wheelDeltaY: -120 })).toBe(1)
  })

  it.each([
    ['standard', { deltaMode: 0, deltaY: 100, wheelDeltaY: -120 }],
    ['standard without deprecated wheelDelta fields', { deltaMode: 0, deltaY: 100 }],
    ['Chromium/Linux', { deltaMode: 0, deltaY: 53, wheelDeltaY: -53 }],
    ['Chromium/Linux without deprecated wheelDelta fields', { deltaMode: 0, deltaY: 53 }],
    ['non-standard driver', { deltaMode: 0, deltaY: 72, wheelDeltaY: -86 }],
    ['non-standard driver without deprecated wheelDelta fields', { deltaMode: 0, deltaY: 64 }],
    ['non-standard upward notch', { deltaMode: 0, deltaY: -105, wheelDeltaY: 126 }],
    ['minor horizontal noise', { deltaMode: 0, deltaX: .7, deltaY: 53, wheelDeltaY: -53 }],
    ['line mode', { deltaMode: 1, deltaY: 3 }],
  ])('zooms on the first %s physical-wheel event', (_label, event) => {
    expect(new CanvasWheelInputTracker().shouldZoom(event, 1_000)).toBe(true)
  })

  it('keeps each input gesture locked to mouse zoom or trackpad pan', () => {
    const physical = new CanvasWheelInputTracker()
    expect(physical.shouldZoom({ deltaY: 53, wheelDeltaY: -53 }, 1_000)).toBe(true)
    expect(physical.shouldZoom({ deltaY: 6 }, 1_030)).toBe(true)
    expect(physical.shouldZoom({ deltaY: 2, ctrlKey: true }, 1_060)).toBe(false)
    expect(physical.shouldZoom({ deltaY: 6 }, 1_090)).toBe(false)

    const trackpad = new CanvasWheelInputTracker()
    expect(trackpad.shouldZoom({ deltaX: 4, deltaY: 7 }, 2_000)).toBe(false)
    expect(trackpad.shouldZoom({ deltaY: 7 }, 2_060)).toBe(false)
    expect(trackpad.shouldZoom({ deltaY: 72, wheelDeltaY: -86 }, 2_090)).toBe(false)
    expect(trackpad.shouldZoom({ deltaY: 72, wheelDeltaY: -86 }, 2_300)).toBe(true)
  })

  it('routes mouse-wheel zoom and every trackpad gesture through canvas overlays', () => {
    expect(shouldRouteOverlayWheelToCanvas({ deltaMode: 0, deltaX: 9, deltaY: 14 })).toBe(true)
    expect(shouldRouteOverlayWheelToCanvas({ deltaMode: 0, deltaY: 7 })).toBe(true)
    expect(shouldRouteOverlayWheelToCanvas({ deltaMode: 0, deltaY: 18, ctrlKey: true })).toBe(true)
    expect(shouldRouteOverlayWheelToCanvas({ deltaMode: 0, deltaY: 100, wheelDeltaY: -120 })).toBe(true)
  })

  it('normalises physical wheel deltas and clamps scrolling to the container range', () => {
    expect(wheelScrollDelta({ deltaMode: 1, deltaY: 3 })).toBe(48)
    expect(wheelAxisScrollDelta({ deltaMode: 1, deltaX: 2 }, 'x')).toBe(32)
    expect(clampedWheelScroll(120, 300, { deltaY: 100 })).toBe(220)
    expect(clampedWheelScroll(250, 300, { deltaY: 100 })).toBe(300)
    expect(clampedWheelScroll(20, 300, { deltaY: -100 })).toBe(0)
  })
})
