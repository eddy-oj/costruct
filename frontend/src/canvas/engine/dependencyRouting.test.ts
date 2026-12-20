import { describe, expect, it } from 'vitest'
import { dependencyRoute } from './dependencyRouting'

describe('dependencyRoute', () => {
  it('enters the successor from the left when the predecessor is fully before it', () => {
    const route = dependencyRoute(
      { left: 10, top: 20, right: 80, bottom: 40 },
      { left: 100, top: 60, right: 180, bottom: 80 },
    )

    expect(route.entry).toBe('left')
    expect(route.start).toEqual({ x: 80, y: 30 })
    expect(route.end).toEqual({ x: 100, y: 70 })
    expect(route.arrowAngle).toBe(0)
  })

  it('enters the successor from the top when the activities overlap horizontally', () => {
    const route = dependencyRoute(
      { left: 80, top: 60, right: 160, bottom: 80 },
      { left: 100, top: 120, right: 180, bottom: 140 },
    )

    expect(route.entry).toBe('top')
    expect(route.start).toEqual({ x: 120, y: 80 })
    expect(route.end).toEqual({ x: 140, y: 120 })
    expect(route.control2.x).toBe(route.end.x)
    expect(route.control2.y).toBeLessThan(route.end.y)
    expect(route.arrowAngle).toBe(Math.PI / 2)
  })

  it('uses an overhead route only when the predecessor is not above the successor', () => {
    const route = dependencyRoute(
      { left: 120, top: 120, right: 200, bottom: 140 },
      { left: 100, top: 60, right: 180, bottom: 80 },
    )

    expect(route.entry).toBe('top')
    expect(route.start).toEqual({ x: 160, y: 120 })
    expect(route.end).toEqual({ x: 140, y: 60 })
    expect(route.control1.y).toBeLessThan(route.end.y)
    expect(route.control2.y).toBeLessThan(route.end.y)
  })
})
