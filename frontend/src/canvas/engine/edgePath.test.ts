import { describe, expect, it } from 'vitest'
import type { CanvasEdge } from '../../types'
import { collisionAwareOrthogonalWaypoints, waypointsAfterBendpointRemoval, distanceToEdgePath, edgePathDashSegments, edgePathLength, edgePathPoints, sampleEdgePath, translatedDetachedEdgeGeometry } from './edgePath'

const edge = (routing: CanvasEdge['routing'], waypoints: CanvasEdge['waypoints'] = []): CanvasEdge => ({
  id: 'edge', board_id: 'board', source_node_id: null, target_node_id: null,
  source: {}, target: {}, waypoints, routing, style: {}, label: '', directed: true,
  rewirable: true, sort_order: 0, revision: 0,
})

const portEdge = (sourcePort: string, targetPort: string): CanvasEdge => ({
  ...edge('smoothstep'),
  source: { port: sourcePort },
  target: { port: targetPort },
})

describe('edge path geometry', () => {
  it('moves every point on a detached edge by the same amount without mutating it', () => {
    const original = {
      ...edge('smoothstep', [{ x: 40, y: 20 }, { x: 80, y: 60 }]),
      source: { x: 10, y: 15 },
      target: { x: 120, y: 90 },
    }

    expect(translatedDetachedEdgeGeometry(original, { x: 25, y: -10 })).toEqual({
      source: { x: 35, y: 5 },
      target: { x: 145, y: 80 },
      waypoints: [{ x: 65, y: 10 }, { x: 105, y: 50 }],
    })
    expect(original).toMatchObject({
      source: { x: 10, y: 15 },
      target: { x: 120, y: 90 },
      waypoints: [{ x: 40, y: 20 }, { x: 80, y: 60 }],
    })
  })

  it('does not translate an edge when either endpoint is connected', () => {
    expect(translatedDetachedEdgeGeometry({ ...edge('straight'), source_node_id: 'source' }, { x: 10, y: 20 })).toBeNull()
    expect(translatedDetachedEdgeGeometry({ ...edge('straight'), target_node_id: 'target' }, { x: 10, y: 20 })).toBeNull()
  })

  it('routes matching top ports through the outside gutter', () => {
    const points = edgePathPoints(portEdge('top', 'top'), { x: 20, y: 40 }, { x: 220, y: 40 })
    expect(points[0]).toEqual({ x: 20, y: 40 })
    expect(points.at(-1)).toEqual({ x: 220, y: 40 })
    expect(Math.min(...points.map((point) => point.y))).toBeLessThan(40)
  })

  it('routes matching side ports through the outside gutter', () => {
    const points = edgePathPoints(portEdge('right', 'right'), { x: 220, y: 40 }, { x: 220, y: 100 })
    expect(points[0]).toEqual({ x: 220, y: 40 })
    expect(points.at(-1)).toEqual({ x: 220, y: 100 })
    expect(Math.max(...points.map((point) => point.x))).toBeGreaterThan(220)
  })
  it('samples directional flow from source to target', () => {
    const points = edgePathPoints(edge('straight'), { x: 0, y: 0 }, { x: 100, y: 0 })
    expect(edgePathLength(points)).toBe(100)
    expect(sampleEdgePath(points, 30)).toMatchObject({ x: 30, y: 0, angle: 0 })
    expect(sampleEdgePath(points, 70).x).toBeGreaterThan(sampleEdgePath(points, 30).x)
  })

  it('provides a generous, route-aware hit distance for elbow edges', () => {
    const points = edgePathPoints(edge('smoothstep'), { x: 0, y: 0 }, { x: 100, y: 80 })
    expect(distanceToEdgePath(points, { x: 53, y: 40 })).toBe(3)
    expect(distanceToEdgePath(points, { x: 80, y: 40 })).toBe(30)
  })

  it('rounds smoothstep corners while retaining straight orthogonal runs and exact endpoints', () => {
    const from = { x: 0, y: 0 }
    const to = { x: 100, y: 80 }
    const points = edgePathPoints(edge('smoothstep'), from, to)

    expect(points[0]).toEqual(from)
    expect(points.at(-1)).toEqual(to)
    expect(points.length).toBeGreaterThan(4)
    expect(points).not.toContainEqual({ x: 50, y: 0 })
    expect(points.some((point) => point.x > 32 && point.x < 50 && point.y > 0 && point.y < 18)).toBe(true)
    expect(points.some((point, index) => index > 0 && points[index - 1].y === point.y && points[index - 1].x !== point.x)).toBe(true)
    expect(points.some((point, index) => index > 0 && points[index - 1].x === point.x && points[index - 1].y !== point.y)).toBe(true)
  })

  it('leaves and enters opposing vertical ports vertically', () => {
    const from = { x: 100, y: 80 }
    const to = { x: 260, y: 240 }
    const points = edgePathPoints(portEdge('bottom', 'top'), from, to)

    expect(points[0]).toEqual(from)
    expect(points.at(-1)).toEqual(to)
    expect(points[1].x).toBe(from.x)
    expect(points[1].y).toBeGreaterThan(from.y)
    expect(points.at(-2)!.x).toBe(to.x)
    expect(points.at(-2)!.y).toBeLessThan(to.y)
    expect(sampleEdgePath(points, 0).angle).toBeCloseTo(Math.PI / 2)
    expect(sampleEdgePath(points, edgePathLength(points)).angle).toBeCloseTo(Math.PI / 2)
  })

  it('preserves horizontal entry and exit for opposing horizontal ports', () => {
    const from = { x: 100, y: 80 }
    const to = { x: 260, y: 240 }
    const points = edgePathPoints(portEdge('right', 'left'), from, to)

    expect(points[0]).toEqual(from)
    expect(points.at(-1)).toEqual(to)
    expect(points[1].y).toBe(from.y)
    expect(points[1].x).toBeGreaterThan(from.x)
    expect(points.at(-2)!.y).toBe(to.y)
    expect(points.at(-2)!.x).toBeLessThan(to.x)
    expect(sampleEdgePath(points, 0).angle).toBeCloseTo(0)
    expect(sampleEdgePath(points, edgePathLength(points)).angle).toBeCloseTo(0)
  })

  it('uses explicit waypoints as anchors in a rounded orthogonal route', () => {
    const points = edgePathPoints(edge('smoothstep', [{ x: 30, y: 20 }]), { x: 0, y: 0 }, { x: 100, y: 80 })

    expect(points[0]).toEqual({ x: 0, y: 0 })
    expect(points.at(-1)).toEqual({ x: 100, y: 80 })
    expect(distanceToEdgePath(points, { x: 30, y: 10 })).toBeLessThan(0.001)
    expect(distanceToEdgePath(points, { x: 60, y: 20 })).toBeLessThan(0.001)
  })

  it('carries dash phase across short segments and rounded-corner samples', () => {
    expect(edgePathDashSegments([
      { x: 0, y: 0 },
      { x: 5, y: 0 },
      { x: 5, y: 5 },
      { x: 10, y: 5 },
    ])).toEqual([
      { from: { x: 0, y: 0 }, to: { x: 5, y: 0 } },
      { from: { x: 5, y: 0 }, to: { x: 5, y: 2 } },
      { from: { x: 7, y: 5 }, to: { x: 10, y: 5 } },
    ])
  })

  it('samples curved routes densely enough for flow animation and hit testing', () => {
    const points = edgePathPoints(edge('curved', [{ x: 50, y: -60 }]), { x: 0, y: 0 }, { x: 100, y: 0 })
    expect(points).toHaveLength(25)
    expect(sampleEdgePath(points, edgePathLength(points) / 2).y).toBeLessThan(-25)
    expect(distanceToEdgePath(points, { x: 50, y: -30 })).toBeLessThan(2)
  })

  it('preserves the existing quadratic samples for a single curved waypoint', () => {
    const from = { x: 10, y: 20 }
    const bend = { x: 80, y: -40 }
    const to = { x: 130, y: 70 }
    const points = edgePathPoints(edge('curved', [bend]), from, to)
    const expected = Array.from({ length: 25 }, (_, index) => {
      const t = index / 24
      const inverse = 1 - t
      return {
        x: inverse * inverse * from.x + 2 * inverse * t * bend.x + t * t * to.x,
        y: inverse * inverse * from.y + 2 * inverse * t * bend.y + t * t * to.y,
      }
    })

    expect(points).toEqual(expected)
  })

  it('draws multiple curved waypoints as one smooth spline through every anchor', () => {
    const from = { x: 0, y: 0 }
    const firstBend = { x: 30, y: -40 }
    const secondBend = { x: 70, y: 40 }
    const to = { x: 100, y: 0 }
    const points = edgePathPoints(edge('curved', [firstBend, secondBend]), from, to)

    expect(points).toHaveLength(37)
    expect(points[0]).toEqual(from)
    expect(points[12]).toBe(firstBend)
    expect(points[24]).toBe(secondBend)
    expect(points.at(-1)).toBe(to)

    const incoming = { x: firstBend.x - points[11].x, y: firstBend.y - points[11].y }
    const outgoing = { x: points[13].x - firstBend.x, y: points[13].y - firstBend.y }
    const cross = incoming.x * outgoing.y - incoming.y * outgoing.x
    const dot = incoming.x * outgoing.x + incoming.y * outgoing.y
    const scale = Math.hypot(incoming.x, incoming.y) * Math.hypot(outgoing.x, outgoing.y)
    expect(Math.abs(cross) / scale).toBeLessThan(0.55)
    expect(dot / scale).toBeGreaterThan(0.8)
  })
})


