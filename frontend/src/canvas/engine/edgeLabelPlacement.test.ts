import { describe, expect, it } from 'vitest'
import type { EdgePoint } from './edgePath'
import {
  EDGE_LABEL_CHIP_THRESHOLD,
  edgeLabelChipText,
  edgeLabelEnclosingParentIds,
  edgeRouteLegs,
  estimateEdgeLabel,
  placeEdgeLabel,
  placeEdgeLabels,
  segmentIntersectsBox,
  type EdgeLabelBox,
  type EdgeLabelSizes,
} from './edgeLabelPlacement'

const box = (left: number, top: number, width: number, height: number): EdgeLabelBox => ({ left, top, right: left + width, bottom: top + height })
const overlaps = (a: EdgeLabelBox, b: EdgeLabelBox) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top
const crosses = (route: EdgePoint[], target: EdgeLabelBox) => route.slice(1).some((point, index) => segmentIntersectsBox(route[index], point, target))

// The L2 "Coordinate release and installation" clash: a flow leaves a
// boundary event under one task and turns up into the next task, beside a
// second flow that joins the same two tasks directly.
const prepareTask = box(30, 40, 200, 116)
const checkTask = box(520, 42, 200, 116)
const boundaryEvent = box(189, 145, 22, 22)
const boundaryEventName = box(150, 178, 100, 16)
const directFlow: EdgePoint[] = [{ x: 230, y: 100 }, { x: 520, y: 100 }]
const recoveryFlow: EdgePoint[] = [{ x: 211, y: 156 }, { x: 460, y: 156 }, { x: 460, y: 120 }, { x: 520, y: 120 }]
const longLabel: EdgeLabelSizes = {
  single: { width: 272, height: 23 },
  wrapped: { width: 160, height: 37 },
  chip: { width: 100, height: 23 },
}

describe('edge label placement', () => {
  it('moves the recovery flow label clear of the next task and the direct flow', () => {
    const shapes = [prepareTask, checkTask, boundaryEvent, boundaryEventName]
    const placement = placeEdgeLabel(recoveryFlow, longLabel, { boxes: shapes, routes: [directFlow] }, { allowChip: true })

    expect(placement).not.toBeNull()
    expect(placement!.variant).not.toBe('chip')
    expect(placement!.cost).toBeLessThanOrEqual(EDGE_LABEL_CHIP_THRESHOLD)
    for (const shape of shapes) expect(overlaps(placement!.box, shape)).toBe(false)
    expect(crosses(directFlow, placement!.box)).toBe(false)
  })

  it('reproduces the clash at the old fixed spot so the scenario stays meaningful', () => {
    // Old rule: 90% along a boundary-event flow, 14px above the leg.
    const oldCentre = { x: 468.6, y: 106 }
    const oldBox = box(oldCentre.x - 136, oldCentre.y - 11.5, 272, 23)
    expect(overlaps(oldBox, checkTask)).toBe(true)
    expect(crosses(directFlow, oldBox)).toBe(true)
  })

  it('keeps a short label beside the middle of a straight connector', () => {
    const route = [{ x: 0, y: 0 }, { x: 300, y: 0 }]
    const placement = placeEdgeLabel(route, { single: { width: 60, height: 23 } }, { boxes: [], routes: [] })
    expect(placement!.variant).toBe('single')
    expect(placement!.x).toBeCloseTo(150)
    expect(placement!.y).toBeLessThan(0)
  })

  it('ignores a container that encloses the whole connector', () => {
    const route = [{ x: 0, y: 0 }, { x: 300, y: 0 }]
    const pool = box(-100, -200, 600, 400)
    const placement = placeEdgeLabel(route, { single: { width: 60, height: 23 } }, { boxes: [pool], routes: [] })
    expect(placement!.cost).toBeLessThan(EDGE_LABEL_CHIP_THRESHOLD)
  })

  it('collapses to a chip on the line when every side spot is blocked', () => {
    const route = [{ x: 0, y: 0 }, { x: 200, y: 0 }]
    const above = box(-50, -120, 300, 116)
    const below = box(-50, 4, 300, 116)
    const sizes: EdgeLabelSizes = { single: { width: 120, height: 23 }, chip: { width: 60, height: 6 } }
    const placement = placeEdgeLabel(route, sizes, { boxes: [above, below], routes: [] }, { allowChip: true })
    expect(placement!.variant).toBe('chip')
    expect(placement!.y).toBeCloseTo(0)
  })

  it('shows the full text for a selected connector even when crowded', () => {
    const route = [{ x: 0, y: 0 }, { x: 200, y: 0 }]
    const above = box(-50, -120, 300, 116)
    const below = box(-50, 4, 300, 116)
    const sizes: EdgeLabelSizes = { single: { width: 120, height: 23 }, chip: { width: 60, height: 6 } }
    const placement = placeEdgeLabel(route, sizes, { boxes: [above, below], routes: [] }, { allowChip: false })
    expect(placement!.variant).toBe('single')
  })

  it('treats rounded corner samples as part of one straight leg', () => {
    const route = [
      { x: 0, y: 0 }, { x: 100, y: 0 }, { x: 110, y: 0.5 }, { x: 118, y: 3 },
      { x: 118, y: 100 },
    ]
    const legs = edgeRouteLegs(route)
    expect(legs[0].length).toBeGreaterThanOrEqual(109)
    expect(legs.length).toBeLessThan(route.length - 1)
  })

  it('places later labels around earlier ones', () => {
    const shared = [{ x: 0, y: 0 }, { x: 200, y: 0 }]
    const placements = placeEdgeLabels([
      { id: 'first', route: shared, sizes: { single: { width: 80, height: 23 } } },
      { id: 'second', route: shared.map((point) => ({ ...point })), sizes: { single: { width: 80, height: 23 } } },
    ], [])
    expect(overlaps(placements.get('first')!.box, placements.get('second')!.box)).toBe(false)
  })

  it('estimates wrapped and chip variants for long text', () => {
    const estimate = estimateEdgeLabel('Retain correlation and completed receipts')
    expect(estimate.lines.wrapped.length).toBeGreaterThan(1)
    expect(estimate.sizes.wrapped!.width).toBeLessThan(estimate.sizes.single.width)
    expect(estimate.lines.chip[0].endsWith('…')).toBe(true)
    expect(estimateEdgeLabel('Yes').sizes.wrapped).toBeUndefined()
  })

  it('keeps a task with a boundary event or badge as an obstacle', () => {
    const parents = edgeLabelEnclosingParentIds([
      { parent_node_id: 'task', node_type: 'bpmnBoundaryEvent' },
      { parent_node_id: 'task', node_type: 'icon', payload: { parentRelation: 'visual_attachment' } },
      { parent_node_id: 'subprocess', node_type: 'bpmnTask' },
    ])
    expect([...parents]).toEqual(['subprocess'])
  })

  it('shortens chip text in proportion to the measured width', () => {
    expect(edgeLabelChipText('Short', 40)).toBe('Short')
    expect(edgeLabelChipText('Retain correlation and completed receipts', 258).length).toBeLessThan(20)
  })
})
