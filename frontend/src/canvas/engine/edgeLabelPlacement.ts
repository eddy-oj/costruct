import type { EdgePoint } from './edgePath'

/**
 * Connector label placement.
 *
 * A label is tried at a small, fixed set of spots along every straight leg of
 * its route, on both sides, as one line and (for long text) wrapped to a
 * narrower block. Each spot is scored for overlap with nearby shapes, other
 * labels and other connector lines; the cheapest spot wins. When every spot
 * clashes, the label collapses to a short chip drawn on the line itself.
 *
 * The scoring is deterministic so the same board always draws the same way.
 * The backend preview renderer and layout inspector use a matching port in
 * `backend/app/edge_label_placement.py`; keep the constants in step.
 */

export interface EdgeLabelBox {
  left: number
  top: number
  right: number
  bottom: number
}

export interface EdgeLabelSize {
  width: number
  height: number
}

export type EdgeLabelVariant = 'single' | 'wrapped' | 'chip'

export interface EdgeLabelSizes {
  single: EdgeLabelSize
  wrapped?: EdgeLabelSize
  chip?: EdgeLabelSize
}

export interface EdgeLabelObstacles {
  boxes: readonly EdgeLabelBox[]
  routes: readonly (readonly EdgePoint[])[]
}

export interface EdgeLabelPlacement extends EdgePoint {
  variant: EdgeLabelVariant
  cost: number
  box: EdgeLabelBox
}

export interface EdgeLabelPlacementOptions {
  /** Selected connectors always show their full text. */
  allowChip?: boolean
}

/** Shapes that enclose connectors (pools, lanes, frames) rather than block their labels. */
export const EDGE_LABEL_ENCLOSING_NODE_TYPES: ReadonlySet<string> = new Set([
  'container', 'ink', 'timeline', 'combinedTimelineView',
  'bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnGroup', 'dbmlDatabase', 'dbmlTableGroup',
])

/**
 * Ids of shapes that hold other shapes. A child riding on its parent's edge
 * (a boundary event or a badge) does not turn a task into a container.
 */
export function edgeLabelEnclosingParentIds(nodes: Iterable<{ parent_node_id?: string | null; node_type: string; payload?: Record<string, unknown> }>) {
  const parents = new Set<string>()
  for (const node of nodes) {
    if (!node.parent_node_id || node.node_type === 'bpmnBoundaryEvent' || node.payload?.parentRelation === 'visual_attachment') continue
    parents.add(node.parent_node_id)
  }
  return parents
}

export const EDGE_LABEL_WRAP_WIDTH = 150
export const EDGE_LABEL_CHIP_MAX_WIDTH = 96
export const EDGE_LABEL_GAP = 6
/**
 * Overlapping a shape costs at least 200 and each crossed line 120, so a spot
 * that is clear, or crosses one line under an opaque label, scores below this.
 */
export const EDGE_LABEL_CHIP_THRESHOLD = 150

const SAMPLE_RATIOS = [0.5, 0.3, 0.7, 0.15, 0.85]
const LEG_ANGLE_TOLERANCE = 0.2
const MIN_LEG_LENGTH = 6
const WRAPPED_PENALTY = 25
const MAX_OVERHANG_PENALTY = 60
const SHAPE_OVERLAP_BASE = 200
const SHAPE_OVERLAP_SCALE = 1000
const LINE_CROSSING_COST = 120

interface RouteLeg {
  start: EdgePoint
  end: EdgePoint
  length: number
  ux: number
  uy: number
  /** Route distance from the first point to this leg's start. */
  offset: number
}

interface LabelSegment {
  a: EdgePoint
  b: EdgePoint
  leg: number
}

