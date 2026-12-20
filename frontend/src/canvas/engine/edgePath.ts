import type { CanvasEdge } from '../../types'

export interface EdgePoint {
  x: number
  y: number
}

export interface EdgePathSample extends EdgePoint {
  angle: number
}

export interface EdgeDashSegment {
  from: EdgePoint
  to: EdgePoint
}

export type DetachedEdgeGeometry = Pick<CanvasEdge, 'source' | 'target' | 'waypoints'>

const SMOOTHSTEP_CORNER_RADIUS = 18
const SMOOTHSTEP_CORNER_SAMPLES = 5
const CURVED_SPLINE_SAMPLES_PER_SEGMENT = 12

function samePoint(left: EdgePoint, right: EdgePoint) {
  return left.x === right.x && left.y === right.y
}

export function waypointsAfterBendpointRemoval(edge: CanvasEdge, from: EdgePoint, to: EdgePoint, index: number): EdgePoint[] {
  if (!Number.isInteger(index) || index < 0 || index >= edge.waypoints.length) return edge.waypoints
  const points = edge.waypoints.filter((_, i) => i !== index)
  if (edge.routing !== 'smoothstep') return points
  const previous = index === 0 ? from : edge.waypoints[index - 1]
  const next = index === edge.waypoints.length - 1 ? to : edge.waypoints[index + 1]
  if (previous.x === next.x || previous.y === next.y) return points
  const elbow = { x: next.x, y: previous.y }
  points.splice(index, 0, samePoint(elbow, edge.waypoints[index]) ? { x: previous.x, y: next.y } : elbow)
  return points
}

export interface RouteObstacle { x: number; y: number; width: number; height: number }

/** Rank deterministic orthogonal corridors by collisions, distance, then bends. */
export function collisionAwareOrthogonalWaypoints(edge: CanvasEdge, from: EdgePoint, to: EdgePoint, obstacles: RouteObstacle[], clearance = 24): EdgePoint[] {
  const boxes = obstacles.map(b => ({ x: b.x - clearance, y: b.y - clearance, right: b.x + b.width + clearance, bottom: b.y + b.height + clearance }))
  const lead = (point: EdgePoint, port: unknown): EdgePoint => ({
    x: point.x + (port === 'left' ? -clearance : port === 'right' ? clearance : 0),
    y: point.y + (port === 'top' ? -clearance : port === 'bottom' ? clearance : 0),
  })
  const start = lead(from, edge.source.port), finish = lead(to, edge.target.port)
  const xs = new Set([start.x, finish.x, ...boxes.flatMap(b => [b.x, b.right])])
  const ys = new Set([start.y, finish.y, ...boxes.flatMap(b => [b.y, b.bottom])])
  const candidates: EdgePoint[][] = [
    [start, { x: finish.x, y: start.y }, finish],
    [start, { x: start.x, y: finish.y }, finish],
  ]
  for (const x of xs) candidates.push([start, { x, y: start.y }, { x, y: finish.y }, finish])
  for (const y of ys) candidates.push([start, { x: start.x, y }, { x: finish.x, y }, finish])
  let best: EdgePoint[] = [], bestScore = [Infinity, Infinity, Infinity]
  for (const candidate of candidates) {
    const route = simplifiedRoute([from, ...candidate, to])
    let collisions = 0, length = 0
    for (let i = 1; i < route.length; i++) {
      const a = route[i - 1], b = route[i]
      length += Math.abs(a.x - b.x) + Math.abs(a.y - b.y)
      for (const box of boxes) {
        if (a.x === b.x ? a.x > box.x && a.x < box.right && Math.max(a.y, b.y) > box.y && Math.min(a.y, b.y) < box.bottom
          : a.y > box.y && a.y < box.bottom && Math.max(a.x, b.x) > box.x && Math.min(a.x, b.x) < box.right) collisions++
      }
    }
    const score = [collisions, length, route.length]
    if (score[0] < bestScore[0] || (score[0] === bestScore[0] && (score[1] < bestScore[1] || (score[1] === bestScore[1] && score[2] < bestScore[2])))) {
      best = route; bestScore = score
    }
  }
  return best.slice(1, -1)
}

export function translatedDetachedEdgeGeometry(edge: CanvasEdge, delta: EdgePoint): DetachedEdgeGeometry | null {
  if (edge.source_node_id || edge.target_node_id) return null
  const translate = <T extends { x?: number; y?: number }>(point: T): T & EdgePoint => ({
    ...point,
    x: (Number(point.x) || 0) + delta.x,
    y: (Number(point.y) || 0) + delta.y,
  })
  return {
    source: translate(edge.source),
    target: translate(edge.target),
    waypoints: edge.waypoints.map(translate),
  }
}

function simplifiedRoute(points: EdgePoint[]): EdgePoint[] {
  const result: EdgePoint[] = []
  for (const point of points) {
    if (result.length && samePoint(result.at(-1)!, point)) continue
    if (result.length >= 2) {
      const before = result.at(-2)!
      const current = result.at(-1)!
      const incoming = { x: current.x - before.x, y: current.y - before.y }
      const outgoing = { x: point.x - current.x, y: point.y - current.y }
      const cross = incoming.x * outgoing.y - incoming.y * outgoing.x
      const dot = incoming.x * outgoing.x + incoming.y * outgoing.y
      if (Math.abs(cross) < 0.000001 && dot > 0) {
        result[result.length - 1] = point
        continue
      }
    }
    result.push(point)
  }
  return result
}

