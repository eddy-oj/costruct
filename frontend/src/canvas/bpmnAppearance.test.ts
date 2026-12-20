import { describe, expect, it } from 'vitest'
import { createAppTheme } from '../theme/costructTheme'
import type { BoardDocument } from '../types'
import { bpmnNodeDefaults, buildStarterBpmnProcess, makeBpmnNode } from './bpmn'
import { BPMN_LANE_STROKE_WIDTH, bpmnAnnotationTextColor, bpmnExternalLabelColor, bpmnHeaderFillColor, bpmnHeaderTextColor, bpmnLanePaint, bpmnLanePaintIndexes, bpmnLaneStrokeColor } from './bpmnAppearance'
import { canvasEdgeLabelPaint } from './canvasAppearance'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }

function processBoard() {
  const starter = buildStarterBpmnProcess({ boardId: 'board', label: 'Process', participantName: 'Operations team', centerX: 400, centerY: 300 })
  const nodes = [starter.process, ...starter.lanes]
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0, camera, layers: [], edges: {},
    nodes: Object.fromEntries(nodes.map((node) => [node.id, node])),
    order: nodes.map((node) => node.id),
  }
  return { board, ...starter }
}

describe('theme-aware BPMN appearance', () => {
  it('uses canvas foreground for legacy external-label text and preserves custom text', () => {
    const theme = createAppTheme('blue').canvas
    const automatic = makeBpmnNode({ boardId: 'board', kind: 'bpmnGateway', label: 'Approved?', x: 0, y: 0 })
    const custom = { ...automatic, style: { ...automatic.style, textColor: '#abcdef' } }

    expect(bpmnExternalLabelColor(automatic, theme)).toBe(theme.foreground)
    expect(bpmnExternalLabelColor(custom, theme)).toBe(0xabcdef)
  })

  it('defaults annotation text to a readable colour that matches the backend defaults', () => {
    // Keep in sync with backend/app/bpmn/service.py _node_style and
    // backend/app/mcp_content.py _bpmn_node_style.
    expect(bpmnNodeDefaults('bpmnAnnotation').style).toEqual({
      fill: '#15130e', stroke: '#2647ff', textColor: '#e9e3d6', headerFill: '#15130e',
    })
  })

  it('themes default and legacy annotation text while preserving explicit choices', () => {
    const dark = createAppTheme('blue', 'dark').canvas
    const light = createAppTheme('blue', 'light').canvas
    const annotation = makeBpmnNode({ boardId: 'board', kind: 'bpmnAnnotation', label: 'Check limits', x: 0, y: 0 })
    const legacy = { ...annotation, style: { ...annotation.style, textColor: '#15130E' } }
    const explicitDark = { ...annotation, style: { ...annotation.style, textColor: '#15130e', textColorExplicit: true } }
    const custom = { ...annotation, style: { ...annotation.style, textColor: '#abcdef' } }

    expect(bpmnAnnotationTextColor(annotation, dark)).toBe(dark.foreground)
    expect(bpmnAnnotationTextColor(annotation, light)).toBe(light.foreground)
    expect(bpmnAnnotationTextColor(legacy, dark)).toBe(dark.foreground)
    expect(bpmnAnnotationTextColor(legacy, dark)).not.toBe(0x15130e)
    expect(bpmnAnnotationTextColor(explicitDark, dark)).toBe(0x15130e)
    expect(bpmnAnnotationTextColor(custom, dark)).toBe(0xabcdef)
  })

  it('themes automatic BPMN headers while preserving custom header colours', () => {
    const lightTheme = createAppTheme('blue', 'light').canvas
    const automatic = makeBpmnNode({ boardId: 'board', kind: 'bpmnPool', label: 'Operations', x: 0, y: 0 })
    const custom = { ...automatic, style: { ...automatic.style, headerFill: '#abcdef', textColor: '#123456' } }

    expect(bpmnHeaderFillColor(automatic, lightTheme)).toBe(lightTheme.timelineHeader)
    expect(bpmnHeaderTextColor(automatic, lightTheme)).toBe(lightTheme.foreground)
    expect(bpmnHeaderFillColor(custom, lightTheme)).toBe(0xabcdef)
    expect(bpmnHeaderTextColor(custom, lightTheme)).toBe(0x123456)
  })

  it('alternates automatic lane surfaces by sibling order and preserves custom fill and opacity', () => {
    const { board, lanes } = processBoard()
    const theme = createAppTheme('violet').canvas
    const indexes = bpmnLanePaintIndexes(board)
    expect(bpmnLanePaint(lanes[0], theme, indexes.get(lanes[0].id) || 0)).toEqual({ color: theme.bpmnLane, alpha: 1, themed: true })
    expect(bpmnLanePaint(lanes[1], theme, indexes.get(lanes[1].id) || 0)).toEqual({ color: theme.bpmnLaneAlt, alpha: 1, themed: true })

    const custom = { ...lanes[0], style: { ...lanes[0].style, fill: '#123456', fillOpacity: 0.42 } }
    board.nodes[custom.id] = custom
    expect(bpmnLanePaint(custom, theme, indexes.get(custom.id) || 0)).toEqual({ color: 0x123456, alpha: 0.42, themed: false })
  })

  it('uses a prominent blue boundary for new and legacy-default lanes while preserving custom strokes', () => {
    const lane = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Review', x: 0, y: 0 })
    const legacy = { ...lane, style: { ...lane.style, stroke: '#94a3b8' } }
    const custom = { ...lane, style: { ...lane.style, stroke: '#abcdef' } }

    expect(lane.style.stroke).toBe('#2647ff')
    expect(bpmnLaneStrokeColor(lane)).toBe(0x2647ff)
    expect(bpmnLaneStrokeColor(legacy)).toBe(0x2647ff)
    expect(bpmnLaneStrokeColor(custom)).toBe(0xabcdef)
    expect(BPMN_LANE_STROKE_WIDTH).toBe(1.5)
  })

  it('maps edge-label paint to semantic canvas theme tokens', () => {
    const theme = createAppTheme('amber').canvas
    expect(canvasEdgeLabelPaint(theme)).toEqual({
      text: theme.foreground,
      surface: theme.labelSurface,
      border: theme.labelBorder,
    })
  })
})