/** Merge near-collinear segments, so smoothstep corner samples do not split a straight run. */
export function edgeRouteLegs(route: readonly EdgePoint[]): RouteLeg[] {
  const legs: RouteLeg[] = []
  let walked = 0
  for (let index = 1; index < route.length; index++) {
    const a = route[index - 1]
    const b = route[index]
    const length = Math.hypot(b.x - a.x, b.y - a.y)
    if (length < 1e-6) continue
    const ux = (b.x - a.x) / length
    const uy = (b.y - a.y) / length
    const current = legs.at(-1)
    if (current && Math.abs(angleBetween(current.ux, current.uy, ux, uy)) < LEG_ANGLE_TOLERANCE) {
      current.end = b
      current.length = Math.hypot(b.x - current.start.x, b.y - current.start.y)
    } else {
      legs.push({ start: a, end: b, length, ux, uy, offset: walked })
    }
    walked += length
  }
  return legs
}

function angleBetween(ax: number, ay: number, bx: number, by: number) {
  return Math.atan2(ax * by - ay * bx, ax * bx + ay * by)
}

function routeSegments(route: readonly EdgePoint[], legs: RouteLeg[] | null): LabelSegment[] {
  const segments: LabelSegment[] = []
  let walked = 0
  let leg = 0
  for (let index = 1; index < route.length; index++) {
    const a = route[index - 1]
    const b = route[index]
    const length = Math.hypot(b.x - a.x, b.y - a.y)
    if (length < 1e-6) continue
    const middle = walked + length / 2
    if (legs) while (leg < legs.length - 1 && legs[leg + 1].offset <= middle) leg++
    segments.push({ a, b, leg: legs ? leg : -1 })
    walked += length
  }
  return segments
}

function boxAround(x: number, y: number, size: EdgeLabelSize): EdgeLabelBox {
  return { left: x - size.width / 2, top: y - size.height / 2, right: x + size.width / 2, bottom: y + size.height / 2 }
}

function overlapArea(a: EdgeLabelBox, b: EdgeLabelBox) {
  const width = Math.min(a.right, b.right) - Math.max(a.left, b.left)
  const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
  return width > 0 && height > 0 ? width * height : 0
}

function containsPoint(box: EdgeLabelBox, point: EdgePoint) {
  return point.x >= box.left - 1 && point.x <= box.right + 1 && point.y >= box.top - 1 && point.y <= box.bottom + 1
}

function boxesIntersect(a: EdgeLabelBox, b: EdgeLabelBox) {
  return a.left <= b.right && a.right >= b.left && a.top <= b.bottom && a.bottom >= b.top
}

/** Liang-Barsky clip: true when any part of the segment lies inside the box. */
export function segmentIntersectsBox(a: EdgePoint, b: EdgePoint, box: EdgeLabelBox) {
  const dx = b.x - a.x
  const dy = b.y - a.y
  const p = [-dx, dx, -dy, dy]
  const q = [a.x - box.left, box.right - a.x, a.y - box.top, box.bottom - a.y]
  let enter = 0
  let leave = 1
  for (let index = 0; index < 4; index++) {
    if (p[index] === 0) {
      if (q[index] < 0) return false
      continue
    }
    const ratio = q[index] / p[index]
    if (p[index] < 0) {
      if (ratio > leave) return false
      if (ratio > enter) enter = ratio
    } else {
      if (ratio < enter) return false
      if (ratio < leave) leave = ratio
    }
  }
  return true
}

function collisionCost(box: EdgeLabelBox, boxes: readonly EdgeLabelBox[], foreign: readonly LabelSegment[], own: readonly LabelSegment[], leg: number) {
  let cost = 0
  const area = Math.max(1, (box.right - box.left) * (box.bottom - box.top))
  for (const obstacle of boxes) {
    const overlap = overlapArea(box, obstacle)
    if (overlap > 0) cost += SHAPE_OVERLAP_BASE + SHAPE_OVERLAP_SCALE * overlap / area
  }
  const padded = { left: box.left - 2, top: box.top - 2, right: box.right + 2, bottom: box.bottom + 2 }
  for (const segment of foreign) if (segmentIntersectsBox(segment.a, segment.b, padded)) cost += LINE_CROSSING_COST
  for (const segment of own) if (segment.leg !== leg && segmentIntersectsBox(segment.a, segment.b, padded)) cost += LINE_CROSSING_COST
  return cost
}

