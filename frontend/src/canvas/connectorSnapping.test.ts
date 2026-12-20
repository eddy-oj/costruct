import { describe, expect, it } from 'vitest'
import {
  CONNECTOR_SNAPPING_STORAGE_KEY,
  DEFAULT_CONNECTOR_SNAPPING_PREFERENCES,
  connectorAnchorPoint,
  connectorAnchors,
  connectorBoundsContainsPoint,
  connectorSnappingStorageKey,
  connectorSnapRadiusInWorld,
  nearestConnectorAnchor,
  nearestConnectorAnchorInScreenSpace,
  normalizeConnectorAnchorOffset,
  normalizeConnectorSnappingPreferences,
  readConnectorSnappingPreferences,
  writeConnectorSnappingPreferences,
} from './connectorSnapping'

describe('connector anchors', () => {
  it('provides three anchors on every side of rectangular nodes', () => {
    const anchors = connectorAnchors({ x: 10, y: 20, width: 200, height: 100 })

    expect(anchors).toHaveLength(12)
    expect(anchors.filter((anchor) => anchor.port === 'top')).toEqual([
      { x: 60, y: 20, port: 'top', offset: 0.25 },
      { x: 110, y: 20, port: 'top', offset: 0.5 },
      { x: 160, y: 20, port: 'top', offset: 0.75 },
    ])
    expect(anchors.filter((anchor) => anchor.port === 'right')).toEqual([
      { x: 210, y: 45, port: 'right', offset: 0.25 },
      { x: 210, y: 70, port: 'right', offset: 0.5 },
      { x: 210, y: 95, port: 'right', offset: 0.75 },
    ])
  })

  it('projects side anchors onto an ellipse for circular visuals', () => {
    const bounds = { x: 10, y: 20, width: 200, height: 100, node_type: 'circle' }
    const anchors = connectorAnchors(bounds)

    expect(anchors).toHaveLength(12)
    expect(new Set(anchors.map((anchor) => `${anchor.x.toFixed(4)}:${anchor.y.toFixed(4)}`)).size).toBe(12)
    for (const anchor of anchors) {
      const normalizedX = (anchor.x - 110) / 100
      const normalizedY = (anchor.y - 70) / 50
      expect(normalizedX * normalizedX + normalizedY * normalizedY).toBeCloseTo(1, 10)
    }
    expect(connectorAnchorPoint(bounds, 'top', 0.5)).toEqual({ x: 110, y: 20, port: 'top', offset: 0.5 })
  })

  it('keeps all twelve gateway anchors on the diamond border', () => {
    const bounds = { x: 10, y: 20, width: 200, height: 100, shape: 'diamond' as const }
    const anchors = connectorAnchors(bounds)

    expect(anchors).toHaveLength(12)
    expect(new Set(anchors.map((anchor) => `${anchor.x}:${anchor.y}`)).size).toBe(12)
    for (const anchor of anchors) {
      const normalizedX = Math.abs(anchor.x - 110) / 100
      const normalizedY = Math.abs(anchor.y - 70) / 50
      expect(normalizedX + normalizedY).toBeCloseTo(1, 10)
    }
    expect(connectorAnchorPoint(bounds, 'top', 0.25)).toEqual({ x: 85, y: 32.5, port: 'top', offset: 0.25 })
  })

  it('keeps all twelve pill anchors unique and on the capsule border', () => {
    const bounds = { x: 10, y: 20, width: 170, height: 84, shape: 'pill' as const }
    const anchors = connectorAnchors(bounds)
    const radius = bounds.height / 2
    const centreY = bounds.y + radius
    const leftCapX = bounds.x + radius
    const rightCapX = bounds.x + bounds.width - radius

    expect(anchors).toHaveLength(12)
    expect(new Set(anchors.map((anchor) => `${anchor.x.toFixed(4)}:${anchor.y.toFixed(4)}`)).size).toBe(12)
    for (const anchor of anchors) {
      const onFlat = anchor.x >= leftCapX && anchor.x <= rightCapX
        && (anchor.y === bounds.y || anchor.y === bounds.y + bounds.height)
      const onLeftCap = anchor.x <= leftCapX
        && Math.hypot(anchor.x - leftCapX, anchor.y - centreY) === radius
      const onRightCap = anchor.x >= rightCapX
        && Math.hypot(anchor.x - rightCapX, anchor.y - centreY) === radius
      expect(onFlat || onLeftCap || onRightCap).toBe(true)
    }

    const rightQuarter = connectorAnchorPoint(bounds, 'right', 0.25)
    expect(rightQuarter.x).toBeLessThan(bounds.x + bounds.width)
    expect(rightQuarter.x).toBeCloseTo(rightCapX + Math.sqrt(radius * radius - (radius / 2) ** 2), 10)
  })

  it('keeps vertical pill anchors on the capsule border', () => {
    const bounds = { x: 10, y: 20, width: 60, height: 140, shape: 'pill' as const }
    const anchors = connectorAnchors(bounds)
    const radius = bounds.width / 2
    const centreX = bounds.x + radius
    const topCapY = bounds.y + radius
    const bottomCapY = bounds.y + bounds.height - radius

    expect(anchors).toHaveLength(12)
    expect(new Set(anchors.map((anchor) => `${anchor.x.toFixed(4)}:${anchor.y.toFixed(4)}`)).size).toBe(12)
    for (const anchor of anchors) {
      const onFlat = anchor.y >= topCapY && anchor.y <= bottomCapY
        && (anchor.x === bounds.x || anchor.x === bounds.x + bounds.width)
      const onTopCap = anchor.y <= topCapY
        && Math.hypot(anchor.x - centreX, anchor.y - topCapY) === radius
      const onBottomCap = anchor.y >= bottomCapY
        && Math.hypot(anchor.x - centreX, anchor.y - bottomCapY) === radius
      expect(onFlat || onTopCap || onBottomCap).toBe(true)
    }
  })

  it('uses the visible rectangle, ellipse, diamond, and pill footprints for hit testing', () => {
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 100, height: 80 },
      { x: 10, y: 20 },
    )).toBe(true)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 100, height: 80, shape: 'circle' },
      { x: 10, y: 20 },
    )).toBe(false)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 100, height: 80, shape: 'circle' },
      { x: 60, y: 20 },
    )).toBe(true)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 100, height: 80, shape: 'diamond' },
      { x: 10, y: 20 },
    )).toBe(false)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 170, height: 84, shape: 'pill' },
      { x: 10, y: 20 },
    )).toBe(false)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 170, height: 84, shape: 'pill' },
      { x: 10, y: 62 },
    )).toBe(true)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 60, height: 140, shape: 'pill' },
      { x: 10, y: 20 },
    )).toBe(false)
    expect(connectorBoundsContainsPoint(
      { x: 10, y: 20, width: 60, height: 140, shape: 'pill' },
      { x: 40, y: 20 },
    )).toBe(true)
  })

  it('treats missing and invalid legacy offsets as the midpoint', () => {
    const bounds = { x: 0, y: 0, width: 100, height: 80 }
    expect(normalizeConnectorAnchorOffset(undefined)).toBe(0.5)
    expect(normalizeConnectorAnchorOffset(0.4)).toBe(0.5)
    expect(connectorAnchorPoint(bounds, 'left')).toEqual({ x: 0, y: 40, port: 'left', offset: 0.5 })
  })

  it('keeps the snap radius fixed in screen pixels at every zoom', () => {
    const anchors = connectorAnchors({ x: 0, y: 0, width: 100, height: 100 })
    const topMiddle = anchors.find((anchor) => anchor.port === 'top' && anchor.offset === 0.5)!

    expect(connectorSnapRadiusInWorld(1)).toBe(12)
    expect(connectorSnapRadiusInWorld(2)).toBe(6)
    expect(nearestConnectorAnchor([topMiddle], { x: 50, y: 11 }, 1)).toBe(topMiddle)
    expect(nearestConnectorAnchor([topMiddle], { x: 50, y: 13 }, 1)).toBeNull()
    expect(nearestConnectorAnchor([topMiddle], { x: 50, y: 5.5 }, 2)).toBe(topMiddle)
    expect(nearestConnectorAnchor([topMiddle], { x: 50, y: 6.5 }, 2)).toBeNull()
  })

  it('can compare projected coordinates for pitched or perspective cameras', () => {
    const anchor = { x: 50, y: 0, port: 'top' as const, offset: 0.5 as const }
    const project = ({ x, y }: { x: number; y: number }) => ({ x: x * 2, y: y * 0.5 })

    expect(nearestConnectorAnchorInScreenSpace([anchor], { x: 111, y: 0 }, project)).toBe(anchor)
    expect(nearestConnectorAnchorInScreenSpace([anchor], { x: 113, y: 0 }, project)).toBeNull()
  })
})

