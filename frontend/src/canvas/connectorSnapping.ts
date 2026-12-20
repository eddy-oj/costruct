import type { CanvasEdgeAnchorOffset } from '../types'

export type ConnectorPort = 'top' | 'right' | 'bottom' | 'left'

export interface ConnectorPoint {
  x: number
  y: number
}

export interface ConnectorAnchorBounds {
  x: number
  y: number
  width: number
  height: number
  node_type?: string
  shape?: 'rectangle' | 'circle' | 'diamond' | 'pill'
}

export interface ConnectorAnchor extends ConnectorPoint {
  port: ConnectorPort
  offset: CanvasEdgeAnchorOffset
}

export interface ConnectorSnappingPreferences {
  orthogonal: boolean
}

export const CONNECTOR_ANCHOR_OFFSETS = [0.25, 0.5, 0.75] as const satisfies readonly CanvasEdgeAnchorOffset[]
export const CONNECTOR_PORTS = ['top', 'right', 'bottom', 'left'] as const satisfies readonly ConnectorPort[]
export const CONNECTOR_SNAP_RADIUS_PX = 12
export const CONNECTOR_SNAPPING_STORAGE_KEY = 'costruct:connector-snapping'

export const connectorSnappingStorageKey = (userId?: string) => userId
  ? `${CONNECTOR_SNAPPING_STORAGE_KEY}:${userId}`
  : CONNECTOR_SNAPPING_STORAGE_KEY

export const DEFAULT_CONNECTOR_SNAPPING_PREFERENCES: ConnectorSnappingPreferences = {
  orthogonal: true,
}

export function normalizeConnectorAnchorOffset(value: unknown): CanvasEdgeAnchorOffset {
  return value === 0.25 || value === 0.75 ? value : 0.5
}

function rectangularAnchorPoint(
  bounds: ConnectorAnchorBounds,
  port: ConnectorPort,
  offset: CanvasEdgeAnchorOffset,
): ConnectorPoint {
  if (port === 'top') return { x: bounds.x + bounds.width * offset, y: bounds.y }
  if (port === 'right') return { x: bounds.x + bounds.width, y: bounds.y + bounds.height * offset }
  if (port === 'bottom') return { x: bounds.x + bounds.width * offset, y: bounds.y + bounds.height }
  return { x: bounds.x, y: bounds.y + bounds.height * offset }
}

function ellipticalAnchorPoint(
  bounds: ConnectorAnchorBounds,
  port: ConnectorPort,
  offset: CanvasEdgeAnchorOffset,
): ConnectorPoint {
  const radiusX = Math.max(0, bounds.width / 2)
  const radiusY = Math.max(0, bounds.height / 2)
  const centreX = bounds.x + radiusX
  const centreY = bounds.y + radiusY
  if (!radiusX || !radiusY) return rectangularAnchorPoint(bounds, port, offset)

  if (port === 'top' || port === 'bottom') {
    const x = bounds.x + bounds.width * offset
    const normalizedX = (x - centreX) / radiusX
    const yDistance = radiusY * Math.sqrt(Math.max(0, 1 - normalizedX * normalizedX))
    return { x, y: centreY + (port === 'bottom' ? yDistance : -yDistance) }
  }

  const y = bounds.y + bounds.height * offset
  const normalizedY = (y - centreY) / radiusY
  const xDistance = radiusX * Math.sqrt(Math.max(0, 1 - normalizedY * normalizedY))
  return { x: centreX + (port === 'right' ? xDistance : -xDistance), y }
}