export function placeEdgeLabel(
  route: readonly EdgePoint[],
  sizes: EdgeLabelSizes,
  obstacles: EdgeLabelObstacles,
  options: EdgeLabelPlacementOptions = {},
): EdgeLabelPlacement | null {
  const legs = edgeRouteLegs(route)
  if (!legs.length) return null
  const last = legs[legs.length - 1]
  const total = Math.max(1e-6, last.offset + last.length)
  const start = route[0]
  const end = route[route.length - 1]
  const variants: Array<[EdgeLabelVariant, EdgeLabelSize, number]> = [['single', sizes.single, 0]]
  if (sizes.wrapped) variants.push(['wrapped', sizes.wrapped, WRAPPED_PENALTY])
  const reach = Math.max(...variants.map(([, size]) => Math.max(size.width, size.height))) + EDGE_LABEL_GAP * 2
  const envelope = route.reduce<EdgeLabelBox>((box, point) => ({
    left: Math.min(box.left, point.x - reach),
    top: Math.min(box.top, point.y - reach),
    right: Math.max(box.right, point.x + reach),
    bottom: Math.max(box.bottom, point.y + reach),
  }), { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity })
  // A shape that holds both ends of the route encloses the connector (a pool,
  // lane or frame) rather than blocking it.
  const boxes = obstacles.boxes.filter((box) => boxesIntersect(box, envelope) && !(containsPoint(box, start) && containsPoint(box, end)))
  const foreign = obstacles.routes.flatMap((other) => routeSegments(other, null))
    .filter((segment) => segmentIntersectsBox(segment.a, segment.b, envelope))
  const own = routeSegments(route, legs)

  let best: EdgeLabelPlacement | null = null
  legs.forEach((leg, legIndex) => {
    if (leg.length < MIN_LEG_LENGTH) return
    const nx = -leg.uy
    const ny = leg.ux
    for (const [variant, size, penalty] of variants) {
      const halfNormal = Math.abs(nx) * size.width / 2 + Math.abs(ny) * size.height / 2
      const along = Math.abs(leg.ux) * size.width + Math.abs(leg.uy) * size.height
      const overhang = Math.min(MAX_OVERHANG_PENALTY, Math.max(0, along + 12 - leg.length) * 1.5)
      for (const ratio of SAMPLE_RATIOS) {
        const px = leg.start.x + (leg.end.x - leg.start.x) * ratio
        const py = leg.start.y + (leg.end.y - leg.start.y) * ratio
        const routeRatio = (leg.offset + leg.length * ratio) / total
        // Side -1 keeps the previous default (above a left-to-right leg).
        for (const side of [-1, 1]) {
          const x = px + nx * side * (halfNormal + EDGE_LABEL_GAP)
          const y = py + ny * side * (halfNormal + EDGE_LABEL_GAP)
          const box = boxAround(x, y, size)
          const cost = penalty + overhang + Math.abs(routeRatio - 0.5) * 30 + Math.abs(ratio - 0.5) * 10 + (side > 0 ? 2 : 0)
            + collisionCost(box, boxes, foreign, own, legIndex)
          if (!best || cost < best.cost) best = { x, y, variant, cost, box }
        }
      }
    }
  })
  const chosen = best as EdgeLabelPlacement | null
  if (chosen && chosen.cost <= EDGE_LABEL_CHIP_THRESHOLD) return chosen
  if (!options.allowChip || !sizes.chip) return chosen

  let chip: EdgeLabelPlacement | null = null
  legs.forEach((leg, legIndex) => {
    for (const ratio of SAMPLE_RATIOS) {
      const x = leg.start.x + (leg.end.x - leg.start.x) * ratio
      const y = leg.start.y + (leg.end.y - leg.start.y) * ratio
      const routeRatio = (leg.offset + leg.length * ratio) / total
      const box = boxAround(x, y, sizes.chip!)
      const cost = Math.abs(routeRatio - 0.5) * 30 + collisionCost(box, boxes, foreign, own, legIndex)
      if (!chip || cost < chip.cost) chip = { x, y, variant: 'chip', cost, box }
    }
  })
  const chipChoice = chip as EdgeLabelPlacement | null
  return chipChoice && (!chosen || chipChoice.cost < chosen.cost) ? chipChoice : chosen
}

