export const BPMN_LANE_TOOLTIP_DELAY_MS = 100

export interface BpmnLaneHeaderRegion {
  id: string
  label: string
  points: ReadonlyArray<{ x: number; y: number }>
  minX: number
  minY: number
  maxX: number
  maxY: number
}

export function pointInBpmnLaneHeader(region: BpmnLaneHeaderRegion, point: { x: number; y: number }) {
  if (point.x < region.minX || point.x > region.maxX || point.y < region.minY || point.y > region.maxY) return false
  let inside = false
  for (let current = 0, previous = region.points.length - 1; current < region.points.length; previous = current++) {
    const a = region.points[current]
    const b = region.points[previous]
    if ((a.y > point.y) !== (b.y > point.y)
      && point.x < (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x) inside = !inside
  }
  return inside
}

export function bpmnLaneHeaderAt(regions: Iterable<BpmnLaneHeaderRegion>, point: { x: number; y: number }) {
  for (const region of regions) if (pointInBpmnLaneHeader(region, point)) return region
  return null
}

export class DelayedTooltipController<T extends { id: string }> {
  private timer: ReturnType<typeof setTimeout> | null = null
  private pending: T | null = null
  private visibleId: string | null = null

  constructor(
    private readonly show: (target: T) => void,
    private readonly hide: () => void,
    private readonly delayMs: number,
  ) {}

  hover(target: T | null) {
    const nextId = target?.id || null
    if (nextId && (nextId === this.pending?.id || nextId === this.visibleId)) {
      if (this.pending && target) this.pending = target
      return
    }
    this.cancelTimer()
    this.pending = null
    if (this.visibleId) {
      this.visibleId = null
      this.hide()
    }
    if (!target) return
    this.pending = target
    this.timer = setTimeout(() => {
      this.timer = null
      if (this.pending?.id !== target.id) return
      const current = this.pending
      this.pending = null
      this.visibleId = current.id
      this.show(current)
    }, this.delayMs)
  }

  open(target: T) {
    this.cancelTimer()
    this.pending = null
    if (this.visibleId && this.visibleId !== target.id) this.hide()
    this.visibleId = target.id
    this.show(target)
  }

  clear() {
    this.cancelTimer()
    this.pending = null
    if (!this.visibleId) return
    this.visibleId = null
    this.hide()
  }

  destroy() {
    this.clear()
  }

  private cancelTimer() {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  }
}

export class BpmnLaneTooltipController extends DelayedTooltipController<BpmnLaneHeaderRegion> {
  constructor(show: (region: BpmnLaneHeaderRegion) => void, hide: () => void, delayMs = BPMN_LANE_TOOLTIP_DELAY_MS) {
    super(show, hide, delayMs)
  }
}
