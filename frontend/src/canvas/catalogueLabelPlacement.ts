import type { CanvasNode } from '../types'

export type CatalogueLabelAnchor = 'center' | 'top' | 'top-left' | 'top-right' | 'bottom' | 'left' | 'right' | 'free'

export interface CatalogueLabelPlacement {
  anchor: CatalogueLabelAnchor
  offsetX?: number
  offsetY?: number
  rotation?: number
}

export const CATALOGUE_LABEL_SNAP_PX = 42
export const MAX_FREE_CATALOGUE_LABEL_GAP = 120

const STANDALONE_NAMEPLATE_ANCHORS = new Set(['bottom', 'top', 'left', 'right', 'free'])

/** Catalogue items already render their icon and caption as one movable group. */
export function usesStandaloneNodeNameplate(anchor: unknown, catalogueItem: boolean, nodeType?: CanvasNode['node_type']): boolean {
  if (catalogueItem) return false
  const resolvedAnchor = String(anchor || '')
  // Shape and container nameplates can be dragged through every sticky
  // placement. Keep rendering them after a corner/centre snap so they remain
  // independently draggable instead of turning into inert in-shape text.
  if ((nodeType === 'rect' || nodeType === 'container') && ['center', 'top-left', 'top-right'].includes(resolvedAnchor)) return true
  return STANDALONE_NAMEPLATE_ANCHORS.has(resolvedAnchor)
}

const finite = (value: unknown, fallback = 0) => Number.isFinite(Number(value)) ? Number(value) : fallback
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))

export function catalogueLabelPlacement(node: CanvasNode): CatalogueLabelPlacement {
  const anchor = node.label.anchor === 'inside' ? 'center' : node.label.anchor
  if (anchor === 'top' || anchor === 'top-left' || anchor === 'top-right' || anchor === 'bottom' || anchor === 'left' || anchor === 'right' || anchor === 'free' || anchor === 'center') {
    const placement: CatalogueLabelPlacement = {
      anchor,
      rotation: finite(node.label.rotation, anchor === 'left' ? -Math.PI / 2 : anchor === 'right' ? Math.PI / 2 : 0),
    }
    if (anchor === 'free') {
      placement.offsetX = finite(node.label.offsetX)
      placement.offsetY = finite(node.label.offsetY)
    }
    return placement
  }
  return { anchor: 'center', rotation: 0 }
}

/** Keep freely positioned label/icon groups over or reasonably close to their node. */
export function clampFreeCatalogueLabel(node: CanvasNode, placement: CatalogueLabelPlacement): CatalogueLabelPlacement {
  if (placement.anchor !== 'free') return placement
  const centerX = node.x + node.width / 2
  const centerY = node.y + node.height / 2
  const requestedX = centerX + finite(placement.offsetX)
  const requestedY = centerY + finite(placement.offsetY)
  const nearestX = clamp(requestedX, node.x, node.x + node.width)
  const nearestY = clamp(requestedY, node.y, node.y + node.height)
  const outsideX = requestedX - nearestX
  const outsideY = requestedY - nearestY
  const gap = Math.hypot(outsideX, outsideY)
  if (gap <= MAX_FREE_CATALOGUE_LABEL_GAP) return { ...placement, offsetX: requestedX - centerX, offsetY: requestedY - centerY }
  const scale = MAX_FREE_CATALOGUE_LABEL_GAP / gap
  return {
    ...placement,
    offsetX: nearestX + outsideX * scale - centerX,
    offsetY: nearestY + outsideY * scale - centerY,
  }
}

export function catalogueLabelLocalPosition(
  node: Pick<CanvasNode, 'width' | 'height'>,
  placement: CatalogueLabelPlacement,
  group: { width: number; height: number },
) {
  const padding = 9
  const center = { x: node.width / 2, y: node.height / 2 }
  if (placement.anchor === 'free') return {
    x: center.x + finite(placement.offsetX),
    y: center.y + finite(placement.offsetY),
    rotation: finite(placement.rotation),
  }
  if (placement.anchor === 'top-left') return {
    x: Math.min(center.x, padding + group.width / 2),
    y: Math.min(center.y, padding + group.height / 2),
    rotation: 0,
  }
  if (placement.anchor === 'top-right') return {
    x: Math.max(center.x, node.width - padding - group.width / 2),
    y: Math.min(center.y, padding + group.height / 2),
    rotation: 0,
  }
  if (placement.anchor === 'top') return { x: center.x, y: Math.min(center.y, padding + group.height / 2), rotation: 0 }
  if (placement.anchor === 'bottom') return { x: center.x, y: Math.max(center.y, node.height - padding - group.height / 2), rotation: 0 }
  if (placement.anchor === 'left') return { x: Math.min(center.x, padding + group.height / 2), y: center.y, rotation: -Math.PI / 2 }
  if (placement.anchor === 'right') return { x: Math.max(center.x, node.width - padding - group.height / 2), y: center.y, rotation: Math.PI / 2 }
  return { ...center, rotation: 0 }
}