function orthogonalSmoothstepRoute(edge: CanvasEdge, from: EdgePoint, to: EdgePoint): EdgePoint[] {
  if (!edge.waypoints.length) {
    const sourcePort = String(edge.source.port || '')
    const targetPort = String(edge.target.port || '')
    const verticalPortPair = (sourcePort === 'bottom' && targetPort === 'top')
      || (sourcePort === 'top' && targetPort === 'bottom')
    if (verticalPortPair) {
      const mid = (from.y + to.y) / 2
      return simplifiedRoute([from, { x: from.x, y: mid }, { x: to.x, y: mid }, to])
    }
    if (sourcePort === targetPort && (sourcePort === 'top' || sourcePort === 'bottom')) {
      const outside = sourcePort === 'top' ? Math.min(from.y, to.y) - 18 : Math.max(from.y, to.y) + 18
      return simplifiedRoute([from, { x: from.x, y: outside }, { x: to.x, y: outside }, to])
    }
    if (sourcePort === targetPort && (sourcePort === 'left' || sourcePort === 'right')) {
      const outside = sourcePort === 'left' ? Math.min(from.x, to.x) - 18 : Math.max(from.x, to.x) + 18
      return simplifiedRoute([from, { x: outside, y: from.y }, { x: outside, y: to.y }, to])
    }
    const mid = (from.x + to.x) / 2
    return simplifiedRoute([from, { x: mid, y: from.y }, { x: mid, y: to.y }, to])
  }

  const anchors = [from, ...edge.waypoints, to]
  const route: EdgePoint[] = [from]
  for (const anchor of anchors.slice(1)) {
    const current = route.at(-1)!
    if (current.x !== anchor.x && current.y !== anchor.y) route.push({ x: anchor.x, y: current.y })
    route.push(anchor)
  }
  return simplifiedRoute(route)
}

function roundedRoute(points: EdgePoint[]): EdgePoint[] {
  if (points.length < 3) return points
  const rounded: EdgePoint[] = [points[0]]
  for (let index = 1; index < points.length - 1; index++) {
    const previous = points[index - 1]
    const corner = points[index]
    const next = points[index + 1]
    const incomingLength = Math.hypot(corner.x - previous.x, corner.y - previous.y)
    const outgoingLength = Math.hypot(next.x - corner.x, next.y - corner.y)
    if (!incomingLength || !outgoingLength) continue
    const incoming = { x: (corner.x - previous.x) / incomingLength, y: (corner.y - previous.y) / incomingLength }
    const outgoing = { x: (next.x - corner.x) / outgoingLength, y: (next.y - corner.y) / outgoingLength }
    const cross = incoming.x * outgoing.y - incoming.y * outgoing.x
    if (Math.abs(cross) < 0.000001) {
      rounded.push(corner)
      continue
    }

    const radius = Math.min(SMOOTHSTEP_CORNER_RADIUS, incomingLength / 2, outgoingLength / 2)
    const arcStart = { x: corner.x - incoming.x * radius, y: corner.y - incoming.y * radius }
    const arcEnd = { x: corner.x + outgoing.x * radius, y: corner.y + outgoing.y * radius }
    const centre = { x: arcStart.x + outgoing.x * radius, y: arcStart.y + outgoing.y * radius }
    const startAngle = Math.atan2(arcStart.y - centre.y, arcStart.x - centre.x)
    const endAngle = Math.atan2(arcEnd.y - centre.y, arcEnd.x - centre.x)
    let sweep = endAngle - startAngle
    if (cross > 0 && sweep < 0) sweep += Math.PI * 2
    if (cross < 0 && sweep > 0) sweep -= Math.PI * 2
    rounded.push(arcStart)
    for (let sample = 1; sample <= SMOOTHSTEP_CORNER_SAMPLES; sample++) {
      if (sample === SMOOTHSTEP_CORNER_SAMPLES) {
        rounded.push(arcEnd)
        continue
      }
      const angle = startAngle + sweep * (sample / SMOOTHSTEP_CORNER_SAMPLES)
      rounded.push({ x: centre.x + Math.cos(angle) * radius, y: centre.y + Math.sin(angle) * radius })
    }
  }
  rounded.push(points.at(-1)!)
  return simplifiedRoute(rounded)
}

