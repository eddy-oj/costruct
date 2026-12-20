export const CANVAS_LIVE_DRAG_BUDGET = {
  maximumNodes: 100,
  // Moving-node display parts only. Incident edge records have their own cap.
  maximumDisplayParts: 300,
  maximumIncidentEdges: 120,
} as const

export type LiveDragEligibilityFailure = 'selected-edge' | 'unsupported-node'

export type LiveDragFallbackReason =
  | 'none'
  | LiveDragEligibilityFailure
  | 'missing-display'
  | 'node-budget'
  | 'part-budget'
  | 'edge-budget'

export interface LiveDragBudgetInput {
  eligibilityFailure: LiveDragEligibilityFailure | null
  candidateNodeCount: number
  requiredDisplayCount: number
  availableNodeCount: number
  displayPartCount: number
  incidentEdgeCount: number
}

/**
 * Resolve the drag mode once, before any retained display is reparented.
 * Limits are inclusive so a gesture falls back only after it exceeds a budget.
 */
export function liveDragFallbackReason(input: LiveDragBudgetInput): LiveDragFallbackReason {
  if (input.eligibilityFailure) return input.eligibilityFailure
  if (input.candidateNodeCount > CANVAS_LIVE_DRAG_BUDGET.maximumNodes) return 'node-budget'
  if (input.incidentEdgeCount > CANVAS_LIVE_DRAG_BUDGET.maximumIncidentEdges) return 'edge-budget'
  if (input.availableNodeCount !== input.requiredDisplayCount) return 'missing-display'
  if (input.displayPartCount > CANVAS_LIVE_DRAG_BUDGET.maximumDisplayParts) return 'part-budget'
  return 'none'
}