describe('authored and collision-aware routes', () => {
  it('chooses an alternate elbow after removal without mutating the original', () => {
    const original = edge('smoothstep', [{ x: 100, y: 0 }])
    const result = waypointsAfterBendpointRemoval(original, { x: 0, y: 0 }, { x: 100, y: 100 }, 0)
    expect(result).toEqual([{ x: 0, y: 100 }])
    expect(original.waypoints).toEqual([{ x: 100, y: 0 }])
    expect(waypointsAfterBendpointRemoval(original, { x: 0, y: 0 }, { x: 100, y: 100 }, -1)).toBe(original.waypoints)
  })
  it('removes redundant collinear points and leaves non-orthogonal routing alone', () => {
    for (const mode of ['straight', 'curved', 'smoothstep'] as const) {
      expect(waypointsAfterBendpointRemoval(edge(mode, [{ x: 50, y: 0 }]), { x: 0, y: 0 }, { x: 100, y: 0 }, 0)).toEqual([])
    }
    expect(waypointsAfterBendpointRemoval(edge('curved', [{ x: 50, y: 0 }]), { x: 0, y: 0 }, { x: 100, y: 100 }, 0)).toEqual([])
  })
  it('finds the shortest direct route and a deterministic clear route around multiple obstacles', () => {
    const connector = portEdge('right', 'left')
    const from = { x: 0, y: 50 }, to = { x: 400, y: 50 }
    expect(collisionAwareOrthogonalWaypoints(connector, from, to, [])).toEqual([])
    const boxes = [{ x: 100, y: 0, width: 80, height: 100 }, { x: 240, y: -20, width: 80, height: 140 }]
    const points = collisionAwareOrthogonalWaypoints(connector, from, to, boxes)
    expect(points).toEqual(collisionAwareOrthogonalWaypoints(connector, from, to, boxes))
    expect(points.length).toBeGreaterThan(0)
    const route = [from, ...points, to]
    for (let i = 1; i < route.length; i++) {
      const a = route[i - 1], b = route[i]
      expect(a.x === b.x || a.y === b.y).toBe(true)
      for (const box of boxes) {
        const crosses = a.x === b.x
          ? a.x > box.x - 24 && a.x < box.x + box.width + 24 && Math.max(a.y, b.y) > box.y - 24 && Math.min(a.y, b.y) < box.y + box.height + 24
          : a.y > box.y - 24 && a.y < box.y + box.height + 24 && Math.max(a.x, b.x) > box.x - 24 && Math.min(a.x, b.x) < box.x + box.width + 24
        expect(crosses).toBe(false)
      }
    }
  })
})
