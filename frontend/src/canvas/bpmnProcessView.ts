import type { BoardDocument, CanvasNode } from '../types'

export interface BpmnProcessViewBindingV1 {
  schema_version: 1
  view_kind: 'business_responsibility' | 'execution_detail'
  lane_basis: 'business_responsibility' | 'execution_actor'
}

export function processViewBinding(node: CanvasNode | null | undefined): BpmnProcessViewBindingV1 | null {
  const value = node?.payload?.bpmn_process_view_binding
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const binding = value as Record<string, unknown>
  if (binding.schema_version !== 1) return null
  if (!['business_responsibility', 'execution_detail'].includes(String(binding.view_kind))) return null
  if (!['business_responsibility', 'execution_actor'].includes(String(binding.lane_basis))) return null
  return binding as unknown as BpmnProcessViewBindingV1
}

export function processViewLegend(binding: BpmnProcessViewBindingV1): string {
  return binding.lane_basis === 'business_responsibility'
    ? 'Lanes show business responsibility. AI classification is shown on each task.'
    : 'Lanes show execution actors. AI classification is shown on each task or subprocess.'
}

export function boardProcessViewLegend(board: BoardDocument): string | null {
  for (const id of board.order) {
    const binding = processViewBinding(board.nodes[id])
    if (binding) return processViewLegend(binding)
  }
  return null
}
