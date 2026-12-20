import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import {
  BPMN_GROUP_DEFAULT_STROKE, BPMN_GROUP_LABEL_FONT_SIZE, BPMN_GROUP_STROKE_WIDTH, bpmnGroupBorderPieces, bpmnGroupConfiguredTextColor, bpmnGroupContainsPoint, bpmnGroupFillPaint,
  bpmnGroupLabelBoxAt, bpmnGroupLabelSpec, bpmnGroupLabelTextColor, bpmnGroupStageName, bpmnGroupStickyLabelShift, bpmnGroupStickyLabelY, bpmnGroupStrokeColor,
  colorContrastRatio, drawBpmnGroupFrame, drawBpmnGroupLabelPill, patternClosedOutline,
} from './bpmnGroup'
import { createAppTheme, DEFAULT_THEME_PRIMARY, THEME_PRIMARY_OPTIONS } from '../theme/costructTheme'
import { BPMN_NODE_OPTIONS, bpmnCanvasPaintOrder, bpmnNodeRenderedLabel, bpmnNodeSize, bpmnParentAt, makeBpmnNode } from './bpmn'
import { bpmnSpacingFindings } from './bpmnSpacing'
import { DEFAULT_BPMN_GROUP_FILL_OPACITY } from './nodeColourDefaults'
import { defaultNodeFillOpacity } from './nodeAppearance'

const group = (overrides: Partial<CanvasNode> = {}): CanvasNode => ({
  ...makeBpmnNode({ id: 'group', boardId: 'board', kind: 'bpmnGroup', label: 'Group_Checks', x: 100, y: 20, parentId: 'process', processId: 'process' }),
  payload: { bpmn_semantic_key: 'Group_Checks', bpmn_category_value: 'Checks', bpmn_process_container_id: 'process' },
  ...overrides,
})

function board(): BoardDocument {
  const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0 })
  Object.assign(process, { width: 1200, height: 700 })
  const lane = makeBpmnNode({ id: 'lane', boardId: 'board', kind: 'bpmnLane', label: 'Buyer', x: 0, y: 60, parentId: 'process', processId: 'process' })
  Object.assign(lane, { width: 1200, height: 300 })
  const task = makeBpmnNode({ id: 'task', boardId: 'board', kind: 'bpmnTask', label: 'Capture', x: 300, y: 120, parentId: 'lane', processId: 'process', laneId: 'lane' })
  const stage = group()
  return {
    id: 'board', name: 'Board', revision: 1, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 0, distance: 1000, panX: 0, panY: 0, yaw: 0 },
    layers: [{ id: 'ground', name: 'Ground' }],
    nodes: { process, lane, task, group: stage }, edges: {}, order: ['process', 'lane', 'task', 'group'],
  } as BoardDocument
}