describe('connector snapping preferences', () => {
  it('defaults orthogonal elbow snapping on and normalizes saved values', () => {
    expect(DEFAULT_CONNECTOR_SNAPPING_PREFERENCES).toEqual({ orthogonal: true })
    expect(normalizeConnectorSnappingPreferences({})).toEqual({ orthogonal: true })
    expect(normalizeConnectorSnappingPreferences({ orthogonal: false })).toEqual({ orthogonal: false })
  })

  it('persists the preference and safely handles absent or malformed storage', () => {
    const values = new Map<string, string>()
    const storage = {
      getItem: (key: string) => values.get(key) || null,
      setItem: (key: string, value: string) => { values.set(key, value) },
    }

    expect(readConnectorSnappingPreferences(storage)).toEqual({ orthogonal: true })
    writeConnectorSnappingPreferences({ orthogonal: false }, storage)
    expect(values.has(CONNECTOR_SNAPPING_STORAGE_KEY)).toBe(true)
    expect(readConnectorSnappingPreferences(storage)).toEqual({ orthogonal: false })
    values.set(CONNECTOR_SNAPPING_STORAGE_KEY, '{bad json')
    expect(readConnectorSnappingPreferences(storage)).toEqual({ orthogonal: true })
  })

  it('names persisted preferences per user', () => {
    expect(connectorSnappingStorageKey('user-1')).toBe(`${CONNECTOR_SNAPPING_STORAGE_KEY}:user-1`)
    expect(connectorSnappingStorageKey()).toBe(CONNECTOR_SNAPPING_STORAGE_KEY)
  })
})
