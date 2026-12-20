import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import {
  borderDashPattern, clampSubtitleFontSize, dashClosedOutline, defaultSubtitleFontSize, linkListLayout,
  nodeBorderStyle, nodeExportText, nodeFontWeightCss, nodeLinkAreaInset, nodeLinkDisplay, nodeSubtitle,
  nodeSupportsBorderStyle, nodeSupportsSubtitle, roundRectOutline, titleSubtitleOffsets,
} from './nodeCardFeatures'
import { CONTENT_LINK_CONTROL_BOTTOM_INSET } from './contentLinkControl'

const node = (patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id: 'n', board_id: 'b', node_type: 'rect', x: 0, y: 0, width: 300, height: 220,
  style: {}, label: { text: 'Title' }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})
const links = [
  { id: 'a', label: 'Runtime components', kind: 'board' as const, boardId: 'b1' },
  { id: 'b', label: 'Data model', kind: 'board' as const, boardId: 'b2' },
]

describe('card text', () => {
  it('reads bold and subtitle settings with safe defaults', () => {
    expect(nodeFontWeightCss(node())).toBe('400')
    expect(nodeFontWeightCss(node({ label: { text: 'T', fontWeight: 'bold' } }))).toBe('700')
    expect(nodeFontWeightCss(node(), true)).toBe('700')
    expect(nodeSubtitle(node({ label: { text: 'T', subtitle: '  Short line  ' } }))).toBe('Short line')
    expect(nodeSubtitle(node({ label: { text: 'T', subtitle: 4 as unknown as string } }))).toBe('')
  })

  it('sizes the subtitle from the title unless set', () => {
    expect(defaultSubtitleFontSize(20)).toBe(14)
    expect(defaultSubtitleFontSize(10)).toBe(9)
    expect(clampSubtitleFontSize(undefined, 20)).toBe(14)
    expect(clampSubtitleFontSize('3', 20)).toBe(9)
    expect(clampSubtitleFontSize(15.4, 20)).toBe(15)
  })

  it('only offers subtitles where there is room for body text', () => {
    expect(nodeSupportsSubtitle(node())).toBe(true)
    expect(nodeSupportsSubtitle(node({ node_type: 'circle' }))).toBe(true)
    expect(nodeSupportsSubtitle(node({ node_type: 'container', label: { text: 'G', anchor: 'header' } }))).toBe(false)
    expect(nodeSupportsSubtitle(node({ node_type: 'code' }))).toBe(false)
  })

  it('stacks title and subtitle for each vertical alignment', () => {
    const base = { titleHeight: 24, subtitleHeight: 40, gap: 8, areaTop: 0, areaHeight: 200, padding: 12 }
    expect(titleSubtitleOffsets({ ...base, vertical: 'top' })).toEqual({ titleTop: 12, subtitleTop: 44 })
    expect(titleSubtitleOffsets({ ...base, vertical: 'middle' })).toEqual({ titleTop: 64, subtitleTop: 96 })
    expect(titleSubtitleOffsets({ ...base, vertical: 'bottom' })).toEqual({ titleTop: 116, subtitleTop: 148 })
  })

  it('adds the subtitle to single-block exports', () => {
    expect(nodeExportText(node({ label: { text: 'T', subtitle: 'More' } }), 'T')).toBe('T\nMore')
    expect(nodeExportText(node(), 'T')).toBe('T')
  })
})

describe('border style', () => {
  it('defaults to solid and ignores unknown values', () => {
    expect(nodeBorderStyle(node())).toBe('solid')
    expect(nodeBorderStyle(node({ style: { borderStyle: 'dashed' } }))).toBe('dashed')
    expect(nodeBorderStyle(node({ style: { borderStyle: 'wavy' } }))).toBe('solid')
    expect(borderDashPattern('solid', 1.5)).toBeNull()
    expect(borderDashPattern('dashed', 1.5)).toEqual([7.5, 5.25])
  })

  it('does not apply to custom image shapes', () => {
    expect(nodeSupportsBorderStyle(node())).toBe(true)
    expect(nodeSupportsBorderStyle(node({ node_type: 'image', payload: { canvasCustomShape: true } }))).toBe(false)
  })

  it('dashes a closed outline into evenly spaced pieces', () => {
    const square = roundRectOutline(100, 100, 0)
    const pieces = dashClosedOutline(square, 10, 10)
    expect(pieces).toHaveLength(20)
    for (const piece of pieces) {
      const length = piece.slice(1).reduce((sum, point, index) => sum + Math.hypot(point.x - piece[index].x, point.y - piece[index].y), 0)
      expect(length).toBeCloseTo(10, 5)
    }
  })

  it('follows rounded corners', () => {
    const outline = roundRectOutline(200, 100, 20)
    expect(outline.every((point) => point.x >= -1e-9 && point.x <= 200 + 1e-9 && point.y >= -1e-9 && point.y <= 100 + 1e-9)).toBe(true)
    expect(dashClosedOutline(outline, 6, 4).length).toBeGreaterThan(40)
  })
})

describe('links listed on the card', () => {
  it('defaults to the button', () => {
    expect(nodeLinkDisplay(node())).toBe('button')
    expect(nodeLinkDisplay(node({ payload: { linkDisplay: 'list' } }))).toBe('list')
  })

  it('places one row per link along the bottom', () => {
    const layout = linkListLayout({ width: 300, height: 220 }, 2)
    expect(layout.fits).toBe(true)
    expect(layout.rows).toEqual([
      { x: 12, y: 134, width: 276, height: 34 },
      { x: 12, y: 174, width: 276, height: 34 },
    ])
    expect(layout.reservedHeight).toBe(98)
  })

  it('falls back when the card is too small', () => {
    expect(linkListLayout({ width: 300, height: 120 }, 2).fits).toBe(false)
    expect(linkListLayout({ width: 120, height: 400 }, 1).fits).toBe(false)
    expect(linkListLayout({ width: 300, height: 400 }, 0).fits).toBe(false)
  })

  it('reserves the right amount of space for either display', () => {
    expect(nodeLinkAreaInset(node())).toBe(0)
    expect(nodeLinkAreaInset(node({ payload: { contentLinks: links } }))).toBe(CONTENT_LINK_CONTROL_BOTTOM_INSET)
    expect(nodeLinkAreaInset(node({ payload: { contentLinks: links, linkDisplay: 'list' } }))).toBe(98)
    expect(nodeLinkAreaInset(node({ height: 120, payload: { contentLinks: links, linkDisplay: 'list' } }))).toBe(CONTENT_LINK_CONTROL_BOTTOM_INSET)
  })
})
