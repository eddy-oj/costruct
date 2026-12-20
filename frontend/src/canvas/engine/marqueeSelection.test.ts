import { describe, expect, it } from 'vitest'
import { edgeRouteIntersectsMarquee } from './marqueeSelection'

const bounds = { left: 20, top: 20, right: 80, bottom: 80 }

describe('marquee edge selection', () => {
  it('selects routes that cross the marquee even when both endpoints are outside', () => {
    expect(edgeRouteIntersectsMarquee([
      { x: 0, y: 50 },
      { x: 100, y: 50 },
    ], bounds)).toBe(true)
  })

  it('selects routed edges when only an intermediate segment intersects', () => {
    expect(edgeRouteIntersectsMarquee([
      { x: 0, y: 0 },
      { x: 50, y: 0 },
      { x: 50, y: 50 },
      { x: 100, y: 50 },
    ], bounds)).toBe(true)
  })

  it('includes routes that touch the marquee boundary', () => {
    expect(edgeRouteIntersectsMarquee([
      { x: 0, y: 20 },
      { x: 100, y: 20 },
    ], bounds)).toBe(true)
  })

  it('ignores routes wholly outside the marquee', () => {
    expect(edgeRouteIntersectsMarquee([
      { x: 0, y: 10 },
      { x: 100, y: 10 },
    ], bounds)).toBe(false)
  })
})
