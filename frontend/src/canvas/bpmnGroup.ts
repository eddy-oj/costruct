import type { CanvasNode } from '../types'
import { roundRectOutline, type OutlinePoint } from './nodeCardFeatures'
import { DEFAULT_BPMN_GROUP_FILL_OPACITY, type NodeColourDefaults } from './nodeColourDefaults'

/**
 * BPMN Group ("step box") notation. A group is drawing-only: a rounded
 * dash-dot frame over a translucent fill, with its step name (the BPMN
 * categoryValue) in the top-left corner. The fill is drawn separately from the
 * frame and stays see-through so lanes and edges still show. Only the border
 * band and label take pointer input, so the tasks, flows and canvas inside
 * stay reachable.
 */
export const BPMN_GROUP_DEFAULT_STROKE = 0x6366f1
export const BPMN_GROUP_CORNER_RADIUS = 12
export const BPMN_GROUP_STROKE_WIDTH = 2.5
export const BPMN_GROUP_HIT_BAND = 8
export const BPMN_GROUP_LABEL_FONT_SIZE = 13
export const BPMN_GROUP_LABEL_INSET = 10
/** Dash, gap, dot, gap: the BPMN 2.0 group border. */
export const BPMN_GROUP_DASH_PATTERN: readonly number[] = [12, 5, 2, 5]
// Earlier native rows stored the generic BPMN accent as their stroke.
const LEGACY_DEFAULT_STROKE = '#2647ff'

export interface BpmnGroupBox { x: number; y: number; width: number; height: number }

export function isBpmnGroupNode(node: Pick<CanvasNode, 'node_type'> | null | undefined): boolean {
  return node?.node_type === 'bpmnGroup'
}

/** The visible step name: the categoryValue value, else the label text. */
export function bpmnGroupStageName(node: Pick<CanvasNode, 'label' | 'payload'>): string {
  const value = node.payload?.bpmn_category_value
  if (typeof value === 'string' && value.trim()) return value.trim()
  const text = String(node.label?.text || '').trim()
  return text || 'Group'
}