function capsuleAnchorPoint(
  bounds: ConnectorAnchorBounds,
  port: ConnectorPort,
  offset: CanvasEdgeAnchorOffset,
): ConnectorPoint {
  const width = Math.max(0, bounds.width)
  const height = Math.max(0, bounds.height)
  const radius = Math.min(width, height) / 2
  if (!radius) return rectangularAnchorPoint(bounds, port, offset)

  const centreX = bounds.x + width / 2
  const centreY = bounds.y + height / 2
  if (width >= height) {
    const leftCapX = bounds.x + radius
    const rightCapX = bounds.x + width - radius
    if (port === 'top' || port === 'bottom') {
      const x = bounds.x + width * offset
      const capX = x < leftCapX ? leftCapX : x > rightCapX ? rightCapX : null
      const yDistance = capX == null
        ? radius
        : Math.sqrt(Math.max(0, radius * radius - (x - capX) * (x - capX)))
      return { x, y: centreY + (port === 'bottom' ? yDistance : -yDistance) }
    }

    const y = bounds.y + height * offset
    const xDistance = Math.sqrt(Math.max(0, radius * radius - (y - centreY) * (y - centreY)))
    return { x: (port === 'right' ? rightCapX + xDistance : leftCapX - xDistance), y }
  }

  const topCapY = bounds.y + radius
  const bottomCapY = bounds.y + height - radius
  if (port === 'left' || port === 'right') {
    const y = bounds.y + height * offset
    const capY = y < topCapY ? topCapY : y > bottomCapY ? bottomCapY : null
    const xDistance = capY == null
      ? radius
      : Math.sqrt(Math.max(0, radius * radius - (y - capY) * (y - capY)))
    return { x: centreX + (port === 'right' ? xDistance : -xDistance), y }
  }

  const x = bounds.x + width * offset
  const yDistance = Math.sqrt(Math.max(0, radius * radius - (x - centreX) * (x - centreX)))
  return { x, y: (port === 'bottom' ? bottomCapY + yDistance : topCapY - yDistance) }
}

function diamondAnchorPoint(
  bounds: ConnectorAnchorBounds,
  port: ConnectorPort,
  offset: CanvasEdgeAnchorOffset,
): ConnectorPoint {
  const radiusX = Math.max(0, bounds.width / 2)
  const radiusY = Math.max(0, bounds.height / 2)
  const centreX = bounds.x + radiusX
  const centreY = bounds.y + radiusY
  if (!radiusX || !radiusY) return rectangularAnchorPoint(bounds, port, offset)
  // Each cardinal port owns the half-perimeter around its vertex. Narrowing
  // the axis range avoids adjacent port groups collapsing onto the same four
  // diagonal midpoints, so gateways retain twelve distinct anchors.
  const axisOffset = 0.25 + offset * 0.5

  if (port === 'top' || port === 'bottom') {
    const x = bounds.x + bounds.width * axisOffset
    const yDistance = radiusY * (1 - Math.min(1, Math.abs(x - centreX) / radiusX))
    return { x, y: centreY + (port === 'bottom' ? yDistance : -yDistance) }
  }

  const y = bounds.y + bounds.height * axisOffset
  const xDistance = radiusX * (1 - Math.min(1, Math.abs(y - centreY) / radiusY))
  return { x: centreX + (port === 'right' ? xDistance : -xDistance), y }
}

export function connectorAnchorPoint(
  bounds: ConnectorAnchorBounds,
  port: ConnectorPort,
  requestedOffset?: number,
): ConnectorAnchor {
  const offset = normalizeConnectorAnchorOffset(requestedOffset)
  const circular = bounds.shape === 'circle' || bounds.node_type === 'circle'
  const diamond = bounds.shape === 'diamond' || bounds.node_type === 'bpmnGateway'
  const pill = bounds.shape === 'pill'
  const point = diamond
    ? diamondAnchorPoint(bounds, port, offset)
    : circular
    ? ellipticalAnchorPoint(bounds, port, offset)
    : pill
    ? capsuleAnchorPoint(bounds, port, offset)
    : rectangularAnchorPoint(bounds, port, offset)
  return { ...point, port, offset }
}

/** Test the visible connector footprint rather than only its bounding box. */
export function connectorBoundsContainsPoint(
  bounds: ConnectorAnchorBounds,
  point: ConnectorPoint,
): boolean {
  const width = Math.max(0, bounds.width)
  const height = Math.max(0, bounds.height)
  const localX = point.x - bounds.x
  const localY = point.y - bounds.y
  if (localX < 0 || localX > width || localY < 0 || localY > height) return false

  const circular = bounds.shape === 'circle' || bounds.node_type === 'circle'
  const diamond = bounds.shape === 'diamond' || bounds.node_type === 'bpmnGateway'
  if (circular) {
    const radiusX = width / 2
    const radiusY = height / 2
    if (!radiusX || !radiusY) return true
    const normalizedX = (localX - radiusX) / radiusX
    const normalizedY = (localY - radiusY) / radiusY
    return normalizedX * normalizedX + normalizedY * normalizedY <= 1 + Number.EPSILON
  }
  if (diamond) {
    const radiusX = width / 2
    const radiusY = height / 2
    if (!radiusX || !radiusY) return true
    return Math.abs(localX - radiusX) / radiusX + Math.abs(localY - radiusY) / radiusY <= 1 + Number.EPSILON
  }
  if (bounds.shape === 'pill') {
    const radius = Math.min(width, height) / 2
    if (!radius) return true
    if (width >= height) {
      const centreY = height / 2
      const capX = localX < radius ? radius : localX > width - radius ? width - radius : null
      return capX == null || Math.hypot(localX - capX, localY - centreY) <= radius + Number.EPSILON
    }
    const centreX = width / 2
    const capY = localY < radius ? radius : localY > height - radius ? height - radius : null
    return capY == null || Math.hypot(localX - centreX, localY - capY) <= radius + Number.EPSILON
  }
  return true
}

