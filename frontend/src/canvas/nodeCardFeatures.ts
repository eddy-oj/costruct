import type { CanvasNode } from '../types'
import { contentLinks } from '../contentLinks'
import { CONTENT_LINK_CONTROL_BOTTOM_INSET } from './contentLinkControl'

/**
 * Card features for plain canvas items: a bold title, a smaller subtitle,
 * dashed or dotted borders and links listed on the card itself.
 * Kept free of Pixi so the rules can be tested and shared with exports.
 */

export type NodeFontWeight = 'normal' | 'bold'
export type NodeBorderStyle = 'solid' | 'dashed' | 'dotted'
export type NodeLinkDisplay = 'button' | 'list'

export const NODE_BORDER_STYLES: readonly NodeBorderStyle[] = ['solid', 'dashed', 'dotted']
export const SUBTITLE_SIZE_RATIO = 0.7
export const MIN_SUBTITLE_FONT_SIZE = 9
export const MAX_SUBTITLE_FONT_SIZE = 200
export const SUBTITLE_TEXT_ALPHA = 0.72
export const SUBTITLE_GAP_RATIO = 0.45
export const MAX_SUBTITLE_LENGTH = 400

export const LINK_LIST_ROW_HEIGHT = 34
export const LINK_LIST_ROW_GAP = 6
export const LINK_LIST_PADDING = 12
export const LINK_LIST_MIN_TITLE_SPACE = 52
export const LINK_LIST_MIN_WIDTH = 140

type LabelHolder = Pick<CanvasNode, 'label'>

export function nodeSupportsCardText(node: Pick<CanvasNode, 'node_type'>): boolean {
  return node.node_type === 'rect' || node.node_type === 'container' || node.node_type === 'circle' || node.node_type === 'text'
}

export function nodeSupportsSubtitle(node: Pick<CanvasNode, 'node_type' | 'label'>): boolean {
  if (node.node_type === 'container') return String(node.label.anchor || '') !== 'header'
  return node.node_type === 'rect' || node.node_type === 'circle'
}

export function nodeSupportsBorderStyle(node: Pick<CanvasNode, 'node_type' | 'payload'>): boolean {
  if (node.payload.canvasCustomShape === true) return false
  return ['rect', 'circle', 'container', 'icon', 'text', 'code'].includes(node.node_type)
}

export function nodeFontWeight(node: LabelHolder): NodeFontWeight {
  return node.label.fontWeight === 'bold' ? 'bold' : 'normal'
}

export function nodeFontWeightCss(node: LabelHolder, forceBold = false): '400' | '700' {
  return forceBold || nodeFontWeight(node) === 'bold' ? '700' : '400'
}

export function nodeSubtitle(node: LabelHolder): string {
  return typeof node.label.subtitle === 'string' ? node.label.subtitle.trim().slice(0, MAX_SUBTITLE_LENGTH) : ''
}

export function defaultSubtitleFontSize(titleFontSize: number): number {
  return Math.max(MIN_SUBTITLE_FONT_SIZE, Math.round(titleFontSize * SUBTITLE_SIZE_RATIO))
}

export function clampSubtitleFontSize(value: unknown, titleFontSize: number): number {
  const numeric = Number(value)
  if (!Number.isFinite(numeric) || numeric <= 0) return defaultSubtitleFontSize(titleFontSize)
  return Math.round(Math.max(MIN_SUBTITLE_FONT_SIZE, Math.min(MAX_SUBTITLE_FONT_SIZE, numeric)))
}

export function nodeSubtitleFontSize(node: LabelHolder, titleFontSize: number): number {
  return clampSubtitleFontSize(node.label.subtitleFontSize, titleFontSize)
}

export function nodeBorderStyle(node: Pick<CanvasNode, 'style'> & { payload?: CanvasNode['payload'] }): NodeBorderStyle {
  // A card whose model-explorer item has been deleted shows a dotted edge until someone relinks or removes it.
  if (node.payload?.linkedItemMissing === true) return 'dotted'
  const value = node.style.borderStyle
  return value === 'dashed' || value === 'dotted' ? value : 'solid'
}

/** Dash and gap lengths in canvas units for a border of the given width. */
export function borderDashPattern(style: NodeBorderStyle, strokeWidth: number): [number, number] | null {
  const width = Math.max(1, strokeWidth)
  if (style === 'dashed') return [Math.max(6, width * 5), Math.max(4, width * 3.5)]
  if (style === 'dotted') return [Math.max(1, width * .9), Math.max(3.5, width * 3)]
  return null
}

export interface OutlinePoint { x: number; y: number }

/** A closed outline of a rounded rectangle, sampled so curves can be dashed. */
export function roundRectOutline(width: number, height: number, radius: number, segmentsPerCorner = 8): OutlinePoint[] {
  const r = Math.max(0, Math.min(radius, width / 2, height / 2))
  if (r <= 0) return [{ x: 0, y: 0 }, { x: width, y: 0 }, { x: width, y: height }, { x: 0, y: height }]
  const corners: Array<[number, number, number]> = [
    [width - r, r, -Math.PI / 2],
    [width - r, height - r, 0],
    [r, height - r, Math.PI / 2],
    [r, r, Math.PI],
  ]
  const points: OutlinePoint[] = []
  for (const [cx, cy, start] of corners) {
    for (let step = 0; step <= segmentsPerCorner; step++) {
      const angle = start + (step / segmentsPerCorner) * (Math.PI / 2)
      points.push({ x: cx + Math.cos(angle) * r, y: cy + Math.sin(angle) * r })
    }
  }
  return points
}