function curvedSplineRoute(anchors: EdgePoint[]): EdgePoint[] {
  const points: EdgePoint[] = []
  for (let segment = 0; segment < anchors.length - 1; segment++) {
    const p0 = anchors[Math.max(0, segment - 1)]
    const p1 = anchors[segment]
    const p2 = anchors[segment + 1]
    const p3 = anchors[Math.min(anchors.length - 1, segment + 2)]
    const firstSample = segment === 0 ? 0 : 1
    for (let sample = firstSample; sample <= CURVED_SPLINE_SAMPLES_PER_SEGMENT; sample++) {
      if (sample === CURVED_SPLINE_SAMPLES_PER_SEGMENT) {
        points.push(p2)
        continue
      }
      const t = sample / CURVED_SPLINE_SAMPLES_PER_SEGMENT
      const tSquared = t * t
      const tCubed = tSquared * t
      points.push({
        x: 0.5 * (
          2 * p1.x
          + (-p0.x + p2.x) * t
          + (2 * p0.x - 5 * p1.x + 4 * p2.x - p3.x) * tSquared
          + (-p0.x + 3 * p1.x - 3 * p2.x + p3.x) * tCubed
        ),
        y: 0.5 * (
          2 * p1.y
          + (-p0.y + p2.y) * t
          + (2 * p0.y - 5 * p1.y + 4 * p2.y - p3.y) * tSquared
          + (-p0.y + 3 * p1.y - 3 * p2.y + p3.y) * tCubed
        ),
      })
    }
  }
  return points
}

export function edgePathPoints(edge: CanvasEdge, from: EdgePoint, to: EdgePoint): EdgePoint[] {
  if (edge.routing === 'smoothstep') {
    return roundedRoute(orthogonalSmoothstepRoute(edge, from, to))
  }
  if (edge.routing === 'curved') {
    if (edge.waypoints.length > 1) return curvedSplineRoute([from, ...edge.waypoints, to])
    const bend = edge.waypoints[0] || { x: (from.x + to.x) / 2, y: Math.min(from.y, to.y) - 60 }
    return Array.from({ length: 25 }, (_, index) => {
      const t = index / 24
      const inverse = 1 - t
      return {
        x: inverse * inverse * from.x + 2 * inverse * t * bend.x + t * t * to.x,
        y: inverse * inverse * from.y + 2 * inverse * t * bend.y + t * t * to.y,
      }
    })
  }
  return [from, ...edge.waypoints, to]
}

export function edgePathLength(points: EdgePoint[]): number {
  let length = 0
  for (let index = 1; index < points.length; index++) {
    length += Math.hypot(points[index].x - points[index - 1].x, points[index].y - points[index - 1].y)
  }
  return length
}

export function edgePathDashSegments(points: EdgePoint[], dashLength = 7, gapLength = 5): EdgeDashSegment[] {
  const dash = Math.max(0, dashLength)
  const gap = Math.max(0, gapLength)
  const patternLength = dash + gap
  if (points.length < 2 || !dash || !patternLength) return []

  const dashes: EdgeDashSegment[] = []
  let patternOffset = 0
  for (let index = 1; index < points.length; index++) {
    const from = points[index - 1]
    const to = points[index]
    const length = Math.hypot(to.x - from.x, to.y - from.y)
    if (!length) continue
    const dx = (to.x - from.x) / length
    const dy = (to.y - from.y) / length
    let position = 0
    while (position < length) {
      const drawing = patternOffset < dash
      const patternBoundary = drawing ? dash : patternLength
      const advance = Math.min(length - position, patternBoundary - patternOffset)
      if (drawing && advance > 0) {
        const finish = position + advance
        dashes.push({
          from: position === 0 ? from : { x: from.x + dx * position, y: from.y + dy * position },
          to: finish === length ? to : { x: from.x + dx * finish, y: from.y + dy * finish },
        })
      }
      position += advance
      patternOffset = (patternOffset + advance) % patternLength
    }
  }
  return dashes
}

export function sampleEdgePath(points: EdgePoint[], requestedDistance: number): EdgePathSample {
  if (points.length < 2) return { ...(points[0] || { x: 0, y: 0 }), angle: 0 }
  const total = edgePathLength(points)
  const distance = Math.max(0, Math.min(total, requestedDistance))
  let walked = 0
  for (let index = 1; index < points.length; index++) {
    const start = points[index - 1]
    const finish = points[index]
    const segment = Math.hypot(finish.x - start.x, finish.y - start.y)
    if (!segment) continue
    if (walked + segment >= distance) {
      const progress = (distance - walked) / segment
      return {
        x: start.x + (finish.x - start.x) * progress,
        y: start.y + (finish.y - start.y) * progress,
        angle: Math.atan2(finish.y - start.y, finish.x - start.x),
      }
    }
    walked += segment
  }
  const start = points.at(-2)!
  const finish = points.at(-1)!
  return { ...finish, angle: Math.atan2(finish.y - start.y, finish.x - start.x) }
}

export function distanceToEdgePath(points: EdgePoint[], point: EdgePoint): number {
  let closest = Number.POSITIVE_INFINITY
  for (let index = 1; index < points.length; index++) {
    const start = points[index - 1]
    const finish = points[index]
    const dx = finish.x - start.x
    const dy = finish.y - start.y
    const lengthSquared = dx * dx + dy * dy
    const progress = lengthSquared
      ? Math.max(0, Math.min(1, ((point.x - start.x) * dx + (point.y - start.y) * dy) / lengthSquared))
      : 0
    closest = Math.min(closest, Math.hypot(point.x - (start.x + dx * progress), point.y - (start.y + dy * progress)))
  }
  return closest
}