export function connectorAnchors(bounds: ConnectorAnchorBounds): ConnectorAnchor[] {
  return CONNECTOR_PORTS.flatMap((port) => CONNECTOR_ANCHOR_OFFSETS.map((offset) => connectorAnchorPoint(bounds, port, offset)))
}

export function connectorSnapRadiusInWorld(
  screenPixelsPerWorldUnit: number,
  radiusPx = CONNECTOR_SNAP_RADIUS_PX,
): number {
  const scale = Math.abs(screenPixelsPerWorldUnit)
  return Math.max(0, radiusPx) / Math.max(scale, Number.EPSILON)
}

/**
 * Finds the closest anchor using a pixel radius while the supplied point and
 * anchors remain in world coordinates. The scale keeps the perceived snap
 * distance fixed as the canvas zoom changes.
 */
export function nearestConnectorAnchor(
  anchors: readonly ConnectorAnchor[],
  point: ConnectorPoint,
  screenPixelsPerWorldUnit = 1,
  radiusPx = CONNECTOR_SNAP_RADIUS_PX,
): ConnectorAnchor | null {
  const radiusInWorld = connectorSnapRadiusInWorld(screenPixelsPerWorldUnit, radiusPx)
  let nearest: ConnectorAnchor | null = null
  let nearestDistance = radiusInWorld
  for (const anchor of anchors) {
    const distance = Math.hypot(anchor.x - point.x, anchor.y - point.y)
    if (distance > nearestDistance) continue
    nearest = anchor
    nearestDistance = distance
  }
  return nearest
}

/** Uses a camera projector when pitch or perspective makes zoom alone insufficient. */
export function nearestConnectorAnchorInScreenSpace(
  anchors: readonly ConnectorAnchor[],
  pointerScreen: ConnectorPoint,
  projectToScreen: (point: ConnectorPoint) => ConnectorPoint,
  radiusPx = CONNECTOR_SNAP_RADIUS_PX,
): ConnectorAnchor | null {
  let nearest: ConnectorAnchor | null = null
  let nearestDistance = Math.max(0, radiusPx)
  for (const anchor of anchors) {
    const projected = projectToScreen(anchor)
    const distance = Math.hypot(projected.x - pointerScreen.x, projected.y - pointerScreen.y)
    if (distance > nearestDistance) continue
    nearest = anchor
    nearestDistance = distance
  }
  return nearest
}

export function normalizeConnectorSnappingPreferences(value: unknown): ConnectorSnappingPreferences {
  const candidate = value && typeof value === 'object'
    ? value as Partial<ConnectorSnappingPreferences>
    : {}
  return {
    orthogonal: typeof candidate.orthogonal === 'boolean'
      ? candidate.orthogonal
      : DEFAULT_CONNECTOR_SNAPPING_PREFERENCES.orthogonal,
  }
}

export function readConnectorSnappingPreferences(
  storage: Pick<Storage, 'getItem'> = localStorage,
  storageKey = CONNECTOR_SNAPPING_STORAGE_KEY,
): ConnectorSnappingPreferences {
  try {
    const stored = storage.getItem(storageKey)
    return stored
      ? normalizeConnectorSnappingPreferences(JSON.parse(stored))
      : { ...DEFAULT_CONNECTOR_SNAPPING_PREFERENCES }
  } catch {
    return { ...DEFAULT_CONNECTOR_SNAPPING_PREFERENCES }
  }
}

export function writeConnectorSnappingPreferences(
  preferences: ConnectorSnappingPreferences,
  storage: Pick<Storage, 'setItem'> = localStorage,
  storageKey = CONNECTOR_SNAPPING_STORAGE_KEY,
) {
  try {
    storage.setItem(storageKey, JSON.stringify(normalizeConnectorSnappingPreferences(preferences)))
  } catch {
    // The preference remains active for this session if browser storage is unavailable.
  }
}