export function ellipseOutline(width: number, height: number, segments = 72): OutlinePoint[] {
  return Array.from({ length: segments }, (_, index) => {
    const angle = (index / segments) * Math.PI * 2
    return { x: width / 2 + Math.cos(angle) * width / 2, y: height / 2 + Math.sin(angle) * height / 2 }
  })
}

/** Splits a closed outline into the visible pieces of a dash pattern. */
export function dashClosedOutline(points: OutlinePoint[], dash: number, gap: number): OutlinePoint[][] {
  if (points.length < 2 || dash <= 0) return []
  const closed = [...points, points[0]]
  const pieces: OutlinePoint[][] = []
  const period = dash + Math.max(0, gap)
  let distance = 0
  let current: OutlinePoint[] | null = [closed[0]]
  for (let index = 1; index < closed.length; index++) {
    const from = closed[index - 1]
    const to = closed[index]
    const length = Math.hypot(to.x - from.x, to.y - from.y)
    let travelled = 0
    while (travelled < length) {
      const phase = distance % period
      const drawing = phase < dash
      const untilSwitch = drawing ? dash - phase : period - phase
      const step = Math.min(untilSwitch, length - travelled)
      travelled += step
      distance += step
      const t = length ? travelled / length : 1
      const point = { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t }
      if (drawing) {
        current ||= []
        current.push(point)
        if (step === untilSwitch) {
          if (current.length > 1) pieces.push(current)
          current = null
        }
      } else if (step === untilSwitch) {
        current = [point]
      }
    }
  }
  if (current && current.length > 1) pieces.push(current)
  return pieces
}

export function nodeLinkDisplay(node: Pick<CanvasNode, 'payload'>): NodeLinkDisplay {
  return node.payload.linkDisplay === 'list' ? 'list' : 'button'
}

export interface LinkListRow { x: number; y: number; width: number; height: number }
export interface LinkListLayout { fits: boolean; rows: LinkListRow[]; reservedHeight: number }

/** Rows for links drawn along the bottom of a card, or fits=false when they would crowd the title. */
export function linkListLayout(node: Pick<CanvasNode, 'width' | 'height'>, linkCount: number): LinkListLayout {
  if (linkCount <= 0) return { fits: false, rows: [], reservedHeight: 0 }
  const listHeight = linkCount * LINK_LIST_ROW_HEIGHT + (linkCount - 1) * LINK_LIST_ROW_GAP
  const reservedHeight = listHeight + LINK_LIST_PADDING * 2
  const fits = node.width >= LINK_LIST_MIN_WIDTH && node.height - reservedHeight >= LINK_LIST_MIN_TITLE_SPACE
  if (!fits) return { fits: false, rows: [], reservedHeight: 0 }
  const top = node.height - LINK_LIST_PADDING - listHeight
  const rows = Array.from({ length: linkCount }, (_, index) => ({
    x: LINK_LIST_PADDING,
    y: top + index * (LINK_LIST_ROW_HEIGHT + LINK_LIST_ROW_GAP),
    width: node.width - LINK_LIST_PADDING * 2,
    height: LINK_LIST_ROW_HEIGHT,
  }))
  return { fits, rows, reservedHeight }
}

/** Vertical placement of a title block followed by a subtitle block inside the available area. */
export function titleSubtitleOffsets(options: {
  titleHeight: number
  subtitleHeight: number
  gap: number
  areaTop: number
  areaHeight: number
  vertical: 'top' | 'middle' | 'bottom'
  padding: number
}): { titleTop: number; subtitleTop: number } {
  const blockHeight = options.titleHeight + (options.subtitleHeight ? options.gap + options.subtitleHeight : 0)
  const top = options.vertical === 'top'
    ? options.areaTop + options.padding
    : options.vertical === 'bottom'
      ? options.areaTop + options.areaHeight - options.padding - blockHeight
      : options.areaTop + (options.areaHeight - blockHeight) / 2
  return { titleTop: top, subtitleTop: top + options.titleHeight + options.gap }
}

/** Space kept clear at the bottom of an item for its links, whichever way they are shown. */
export function nodeLinkAreaInset(node: Pick<CanvasNode, 'payload' | 'width' | 'height'>, size: { width: number; height: number } = node): number {
  const count = contentLinks(node as CanvasNode).length
  if (!count) return 0
  const list = nodeLinkDisplay(node) === 'list' ? linkListLayout(size, count) : null
  return list?.fits ? list.reservedHeight : CONTENT_LINK_CONTROL_BOTTOM_INSET
}

/** Title and subtitle as plain text, for exports that only carry one text block. */
export function nodeExportText(node: Pick<CanvasNode, 'node_type' | 'label'>, title: string): string {
  const subtitle = nodeSupportsSubtitle(node) ? nodeSubtitle(node) : ''
  return subtitle ? `${title}\n${subtitle}` : title
}
