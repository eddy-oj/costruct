import type { BpmnFinancialControl } from '../types'
import { DelayedTooltipController } from './bpmnLaneTooltip'

export const BPMN_CONTROL_BADGE_TOOLTIP_DELAY_MS = 80

export interface BpmnControlBadgeTooltipTarget {
  id: string
  title: string
  summary: string
  x: number
  y: number
}

function readable(value: string) {
  return value.replaceAll('_', ' ')
}

function controlName(control: BpmnFinancialControl) {
  return control.name.trim() || control.control_id.trim() || 'Unnamed control'
}

function controlSummary(control: BpmnFinancialControl) {
  const metadata = [
    control.name.trim() && control.control_id.trim() ? control.control_id.trim() : '',
    readable(control.control_type),
    readable(control.execution_type),
    readable(control.status),
    readable(control.testing_status),
  ].filter(Boolean).join(' · ')
  return control.description.trim() ? `${control.description.trim()}\n${metadata}` : metadata
}

export function bpmnControlBadgeTooltipTarget(
  nodeId: string,
  controls: BpmnFinancialControl[],
  point: { x: number; y: number },
): BpmnControlBadgeTooltipTarget {
  const count = controls.length
  return {
    id: nodeId,
    title: count === 1 ? controlName(controls[0]) : `${count} governance controls`,
    summary: count === 1
      ? controlSummary(controls[0])
      : `${controls.slice(0, 3).map((control) => `• ${controlName(control)} — ${readable(control.status)}, ${readable(control.testing_status)}`).join('\n')}${count > 3 ? `\n• +${count - 3} more` : ''}`,
    x: point.x,
    y: point.y,
  }
}

export class BpmnControlBadgeTooltipController extends DelayedTooltipController<BpmnControlBadgeTooltipTarget> {
  constructor(show: (target: BpmnControlBadgeTooltipTarget) => void, hide: () => void, delayMs = BPMN_CONTROL_BADGE_TOOLTIP_DELAY_MS) {
    super(show, hide, delayMs)
  }
}
