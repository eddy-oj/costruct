import type { CanvasNode, CanvasTitleBadge, CanvasTitleBadgeShape } from '../types'

/**
 * A title badge is a small coloured marker drawn on the same line as a card
 * title, such as a principle number or a "SECTION 1" tag. It belongs to the
 * card itself (stored in `label.titleBadge`), so it moves, copies and exports
 * with the card. Kept free of Pixi so the canvas, the SVG/PDF export and the
 * tests share one set of layout rules.
 */

export const TITLE_BADGE_SHAPES: readonly CanvasTitleBadgeShape[] = ['square', 'circle', 'pill']
export const MAX_TITLE_BADGE_LENGTH = 24
export const DEFAULT_TITLE_BADGE_FILL = '#1b2f52'
export const DEFAULT_TITLE_BADGE_TEXT_COLOR = '#92afff'

export const TITLE_BADGE_SHAPE_LABELS: Record<CanvasTitleBadgeShape, string> = {
  square: 'Square',
  circle: 'Circle',
  pill: 'Tag',
}

const HEX_COLOUR = /^#[0-9a-f]{6}$/i

function validColour(value: unknown, fallback: string) {
  return typeof value === 'string' && HEX_COLOUR.test(value.trim()) ? value.trim().toLowerCase() : fallback
}

export function normalizeTitleBadgeShape(value: unknown): CanvasTitleBadgeShape {
  return TITLE_BADGE_SHAPES.includes(value as CanvasTitleBadgeShape) ? value as CanvasTitleBadgeShape : 'square'
}

export function normalizeTitleBadgeText(value: unknown): string {
  return String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, MAX_TITLE_BADGE_LENGTH)
}

/** Only plain cards draw a title badge: rectangles and circles with their own title. */
export function nodeSupportsTitleBadge(node: Pick<CanvasNode, 'node_type' | 'payload'>): boolean {
  if (node.payload?.canvasCustomShape === true) return false
  return node.node_type === 'rect' || node.node_type === 'circle'
}

/** The badge to draw, or null when the card has none or its value is unusable. */
export function nodeTitleBadge(node: Pick<CanvasNode, 'label'>): CanvasTitleBadge | null {
  const raw = node.label?.titleBadge as unknown
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const value = raw as Record<string, unknown>
  const text = normalizeTitleBadgeText(value.text)
  if (!text) return null
  return {
    text,
    shape: normalizeTitleBadgeShape(value.shape),
    fill: validColour(value.fill, DEFAULT_TITLE_BADGE_FILL),
    textColor: validColour(value.textColor, DEFAULT_TITLE_BADGE_TEXT_COLOR),
  }
}

export function defaultTitleBadge(text = '1', overrides: Partial<CanvasTitleBadge> = {}): CanvasTitleBadge {
  return {
    text: normalizeTitleBadgeText(text) || '1',
    shape: normalizeTitleBadgeShape(overrides.shape),
    fill: validColour(overrides.fill, DEFAULT_TITLE_BADGE_FILL),
    textColor: validColour(overrides.textColor, DEFAULT_TITLE_BADGE_TEXT_COLOR),
  }
}

export interface TitleBadgeMetrics {
  /** Badge box size in board pixels. */
  width: number
  height: number
  radius: number
  fontSize: number
  /** Space between the badge and the title text. */
  gap: number
  /** Total width reserved in front of the title: badge plus gap. */
  room: number
}

/**
 * Sizes the badge from the title size so it always sits level with the first
 * title line. Widths come from an estimate rather than a font measurement so
 * the live canvas and the exports agree.
 */
export function titleBadgeMetrics(badge: Pick<CanvasTitleBadge, 'text' | 'shape'>, titleFontSize: number): TitleBadgeMetrics {
  const titleSize = Math.max(8, Number(titleFontSize) || 16)
  const baseHeight = Math.max(18, Math.round(titleSize * 1.4))
  const fontSize = Math.max(9, Math.round(titleSize * (badge.shape === 'pill' ? .58 : .66)))
  const characterWidth = fontSize * (badge.shape === 'pill' ? .72 : .64)
  const textWidth = Math.ceil(badge.text.length * characterWidth)
  // A circle grows evenly so longer numbers stay round; squares and tags grow sideways.
  const height = badge.shape === 'circle' ? Math.max(baseHeight, textWidth + Math.round(fontSize * .9)) : baseHeight
  const width = badge.shape === 'pill'
    ? Math.max(height, textWidth + Math.round(height * .8))
    : Math.max(height, textWidth + Math.round(fontSize * .9))
  const radius = badge.shape === 'square' ? Math.round(height * .28) : height / 2
  const gap = Math.max(6, Math.round(titleSize * .5))
  return { width, height, radius, fontSize, gap, room: width + gap }
}

/** Returns a label with the badge set, or removed when `badge` is null. */
export function labelWithTitleBadge(label: CanvasNode['label'], badge: Partial<CanvasTitleBadge> | null): CanvasNode['label'] {
  const next = { ...label }
  if (!badge) {
    delete next.titleBadge
    return next
  }
  const current = nodeTitleBadge({ label }) || defaultTitleBadge()
  const text = badge.text === undefined ? current.text : normalizeTitleBadgeText(badge.text)
  if (!text) {
    delete next.titleBadge
    return next
  }
  next.titleBadge = {
    text,
    shape: badge.shape === undefined ? current.shape : normalizeTitleBadgeShape(badge.shape),
    fill: badge.fill === undefined ? current.fill : validColour(badge.fill, current.fill),
    textColor: badge.textColor === undefined ? current.textColor : validColour(badge.textColor, current.textColor),
  }
  return next
}

/**
 * Numbers cards in reading order: top row first, then left to right. Cards
 * whose tops are within half a card height count as the same row.
 */
export function readingOrder<T extends Pick<CanvasNode, 'id' | 'x' | 'y' | 'height'>>(nodes: readonly T[]): T[] {
  const sorted = [...nodes].sort((first, second) => first.y - second.y || first.x - second.x)
  const rows: T[][] = []
  for (const node of sorted) {
    const row = rows[rows.length - 1]
    if (row && Math.abs(node.y - row[0].y) <= Math.max(1, Math.min(node.height, row[0].height) / 2)) row.push(node)
    else rows.push([node])
  }
  return rows.flatMap((row) => row.sort((first, second) => first.x - second.x))
}
