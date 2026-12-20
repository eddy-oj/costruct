export interface WheelLike {
  ctrlKey?: boolean
  metaKey?: boolean
  shiftKey?: boolean
  altKey?: boolean
  deltaMode?: number
  deltaX?: number
  deltaY?: number
  wheelDelta?: number
  wheelDeltaY?: number
}

const INPUT_GESTURE_GAP_MS = 160
const PHYSICAL_WHEEL_STEPS = [53, 100, 120] as const
const STRONG_VERTICAL_WHEEL_DELTA = 40

/**
 * CANVAS INPUT INVARIANT: a physical mouse wheel always zooms the canvas and a
 * two-finger trackpad scroll always pans it. Timeline, table, header, and
 * scrollbar code must never reinterpret wheel events for object scrolling.
 */

export function isDiscreteMouseWheel(event: WheelLike): boolean {
  // Browsers report trackpad pinches as modified wheel events. In this app all
  // trackpad gestures pan, including pinches, so modifiers are trackpad proof.
  if (event.ctrlKey || event.metaKey) return false
  if ((event.deltaMode ?? 0) !== 0) return true
  const x = Math.abs(Number(event.deltaX) || 0)
  const y = Math.abs(Number(event.deltaY) || 0)
  if (y === 0 || x > Math.max(1, y * .08)) return false
  const legacy = Math.abs(Number(event.wheelDeltaY ?? event.wheelDelta) || 0)
  // Browsers do not expose the hardware device type. Exact legacy steps are
  // reliable mouse-wheel evidence; for non-standard drivers, prioritise a
  // strong vertical-only sample as a physical wheel. Small or diagonal first
  // samples remain trackpad input, and CanvasWheelInputTracker locks that
  // decision for the rest of the gesture.
  const discreteDelta = legacy || y
  const matchesKnownWheelStep = PHYSICAL_WHEEL_STEPS.some((step) => {
    const multiple = discreteDelta / step
    return multiple >= 1 && Math.abs(multiple - Math.round(multiple)) < .001
  })
  return matchesKnownWheelStep || y >= STRONG_VERTICAL_WHEEL_DELTA
}

export class CanvasWheelInputTracker {
  private gesture: 'mouse' | 'trackpad' | null = null
  private lastEventAt = Number.NEGATIVE_INFINITY

  shouldZoom(event: WheelLike, now = performance.now()): boolean {
    if (now - this.lastEventAt > INPUT_GESTURE_GAP_MS) this.gesture = null
    this.lastEventAt = now

    const x = Math.abs(Number(event.deltaX) || 0)
    const y = Math.abs(Number(event.deltaY) || 0)
    if (event.ctrlKey || event.metaKey || x > Math.max(1, y * .08)) {
      this.gesture = 'trackpad'
      return false
    }

    const physicalWheel = isDiscreteMouseWheel(event)
    // Never let a large vertical sample in an established two-finger gesture
    // flip the canvas from pan to zoom midway through the same swipe.
    if (this.gesture === 'trackpad') return false
    if (physicalWheel) {
      this.gesture = 'mouse'
      return true
    }
    if (this.gesture === 'mouse' && y > 0) return true

    this.gesture = 'trackpad'
    return false
  }

  reset(): void {
    this.gesture = null
    this.lastEventAt = Number.NEGATIVE_INFINITY
  }
}

export function normalizedWheelZoom(event: WheelLike): number {
  const deltaY = Number(event.deltaY) || 0
  const legacy = Number(event.wheelDeltaY ?? event.wheelDelta) || 0
  const direction = Math.sign(deltaY) || -Math.sign(legacy)
  if (!direction) return 0
  if (event.ctrlKey || event.metaKey) return deltaY ? deltaY * .01 : -legacy / 120
  const notches = legacy ? Math.abs(legacy) / 120 : event.deltaMode === 1 ? Math.abs(deltaY) / 3 : Math.abs(deltaY) / 100
  return direction * Math.min(4, Math.max(.2, notches))
}

export function shouldZoomCanvasWheel(event: WheelLike): boolean {
  return isDiscreteMouseWheel(event)
}

export function shouldRouteOverlayWheelToCanvas(event: WheelLike): boolean {
  void event
  return true
}

export function wheelAxisScrollDelta(event: WheelLike, axis: 'x' | 'y', pageSize = 800): number {
  const delta = Number(axis === 'x' ? event.deltaX : event.deltaY) || 0
  if (event.deltaMode === 1) return delta * 16
  if (event.deltaMode === 2) return delta * pageSize
  return delta
}

export function wheelScrollDelta(event: WheelLike, pageSize = 800): number {
  return wheelAxisScrollDelta(event, 'y', pageSize)
}

export function clampedWheelScroll(current: number, maximum: number, event: WheelLike, pageSize?: number): number {
  return Math.min(Math.max(0, maximum), Math.max(0, current + wheelScrollDelta(event, pageSize)))
}
