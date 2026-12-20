import { describe, expect, it } from 'vitest'
import {
  TOKEN_FACE_INSET_RATIO,
  TOKEN_FACE_SCALE,
  TOKEN_PEDESTAL_DEPTH,
  TOKEN_PEDESTAL_HEIGHT,
  TOKEN_SHADOW,
  defaultCanvasTokenSize,
  shadeTokenColour,
  tokenFootprintPoints,
  tintTokenColour,
} from './pedestalVisual'

describe('projected token pedestal recipe', () => {
  it('uses the raised slab proportions and screen-fixed depth from the visual reference', () => {
    expect(TOKEN_PEDESTAL_HEIGHT).toBe(38)
    expect(TOKEN_PEDESTAL_DEPTH).toEqual({ x: 7, y: 9 })
    expect(TOKEN_SHADOW).toEqual({ x: 10, y: 12, alpha: .4 })
    expect(TOKEN_FACE_INSET_RATIO).toBe(.12)
    expect(TOKEN_FACE_SCALE).toBe(.84)
  })

  it('builds a dark wall and a lightly raised inset face from the token fill', () => {
    expect(shadeTokenColour(0xf59e54, .32)).toBe(0x4e331b)
    expect(tintTokenColour(0xf59e54, .16)).toBe(0xf7ae6f)
  })

  it('builds a projected pill footprint on the capsule perimeter', () => {
    const x = 10
    const y = 20
    const width = 170
    const height = 84
    const radius = height / 2
    const centreY = y + radius
    const leftCapX = x + radius
    const rightCapX = x + width - radius
    const points = tokenFootprintPoints('pill', x, y, width, height)

    expect(points).toHaveLength(26)
    expect(new Set(points.map((point) => `${point.x.toFixed(5)}:${point.y.toFixed(5)}`)).size).toBe(points.length)
    for (const point of points) {
      const capDistance = point.x >= rightCapX
        ? Math.hypot(point.x - rightCapX, point.y - centreY)
        : point.x <= leftCapX
          ? Math.hypot(point.x - leftCapX, point.y - centreY)
          : null
      const onFlat = point.x >= leftCapX && point.x <= rightCapX
        && (Math.abs(point.y - y) < 1e-10 || Math.abs(point.y - y - height) < 1e-10)
      expect(onFlat || (capDistance != null && Math.abs(capDistance - radius) < 1e-10)).toBe(true)
    }
  })

  it('builds rounded rectangular projected footprints and clamps oversized radii', () => {
    const rounded = tokenFootprintPoints('rect', 10, 20, 160, 80, 12)
    const pill = tokenFootprintPoints('rect', 10, 20, 160, 80, 999)

    expect(rounded).toHaveLength(28)
    expect(rounded.every((point) => point.x >= 10 && point.x <= 170 && point.y >= 20 && point.y <= 100)).toBe(true)
    expect(pill.some((point) => Math.abs(point.x - 10) < 1e-10)).toBe(true)
    expect(pill.some((point) => Math.abs(point.x - 170) < 1e-10)).toBe(true)
  })
})

describe('new token aspect ratios', () => {
  it('uses a 150 by 110 rectangular footprint instead of the flattened 150 by 90 card', () => {
    expect(defaultCanvasTokenSize('rect')).toEqual({ width: 150, height: 110 })
  })

  it('creates circles as square footprints', () => {
    expect(defaultCanvasTokenSize('circle')).toEqual({ width: 110, height: 110 })
  })
})
