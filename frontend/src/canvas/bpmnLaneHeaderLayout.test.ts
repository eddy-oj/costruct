import { describe, expect, it } from 'vitest'
import {
  BPMN_LANE_HEADER_MAX_LINES,
  BPMN_LANE_HEADER_MAX_WIDTH,
  BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE,
  BPMN_LANE_HEADER_MIN_WIDTH,
  bpmnLaneHeaderLayout,
} from './bpmnLaneHeaderLayout'
import goldenVectors from '../../../test-fixtures/bpmn-lane-header-layout-v1.json'
import type { BoardDocument, CanvasNode } from '../types'
import { bpmnLaneHeaderBand } from './bpmn'

describe('adaptive BPMN lane headers', () => {
  it('matches the shared server and browser golden vectors', () => {
    for (const vector of goldenVectors) {
      expect(bpmnLaneHeaderLayout(vector.title, vector.railLength)).toEqual(vector.expected)
    }
  })
  it('keeps concise lane titles at the minimum rail width', () => {
    const layout = bpmnLaneHeaderLayout('Matching Service', 180)
    expect(layout.width).toBe(BPMN_LANE_HEADER_MIN_WIDTH)
    expect(layout.fontSize).toBe(16)
    expect(layout.lines).toEqual(['Matching Service'])
    expect(layout.truncated).toBe(false)
  })

  it('wraps long actor titles to no more than three lines', () => {
    const layout = bpmnLaneHeaderLayout('Accounts Payable Operator for Supplier Invoice Exceptions', 150)
    expect(layout.width).toBeGreaterThanOrEqual(BPMN_LANE_HEADER_MIN_WIDTH)
    expect(layout.width).toBeLessThanOrEqual(BPMN_LANE_HEADER_MAX_WIDTH)
    expect(layout.lines.length).toBeLessThanOrEqual(BPMN_LANE_HEADER_MAX_LINES)
    expect(layout.fontSize).toBeGreaterThanOrEqual(BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE)
  })

  it('ellipsizes only after wrapping and the minimum font are exhausted', () => {
    const layout = bpmnLaneHeaderLayout('An exceptionally long external participant responsibility name that cannot fit safely', 64)
    expect(layout.fontSize).toBe(BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE)
    expect(layout.lines).toHaveLength(BPMN_LANE_HEADER_MAX_LINES)
    expect(layout.lines.at(-1)).toMatch(/…$/)
    expect(layout.truncated).toBe(true)
  })

  it('gives nested child lanes a complete rail after the family rail', () => {
    const family = {
      id: 'family', node_type: 'bpmnLane', parent_node_id: 'pool', x: 20, y: 120,
      width: 3136, height: 1080, label: { text: 'Client roles' },
    }
    const child = {
      id: 'child', node_type: 'bpmnLane', parent_node_id: 'family', x: 44, y: 120,
      width: 3088, height: 180, label: { text: 'Procurement and Receiving' },
    }
    const board = { nodes: { family, child } } as unknown as BoardDocument
    const familyBand = bpmnLaneHeaderBand(board, family as unknown as CanvasNode)
    const childBand = bpmnLaneHeaderBand(board, child as unknown as CanvasNode)

    expect(familyBand).toEqual({ x: 20, width: 74, right: 94 })
    expect(childBand.x).toBe(familyBand.right)
    expect(childBand.width).toBeGreaterThanOrEqual(BPMN_LANE_HEADER_MIN_WIDTH)
    expect(childBand.right).toBeGreaterThan(familyBand.right)
  })
})