describe('BPMN Group notation', () => {
  it('offers Group in the BPMN palette with a frame-sized default', () => {
    expect(BPMN_NODE_OPTIONS.find((item) => item.kind === 'bpmnGroup')).toMatchObject({ label: 'Group', defaultLabel: 'Step' })
    expect(bpmnNodeSize('bpmnGroup')).toEqual({ width: 420, height: 300 })
  })

  it('shows the stage name from the category value, not the BPMN id', () => {
    expect(bpmnGroupStageName(group())).toBe('Checks')
    expect(bpmnNodeRenderedLabel(group())).toBe('Checks')
    expect(bpmnGroupStageName(group({ payload: {}, label: { text: 'Capture' } }))).toBe('Capture')
  })

  it('draws a dash-dot frame with no fill and a small bold label in the top-left corner', () => {
    const calls: string[] = []
    const graphics = {
      moveTo: () => calls.push('moveTo'), lineTo: () => calls.push('lineTo'),
      stroke: () => calls.push('stroke'), fill: () => calls.push('fill'),
    }
    drawBpmnGroupFrame(graphics, 420, 300, { color: BPMN_GROUP_DEFAULT_STROKE, width: 2, alpha: 1 })
    expect(calls).not.toContain('fill')
    expect(calls.filter((call) => call === 'stroke')).toHaveLength(1)
    expect(calls.filter((call) => call === 'moveTo').length).toBeGreaterThan(20)
    const label = bpmnGroupLabelSpec(group({ width: 420, height: 300 }))
    expect(label).toMatchObject({ text: 'Checks', fontWeight: '700', fontSize: BPMN_GROUP_LABEL_FONT_SIZE })
    expect(label.x).toBeLessThan(20)
    expect(label.y).toBeLessThan(20)
  })

  it('alternates long dashes and short dots around the frame', () => {
    const square = [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }, { x: 0, y: 100 }]
    const pieces = patternClosedOutline(square, [12, 5, 2, 5])
    const lengths = pieces.slice(0, 4).map((piece) => Math.round(piece.slice(1).reduce((sum, point, index) => sum + Math.hypot(point.x - piece[index].x, point.y - piece[index].y), 0)))
    expect(lengths).toEqual([12, 2, 12, 2])
    expect(bpmnGroupBorderPieces(420, 300).length).toBeGreaterThan(40)
  })

  it('takes pointer input only on its border band and label', () => {
    const label = bpmnGroupLabelSpec(group({ width: 420, height: 300 })).hitBox
    expect(bpmnGroupContainsPoint(420, 300, label, 2, 150)).toBe(true)
    expect(bpmnGroupContainsPoint(420, 300, label, 210, 298)).toBe(true)
    expect(bpmnGroupContainsPoint(420, 300, label, 20, 18)).toBe(true)
    expect(bpmnGroupContainsPoint(420, 300, label, 210, 150)).toBe(false)
    expect(bpmnGroupContainsPoint(420, 300, label, 500, 150)).toBe(false)
  })

  it('uses the theme group colour unless a colour was chosen', () => {
    const light = createAppTheme(DEFAULT_THEME_PRIMARY, 'light').canvas
    const dark = createAppTheme(DEFAULT_THEME_PRIMARY, 'dark').canvas
    expect(light.bpmnGroupStroke).toBe(0x3730a3)
    expect(dark.bpmnGroupStroke).toBe(0xc7d2fe)
    expect(bpmnGroupStrokeColor(group({ style: {} }), light.bpmnGroupStroke)).toBe(0x3730a3)
    expect(bpmnGroupStrokeColor(group({ style: {} }), dark.bpmnGroupStroke)).toBe(0xc7d2fe)
    expect(bpmnGroupStrokeColor(group({ style: { stroke: '#10b981' } }), light.bpmnGroupStroke)).toBe(0x10b981)
    // Earlier defaults were stored on rows but were never a user choice.
    expect(bpmnGroupStrokeColor(group({ style: { stroke: '#2647ff' } }), dark.bpmnGroupStroke)).toBe(0xc7d2fe)
    expect(bpmnGroupStrokeColor(group({ style: { stroke: '#6366F1' } }), light.bpmnGroupStroke)).toBe(0x3730a3)
    expect(bpmnGroupStrokeColor(group({ style: {} }))).toBe(BPMN_GROUP_DEFAULT_STROKE)
  })

  it('honours a deliberately picked legacy border colour', () => {
    const light = createAppTheme(DEFAULT_THEME_PRIMARY, 'light').canvas
    expect(bpmnGroupStrokeColor(group({ style: { stroke: '#2647ff', strokeExplicit: true } }), light.bpmnGroupStroke)).toBe(0x2647ff)
    expect(bpmnGroupStrokeColor(group({ style: { stroke: '#6366f1', strokeExplicit: true } }), light.bpmnGroupStroke)).toBe(0x6366f1)
  })

  it('uses project defaults for automatic border, fill and text colours', () => {
    const light = createAppTheme(DEFAULT_THEME_PRIMARY, 'light').canvas
    const defaults = { bpmnGroup: { stroke: '#0f766e', fill: '#fde68a', fillOpacity: 0.5, textColor: '#7c2d12' } }
    const automatic = group({ style: { fill: '#ffffff', stroke: '#6366f1', textColor: '#15130e' } })
    expect(bpmnGroupStrokeColor(automatic, light.bpmnGroupStroke, defaults)).toBe(0x0f766e)
    expect(bpmnGroupFillPaint(automatic, light.bpmnGroupFill, defaults)).toEqual({ color: 0xfde68a, alpha: 0.5 })
    expect(bpmnGroupConfiguredTextColor(automatic, defaults)).toBe(0x7c2d12)
    // Colours picked on the group win over the project defaults.
    const picked = group({ style: { fill: '#ffffff', fillExplicit: true, fillOpacity: 0.8, stroke: '#2647ff', strokeExplicit: true, textColor: '#000000', textColorExplicit: true } })
    expect(bpmnGroupStrokeColor(picked, light.bpmnGroupStroke, defaults)).toBe(0x2647ff)
    expect(bpmnGroupFillPaint(picked, light.bpmnGroupFill, defaults)).toEqual({ color: 0xffffff, alpha: 0.8 })
    expect(bpmnGroupConfiguredTextColor(picked, defaults)).toBe(0x000000)
  })

  it('fills groups with translucent neutral grey by default', () => {
    expect(DEFAULT_BPMN_GROUP_FILL_OPACITY).toBe(0.35)
    for (const mode of ['light', 'dark'] as const) expect(createAppTheme(DEFAULT_THEME_PRIMARY, mode).canvas.bpmnGroupFill).toBe(0xc2c2c2)
    const theme = createAppTheme(DEFAULT_THEME_PRIMARY, 'dark').canvas
    // White is the automatic marker on server-created rows; it must not cover lanes.
    expect(bpmnGroupFillPaint(group({ style: { fill: '#ffffff' } }), theme.bpmnGroupFill)).toEqual({ color: 0xc2c2c2, alpha: DEFAULT_BPMN_GROUP_FILL_OPACITY })
    expect(bpmnGroupFillPaint(group({ style: { fill: '#ffffff', fillOpacity: 0 } }), theme.bpmnGroupFill).alpha).toBe(0)
    expect(bpmnGroupFillPaint(group({ style: { fill: '#10b981' } }), theme.bpmnGroupFill).color).toBe(0x10b981)
    expect(defaultNodeFillOpacity(group())).toBe(DEFAULT_BPMN_GROUP_FILL_OPACITY)
  })

  it('keeps the server-seeded text colour automatic', () => {
    expect(bpmnGroupConfiguredTextColor(group({ style: { textColor: '#15130e' } }))).toBeNull()
    expect(bpmnGroupConfiguredTextColor(group({ style: { textColor: '#15130e' } }), {})).toBeNull()
  })

  it('keeps the default frame visible against the lane in both modes', () => {
    for (const mode of ['light', 'dark'] as const) {
      for (const { key } of THEME_PRIMARY_OPTIONS) {
        const theme = createAppTheme(key, mode).canvas
        expect(colorContrastRatio(theme.bpmnGroupStroke, theme.bpmnLane)).toBeGreaterThanOrEqual(3)
        expect(colorContrastRatio(theme.bpmnGroupStroke, theme.bpmnLaneAlt)).toBeGreaterThanOrEqual(3)
        expect(colorContrastRatio(theme.bpmnGroupStroke, theme.bpmnGroupLabelSurface)).toBeGreaterThanOrEqual(4.5)
      }
    }
    expect(BPMN_GROUP_STROKE_WIDTH).toBe(2.5)
  })

  it('keeps the label readable on its pill for selected and chosen colours', () => {
    const chosen = [0x10b981, 0xffff00, 0x000080, 0xffffff, 0x000000, 0x808080, 0xc7d2fe, 0x3730a3]
    for (const mode of ['light', 'dark'] as const) {
      for (const { key } of THEME_PRIMARY_OPTIONS) {
        const theme = createAppTheme(key, mode).canvas
        for (const stroke of [theme.primary, theme.bpmnGroupStroke, ...chosen]) {
          const text = bpmnGroupLabelTextColor(stroke, theme.bpmnGroupLabelSurface, [theme.bpmnGroupStroke, theme.foreground])
          expect(colorContrastRatio(text, theme.bpmnGroupLabelSurface)).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
    // A readable frame colour is kept as the label colour.
    expect(bpmnGroupLabelTextColor(0x3730a3, 0xffffff, [])).toBe(0x3730a3)
    // A pale selection colour on white is too faint, so the theme group colour takes over.
    const light = createAppTheme(DEFAULT_THEME_PRIMARY, 'light').canvas
    expect(bpmnGroupLabelTextColor(0x7dd3fc, 0xffffff, [light.bpmnGroupStroke])).toBe(light.bpmnGroupStroke)
    // Nothing passes: the strongest candidate wins.
    expect(bpmnGroupLabelTextColor(0x777777, 0x777777, [])).toBe(0x000000)
  })

  it('always draws a label pill, outlined only while pinned', () => {
    const record = (pinned: boolean) => {
      const calls: Array<[string, unknown[]]> = []
      const graphics = {
        roundRect: (...args: unknown[]) => calls.push(['roundRect', args]),
        fill: (...args: unknown[]) => calls.push(['fill', args]),
        stroke: (...args: unknown[]) => calls.push(['stroke', args]),
      }
      drawBpmnGroupLabelPill(graphics, { x: 10, y: 8, width: 80, height: 17 }, { surface: 0xffffff, stroke: 0x3730a3, pinned })
      return calls
    }
    expect(record(false)).toEqual([
      ['roundRect', [4, 5, 84, 23, 6]],
      ['fill', [{ color: 0xffffff, alpha: 0.85 }]],
    ])
    expect(record(true)).toEqual([
      ['roundRect', [4, 5, 84, 23, 6]],
      ['fill', [{ color: 0xffffff, alpha: 0.94 }]],
      ['stroke', [{ color: 0x3730a3, width: 1, alpha: 0.55 }]],
    ])
  })

  it('paints above pools and lanes but behind tasks and flows', () => {
    const value = board()
    expect(bpmnCanvasPaintOrder(value, 'lane', 'group')).toBeLessThan(0)
    expect(bpmnCanvasPaintOrder(value, 'group', 'task')).toBeLessThan(0)
    expect(bpmnCanvasPaintOrder(value, 'group', 'some-edge')).toBeLessThan(0)
  })

  it('stays on its process when dragged across a lane and is exempt from header spacing', () => {
    const value = board()
    expect(bpmnParentAt(value, value.nodes.group, { x: 300, y: 150 })?.id).toBe('process')
    expect(bpmnParentAt(value, value.nodes.task, { x: 300, y: 150 })?.id).toBe('lane')
    expect(bpmnSpacingFindings(value, 'process').some((finding) => finding.nodeId === 'group')).toBe(false)
  })
})

describe('sticky step labels', () => {
  // A 1000-unit group drawn at half scale is 500 screen pixels tall.
  const base = { restingY: 8, labelHeight: 20, groupHeight: 1000 }

  it('keeps the label in its corner while the group top is on screen', () => {
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: 40, screenBottom: 540 })).toBe(8)
  })

  it('pins the label to the viewport top while the group top is scrolled away', () => {
    // Top edge 200px above the viewport: the label moves 208 screen px = 416 units.
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: -200, screenBottom: 300 })).toBe(416)
  })

  it('honours a viewport top below a fixed toolbar', () => {
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: -200, screenBottom: 300, viewportTop: 50 })).toBe(516)
  })

  it('stops at the bottom of the group so the label leaves with it', () => {
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: -560, screenBottom: -60 })).toBe(970)
  })

  it('ignores a degenerate projection', () => {
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: 300, screenBottom: 300 })).toBe(8)
    expect(bpmnGroupStickyLabelY({ ...base, screenTop: Number.NaN, screenBottom: 300 })).toBe(8)
  })

  it('moves the label hit box with the label', () => {
    const box = { x: 6, y: 6, width: 80, height: 25 }
    expect(bpmnGroupLabelBoxAt(box, 416, 8)).toEqual({ x: 6, y: 414, width: 80, height: 25 })
    expect(bpmnGroupContainsPoint(420, 1000, bpmnGroupLabelBoxAt(box, 416, 8), 40, 420)).toBe(true)
    expect(bpmnGroupContainsPoint(420, 1000, box, 40, 420)).toBe(false)
    expect(bpmnGroupLabelBoxAt(box, 416, 8, 30)).toEqual({ x: 36, y: 414, width: 80, height: 25 })
  })

  it('slides a pinned label right past pinned lane headers on the same row', () => {
    const label = { minX: 100, maxX: 180, minY: 8, maxY: 30 }
    const laneHeader = { minX: 76, maxX: 272, minY: 8, maxY: 44 }
    const poolStrip = { minX: 40, maxX: 76, minY: 8, maxY: 600 }
    expect(bpmnGroupStickyLabelShift(label, [laneHeader, poolStrip])).toBe(180)
    // A header lower down the screen does not move the label.
    expect(bpmnGroupStickyLabelShift(label, [{ ...laneHeader, minY: 300, maxY: 336 }])).toBe(0)
    // A header that ends before the label leaves it in place.
    expect(bpmnGroupStickyLabelShift({ ...label, minX: 400, maxX: 480 }, [laneHeader])).toBe(0)
  })
})