/** Whether the rendered nameplate box crosses the node's own extents.
 * Rectangles keep their draggable labels inside for sticky placements, while
 * ordinary top/bottom/side nameplates are deliberately outside. */
export function standaloneNodeNameplateIsOutside(
  node: Pick<CanvasNode, 'node_type' | 'width' | 'height' | 'label'>,
  group: { width: number; height: number },
) {
  const placement = catalogueLabelPlacement(node as CanvasNode)
  let local: { x: number; y: number; rotation: number }
  if (node.node_type === 'rect') {
    local = catalogueLabelLocalPosition(node, placement, group)
  } else if (placement.anchor === 'free') {
    local = {
      x: node.width / 2 + finite(placement.offsetX),
      y: node.height / 2 + finite(placement.offsetY),
      rotation: finite(placement.rotation),
    }
  } else if (placement.anchor === 'center') {
    local = { x: node.width / 2, y: node.height / 2, rotation: finite(placement.rotation) }
  } else {
    return true
  }
  const cosine = Math.abs(Math.cos(local.rotation))
  const sine = Math.abs(Math.sin(local.rotation))
  const halfWidth = (cosine * group.width + sine * group.height) / 2
  const halfHeight = (sine * group.width + cosine * group.height) / 2
  return (
    local.x - halfWidth < 0
    || local.y - halfHeight < 0
    || local.x + halfWidth > node.width
    || local.y + halfHeight > node.height
  )
}

interface ProjectedPoint { x: number; y: number; visible?: boolean }

/** Resolve a screen drag point to a sticky anchor or a persisted free offset. */
export function catalogueLabelPlacementAtScreenPoint(
  node: CanvasNode,
  point: { x: number; y: number },
  project: (x: number, y: number) => ProjectedPoint,
  unproject: (point: { x: number; y: number }) => { x: number; y: number } | null,
  snapDistance = CATALOGUE_LABEL_SNAP_PX,
): CatalogueLabelPlacement {
  const centerX = node.x + node.width / 2
  const centerY = node.y + node.height / 2
  const candidates: Array<{ anchor: Exclude<CatalogueLabelAnchor, 'free'>; x: number; y: number }> = [
    { anchor: 'center', x: centerX, y: centerY },
    { anchor: 'top-left', x: node.x, y: node.y },
    { anchor: 'top', x: centerX, y: node.y },
    { anchor: 'top-right', x: node.x + node.width, y: node.y },
    { anchor: 'bottom', x: centerX, y: node.y + node.height },
    { anchor: 'left', x: node.x, y: centerY },
    { anchor: 'right', x: node.x + node.width, y: centerY },
  ]
  let nearest: { anchor: Exclude<CatalogueLabelAnchor, 'free'>; distance: number } | null = null
  for (const candidate of candidates) {
    const projected = project(candidate.x, candidate.y)
    if (projected.visible === false) continue
    const distance = Math.hypot(point.x - projected.x, point.y - projected.y)
    if (!nearest || distance < nearest.distance) nearest = { anchor: candidate.anchor, distance }
  }
  if (nearest && nearest.distance <= snapDistance) return {
    anchor: nearest.anchor,
    rotation: nearest.anchor === 'left' ? -Math.PI / 2 : nearest.anchor === 'right' ? Math.PI / 2 : 0,
  }
  const world = unproject(point)
  if (!world) return catalogueLabelPlacement(node)
  return clampFreeCatalogueLabel(node, {
    anchor: 'free',
    offsetX: world.x - centerX,
    offsetY: world.y - centerY,
    rotation: catalogueLabelPlacement(node).rotation,
  })
}