/** Shorten a label to fit a chip, using the measured full width to estimate characters. */
export function edgeLabelChipText(label: string, fullWidth: number, maxWidth = EDGE_LABEL_CHIP_MAX_WIDTH) {
  const text = label.trim()
  if (fullWidth <= maxWidth) return text
  const characters = Math.max(3, Math.floor(text.length * maxWidth / Math.max(1, fullWidth)) - 1)
  return `${text.slice(0, characters).trimEnd()}…`
}

export interface EstimatedEdgeLabel {
  sizes: EdgeLabelSizes
  lines: Record<EdgeLabelVariant, string[]>
  lineHeight: number
}

/**
 * Size a label without a renderer, for exports. Character width follows the
 * canvas font's average advance at the given size.
 */
export function estimateEdgeLabel(label: string, fontSize = 11): EstimatedEdgeLabel {
  const text = label.trim()
  const charWidth = fontSize * 0.62
  const lineHeight = Math.round(fontSize * 1.36)
  const measure = (value: string) => value.length * charWidth
  const sized = (lines: string[]): EdgeLabelSize => ({
    width: Math.max(28, Math.max(...lines.map(measure)) + 14),
    height: lines.length * lineHeight + 8,
  })
  const single = [text]
  const wrapped: string[] = []
  if (measure(text) > EDGE_LABEL_WRAP_WIDTH) {
    let line = ''
    for (const word of text.split(/\s+/)) {
      const next = line ? `${line} ${word}` : word
      if (line && measure(next) > EDGE_LABEL_WRAP_WIDTH) {
        wrapped.push(line)
        line = word
      } else line = next
    }
    if (line) wrapped.push(line)
  }
  const chip = [edgeLabelChipText(text, measure(text))]
  const hasWrapped = wrapped.length > 1
  return {
    sizes: {
      single: sized(single),
      ...(hasWrapped ? { wrapped: sized(wrapped) } : {}),
      ...(chip[0] !== text ? { chip: sized(chip) } : {}),
    },
    lines: { single, wrapped: hasWrapped ? wrapped : single, chip },
    lineHeight,
  }
}

export interface EdgeLabelBatchItem {
  id: string
  route: readonly EdgePoint[]
  sizes: EdgeLabelSizes
  allowChip?: boolean
}

/**
 * Place several labels in order. Each label avoids the shapes, every other
 * route, and the labels placed before it. Pass `allRoutes` to also avoid
 * connectors that have no label.
 */
export function placeEdgeLabels(
  items: readonly EdgeLabelBatchItem[],
  shapes: readonly EdgeLabelBox[],
  allRoutes: ReadonlyArray<{ id: string; route: readonly EdgePoint[] }> = items,
) {
  const placements = new Map<string, EdgeLabelPlacement>()
  const placedBoxes: EdgeLabelBox[] = []
  for (const item of items) {
    const routes = allRoutes.filter((other) => other.id !== item.id && other.route.length >= 2).map((other) => other.route)
    const placement = placeEdgeLabel(item.route, item.sizes, { boxes: [...shapes, ...placedBoxes], routes }, { allowChip: item.allowChip ?? true })
    if (!placement) continue
    placements.set(item.id, placement)
    placedBoxes.push(placement.box)
  }
  return placements
}