function relativeLuminance(color: number) {
  const channel = (value: number) => {
    const scaled = value / 255
    return scaled <= 0.03928 ? scaled / 12.92 : ((scaled + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel((color >> 16) & 0xff) + 0.7152 * channel((color >> 8) & 0xff) + 0.0722 * channel(color & 0xff)
}

/** WCAG contrast ratio between two 0xRRGGBB colours (1 to 21). */
export function colorContrastRatio(a: number, b: number): number {
  const [lighter, darker] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x)
  return (lighter + 0.05) / (darker + 0.05)
}

const configuredHex = (value: unknown) => {
  const configured = typeof value === 'string' ? value.trim().toLowerCase() : ''
  return /^#[0-9a-f]{6}$/.test(configured) ? configured : ''
}
const hexNumber = (value: string) => Number.parseInt(value.slice(1), 16)

/**
 * A chosen colour wins; otherwise the project default, then the theme's group
 * accent. The creation-time accents count as automatic unless picked.
 */
export function bpmnGroupStrokeColor(node: Pick<CanvasNode, 'style'>, themeStroke = BPMN_GROUP_DEFAULT_STROKE, defaults?: NodeColourDefaults | null): number {
  const configured = configuredHex(node.style?.stroke)
  if (configured && (node.style?.strokeExplicit === true || (configured !== LEGACY_DEFAULT_STROKE && configured !== '#6366f1'))) return hexNumber(configured)
  const projectStroke = configuredHex(defaults?.bpmnGroup?.stroke)
  return projectStroke ? hexNumber(projectStroke) : themeStroke
}

/**
 * The group's translucent fill. White is the automatic marker written for new
 * BPMN rows, so it never covers lanes unless the user picked it.
 */
export function bpmnGroupFillPaint(node: Pick<CanvasNode, 'style'>, themeFill: number, defaults?: NodeColourDefaults | null): { color: number; alpha: number } {
  const configured = configuredHex(node.style?.fill)
  const projectFill = configuredHex(defaults?.bpmnGroup?.fill)
  const color = configured && (node.style?.fillExplicit === true || configured !== '#ffffff')
    ? hexNumber(configured)
    : projectFill ? hexNumber(projectFill) : themeFill
  const own = Number.parseFloat(String(node.style?.fillOpacity))
  const alpha = Number.isFinite(own) ? own : defaults?.bpmnGroup?.fillOpacity ?? DEFAULT_BPMN_GROUP_FILL_OPACITY
  return { color, alpha: Math.min(1, Math.max(0, alpha)) }
}

/** A picked or project text colour; null keeps the contrast-derived colour. */
export function bpmnGroupConfiguredTextColor(node: Pick<CanvasNode, 'style'>, defaults?: NodeColourDefaults | null): number | null {
  const configured = configuredHex(node.style?.textColor)
  if (configured && node.style?.textColorExplicit === true) return hexNumber(configured)
  const projectText = configuredHex(defaults?.bpmnGroup?.textColor)
  return projectText ? hexNumber(projectText) : null
}

/** Minimum contrast for the step label against its pill. */
export const BPMN_GROUP_LABEL_MIN_CONTRAST = 4.5

/**
 * Label text colour: the frame colour when it reads on the pill, else the
 * first readable fallback, else whichever candidate contrasts most.
 */
export function bpmnGroupLabelTextColor(stroke: number, surface: number, readable: readonly number[] = []): number {
  const candidates = [stroke, ...readable, 0x000000, 0xffffff]
  const passing = candidates.find((color) => colorContrastRatio(color, surface) >= BPMN_GROUP_LABEL_MIN_CONTRAST)
  if (passing !== undefined) return passing
  return candidates.reduce((best, color) => colorContrastRatio(color, surface) > colorContrastRatio(best, surface) ? color : best)
}

/** Approximate label box, inside the top-left corner, used for hit testing. */
export function bpmnGroupLabelBox(width: number, height: number, text: string, fontSize = BPMN_GROUP_LABEL_FONT_SIZE): BpmnGroupBox {
  const inset = BPMN_GROUP_LABEL_INSET
  const textWidth = Math.ceil(Math.max(1, text.length) * fontSize * 0.62) + 12
  return {
    x: inset - 4,
    y: inset - 4,
    width: Math.max(0, Math.min(Math.max(0, width - inset * 2) + 8, textWidth)),
    height: Math.max(0, Math.min(Math.max(0, height - inset * 2) + 8, Math.ceil(fontSize * 1.3) + 8)),
  }
}

/** True on the border band (inside or just outside) or on the step label. */
export function bpmnGroupContainsPoint(width: number, height: number, label: BpmnGroupBox, x: number, y: number, band = BPMN_GROUP_HIT_BAND): boolean {
  if (x < -band || y < -band || x > width + band || y > height + band) return false
  if (x <= band || y <= band || x >= width - band || y >= height - band) return true
  return x >= label.x && x <= label.x + label.width && y >= label.y && y <= label.y + label.height
}

/** Pixi-compatible hit area for a group frame in local coordinates. */
export function bpmnGroupHitArea(width: number, height: number, label: BpmnGroupBox) {
  return { contains: (x: number, y: number) => bpmnGroupContainsPoint(width, height, label, x, y) }
}

/** Split a closed outline into drawn pieces following a repeating pattern. */
export function patternClosedOutline(points: readonly OutlinePoint[], pattern: readonly number[]): OutlinePoint[][] {
  const steps = pattern.filter((value) => Number.isFinite(value) && value > 0)
  if (points.length < 2 || steps.length < 2) return []
  const closed = [...points, points[0]]
  const pieces: OutlinePoint[][] = []
  // Even pattern positions draw; odd positions are gaps.
  let index = 0
  let remaining = steps[0]
  let current: OutlinePoint[] | null = [closed[0]]
  for (let segment = 1; segment < closed.length; segment++) {
    let from = closed[segment - 1]
    const to = closed[segment]
    let length = Math.hypot(to.x - from.x, to.y - from.y)
    while (length > 1e-9) {
      const step = Math.min(remaining, length)
      const t = step / length
      const point = { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t }
      current?.push(point)
      from = point
      length -= step
      remaining -= step
      if (remaining > 1e-9) continue
      if (current && current.length > 1) pieces.push(current)
      index = (index + 1) % steps.length
      remaining = steps[index]
      current = index % 2 === 0 ? [point] : null
    }
  }
  if (current && current.length > 1) pieces.push(current)
  return pieces
}

export function bpmnGroupBorderPieces(width: number, height: number): OutlinePoint[][] {
  return patternClosedOutline(roundRectOutline(width, height, BPMN_GROUP_CORNER_RADIUS), BPMN_GROUP_DASH_PATTERN)
}

export interface BpmnGroupFrameGraphics {
  moveTo(x: number, y: number): unknown
  lineTo(x: number, y: number): unknown
  stroke(style: { color: number; width: number; alpha: number; cap: 'round' }): unknown
}

/** Stroke the dash-dot frame. The frame never fills; the group fill is drawn separately. */
export function drawBpmnGroupFrame(graphics: BpmnGroupFrameGraphics, width: number, height: number, style: { color: number; width: number; alpha: number }) {
  for (const piece of bpmnGroupBorderPieces(width, height)) {
    graphics.moveTo(piece[0].x, piece[0].y)
    for (const point of piece.slice(1)) graphics.lineTo(point.x, point.y)
  }
  graphics.stroke({ ...style, cap: 'round' })
}

export interface BpmnGroupPillGraphics {
  roundRect(x: number, y: number, width: number, height: number, radius: number): unknown
  fill(style: { color: number; alpha: number }): unknown
  stroke(style: { color: number; width: number; alpha: number }): unknown
}

/**
 * The pill behind the step label, filled with the theme's label surface so the
 * name reads over any lane. A pinned label is more opaque and outlined.
 */
export function drawBpmnGroupLabelPill(graphics: BpmnGroupPillGraphics, box: BpmnGroupBox, { surface, stroke, pinned }: { surface: number; stroke: number; pinned: boolean }) {
  graphics.roundRect(box.x - 6, box.y - 3, box.width + 4, box.height + 6, 6)
  graphics.fill({ color: surface, alpha: pinned ? 0.94 : 0.85 })
  if (pinned) graphics.stroke({ color: stroke, width: 1, alpha: 0.55 })
}

/** The small bold step label inside the top-left corner. */
export function bpmnGroupLabelSpec(node: Pick<CanvasNode, 'label' | 'payload' | 'width' | 'height'>) {
  // Ordinary BPMN rows store 16px; a stage label is smaller unless changed.
  const configured = Number(node.label?.fontSize)
  const fontSize = Number.isFinite(configured) && configured > 0 && configured !== 16 ? configured : BPMN_GROUP_LABEL_FONT_SIZE
  const text = bpmnGroupStageName(node)
  return {
    text,
    fontSize,
    fontWeight: '700' as const,
    x: BPMN_GROUP_LABEL_INSET,
    y: BPMN_GROUP_LABEL_INSET - 2,
    wordWrapWidth: Math.max(28, node.width - BPMN_GROUP_LABEL_INSET * 2),
    hitBox: bpmnGroupLabelBox(node.width, node.height, text, fontSize),
  }
}

/** Screen gap kept above a step label while it is pinned to the viewport top. */
export const BPMN_GROUP_STICKY_SCREEN_INSET = 8

/**
 * Local y for a step label that follows vertical scrolling. While the group's
 * top edge is above the viewport, the label stays at the viewport top; it
 * stops at the group's bottom so it leaves with the box.
 */
export function bpmnGroupStickyLabelY({
  restingY,
  labelHeight,
  groupHeight,
  screenTop,
  screenBottom,
  viewportTop = 0,
  screenInset = BPMN_GROUP_STICKY_SCREEN_INSET,
}: {
  restingY: number
  labelHeight: number
  groupHeight: number
  /** Projected screen y of the group's top edge. */
  screenTop: number
  /** Projected screen y of the group's bottom edge. */
  screenBottom: number
  viewportTop?: number
  screenInset?: number
}): number {
  const scale = (screenBottom - screenTop) / Math.max(1e-9, groupHeight)
  if (!(scale > 0) || ![restingY, labelHeight, groupHeight, screenTop, screenBottom, viewportTop].every(Number.isFinite)) return restingY
  const pinnedY = (viewportTop + screenInset - screenTop) / scale
  const lowestY = Math.max(restingY, groupHeight - labelHeight - BPMN_GROUP_LABEL_INSET)
  return Math.min(lowestY, Math.max(restingY, pinnedY))
}

/** The label box moved to where the sticky label currently sits. */
export function bpmnGroupLabelBoxAt(box: BpmnGroupBox, labelY: number, restingY: number, shiftX = 0): BpmnGroupBox {
  return { ...box, x: box.x + shiftX, y: box.y + labelY - restingY }
}

export interface BpmnGroupScreenBox { minX: number; maxX: number; minY: number; maxY: number }

/**
 * Screen pixels to move a pinned step label right so it clears the pinned lane
 * headers that share the top of the viewport.
 */
export function bpmnGroupStickyLabelShift(label: BpmnGroupScreenBox, obstacles: Iterable<BpmnGroupScreenBox>, gap = BPMN_GROUP_STICKY_SCREEN_INSET): number {
  const sorted = [...obstacles].sort((a, b) => a.minX - b.minX)
  let shift = 0
  for (const obstacle of sorted) {
    const overlaps = label.minX + shift < obstacle.maxX + gap
      && label.maxX + shift > obstacle.minX
      && label.minY < obstacle.maxY
      && label.maxY > obstacle.minY
    if (overlaps) shift = obstacle.maxX + gap - label.minX
  }
  return Math.max(0, shift)
}
