import type { CanvasNode } from '../types'
import { contentLinks } from '../contentLinks'
import { CONTENT_LINK_CONTROL_RESERVED_WIDTH } from './contentLinkControl'

export const CANVAS_BADGE_ROLE = 'badge'

export type CanvasBadgeAnchor = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right' | 'free'

export interface CanvasBadgeMetadata {
  version: 1
  source: 'manual' | 'managed'
  anchor: CanvasBadgeAnchor
  sourceLabel?: string
}

const BADGE_SOURCE_TYPES = new Set<CanvasNode['node_type']>(['text', 'rect', 'circle', 'icon'])

export function isCanvasBadge(node: CanvasNode | null | undefined): boolean {
  return node?.payload.parentRelation === 'visual_attachment'
    && node.payload.attachmentRole === CANVAS_BADGE_ROLE
}

export function canBecomeCanvasBadge(node: CanvasNode | null | undefined): boolean {
  return Boolean(node && BADGE_SOURCE_TYPES.has(node.node_type) && !node.model_object_id && !node.locked && !node.hidden)
}

export function canvasBadgeMetadata(node: CanvasNode | null | undefined): CanvasBadgeMetadata | null {
  if (!isCanvasBadge(node)) return null
  const value = node?.payload.badge
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { version: 1, source: 'manual', anchor: 'free' }
  const badge = value as Record<string, unknown>
  const anchor = ['top-left', 'top-right', 'bottom-left', 'bottom-right', 'free'].includes(String(badge.anchor))
    ? badge.anchor as CanvasBadgeAnchor
    : 'free'
  return {
    version: 1,
    source: badge.source === 'managed' ? 'managed' : 'manual',
    anchor,
    ...(typeof badge.sourceLabel === 'string' && badge.sourceLabel.trim() ? { sourceLabel: badge.sourceLabel.trim().slice(0, 120) } : {}),
  }
}

export function canvasBadgePayload(payload: Record<string, unknown>, metadata: Partial<CanvasBadgeMetadata> = {}) {
  return {
    ...payload,
    parentRelation: 'visual_attachment',
    attachmentRole: CANVAS_BADGE_ROLE,
    badge: {
      version: 1,
      source: metadata.source === 'managed' ? 'managed' : 'manual',
      anchor: metadata.anchor || 'free',
      ...(metadata.sourceLabel ? { sourceLabel: metadata.sourceLabel } : {}),
    },
  }
}

export function clearCanvasBadgePayload(payload: Record<string, unknown>) {
  const next = { ...payload }
  delete next.parentRelation
  delete next.attachmentRole
  delete next.badge
  return next
}

function builtInStatusLayout(node: CanvasNode) {
  const raw = node.payload.presentationStatus
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const status = raw as Record<string, unknown>
  const label = String(status.label || '').trim().slice(0, 40)
  if (!label) return null
  const placement = ['top-left', 'top-right', 'bottom-left', 'bottom-right'].includes(String(status.placement))
    ? String(status.placement)
    : 'bottom-left'
  return { label, placement, fontSize: Math.max(14, Math.min(24, Number(status.fontSize) || 14)) }
}

function bottomBadgePosition(parent: CanvasNode, slot: number, width: number, height: number) {
  const gap = 6
  const inset = 8
  const status = builtInStatusLayout(parent)
  const hasLinks = contentLinks(parent).length > 0
  const statusAvailableWidth = Math.max(24, parent.width - (hasLinks ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 16))
  const statusWidth = status
    ? Math.min(statusAvailableWidth, Math.max(48, status.label.length * status.fontSize * .56 + 18))
    : 0
  const leftReserve = status?.placement === 'bottom-left' ? statusWidth + gap : 0
  const rightReserve = status?.placement === 'bottom-right'
    ? statusWidth + gap + (hasLinks ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : inset)
    : hasLinks ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 0
  const availableWidth = Math.max(width, parent.width - inset * 2 - leftReserve - rightReserve)
  const columns = Math.max(1, Math.floor((availableWidth + gap) / (width + gap)))
  const column = slot % columns
  const row = Math.floor(slot / columns)
  return {
    x: parent.x + inset + leftReserve + column * (width + gap),
    y: parent.y + Math.max(5, parent.height - height - inset - row * (height + gap)),
  }
}

export function canvasBadgePosition(parent: CanvasNode, slot: number, width = 82, height = 24) {
  return bottomBadgePosition(parent, Math.max(0, Math.floor(slot)), width, height)
}

export function createCanvasBadgeNode(
  parent: CanvasNode,
  sortOrder: number,
  label = 'BADGE',
  existingBadges: readonly CanvasNode[] = [],
): CanvasNode {
  const width = 82
  const height = 24
  const anchoredBadges = existingBadges
    .filter((badge) => badge.parent_node_id === parent.id && canvasBadgeMetadata(badge)?.anchor === 'bottom-left')
    .sort((first, second) => first.sort_order - second.sort_order)
  const slot = anchoredBadges.length
  const position = canvasBadgePosition(parent, slot, width, height)
  return {
    id: crypto.randomUUID(),
    board_id: parent.board_id,
    node_type: 'rect',
    x: position.x,
    y: position.y,
    width,
    height,
    style: {
      fill: '#52606d', fillOpacity: 1,
      stroke: '#66717f', strokeOpacity: 1, strokeWidth: 1.2,
      textColor: '#ffffff', textOpacity: 1,
      cornerRadius: 'pill',
    },
    label: { text: label, anchor: 'inside', fontSize: 9, wrapText: false, textAlign: 'center', verticalAlign: 'middle' },
    layer_index: parent.layer_index,
    lift: Math.max(1, Number(parent.lift) + 1),
    parent_node_id: parent.id,
    locked: false,
    hidden: false,
    payload: canvasBadgePayload({}, { anchor: 'bottom-left' }),
    sort_order: sortOrder,
    revision: 0,
  }
}
