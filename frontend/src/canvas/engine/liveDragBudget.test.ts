import { describe, expect, it } from 'vitest'
import { CANVAS_LIVE_DRAG_BUDGET, liveDragFallbackReason, type LiveDragBudgetInput } from './liveDragBudget'

const input = (patch: Partial<LiveDragBudgetInput> = {}): LiveDragBudgetInput => ({
  eligibilityFailure: null,
  candidateNodeCount: 1,
  requiredDisplayCount: 1,
  availableNodeCount: 1,
  displayPartCount: 1,
  incidentEdgeCount: 0,
  ...patch,
})

describe('live drag budget', () => {
  it('accepts each inclusive UX-first limit', () => {
    expect(liveDragFallbackReason(input({
      candidateNodeCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes,
      requiredDisplayCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes,
      availableNodeCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes,
      displayPartCount: CANVAS_LIVE_DRAG_BUDGET.maximumDisplayParts,
      incidentEdgeCount: CANVAS_LIVE_DRAG_BUDGET.maximumIncidentEdges,
    }))).toBe('none')
  })

  it('reports the first deterministic fallback boundary exceeded', () => {
    expect(liveDragFallbackReason(input({ eligibilityFailure: 'selected-edge' }))).toBe('selected-edge')
    expect(liveDragFallbackReason(input({ eligibilityFailure: 'unsupported-node' }))).toBe('unsupported-node')
    expect(liveDragFallbackReason(input({
      candidateNodeCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes + 1,
      requiredDisplayCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes + 1,
      availableNodeCount: CANVAS_LIVE_DRAG_BUDGET.maximumNodes + 1,
    }))).toBe('node-budget')
    expect(liveDragFallbackReason(input({
      incidentEdgeCount: CANVAS_LIVE_DRAG_BUDGET.maximumIncidentEdges + 1,
    }))).toBe('edge-budget')
    expect(liveDragFallbackReason(input({ candidateNodeCount: 2, requiredDisplayCount: 2, availableNodeCount: 1 }))).toBe('missing-display')
    expect(liveDragFallbackReason(input({
      displayPartCount: CANVAS_LIVE_DRAG_BUDGET.maximumDisplayParts + 1,
    }))).toBe('part-budget')
  })
})
