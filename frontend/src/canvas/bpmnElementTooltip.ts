import type { BoardDocument, BpmnNodeKind, CanvasNode } from '../types'
import {
  bpmnLaneForNode,
  bpmnParticipantBoundaryLabel,
  bpmnPoolForNode,
  bpmnProcessForNode,
  isBpmnNode,
  isBpmnStructuralNode,
} from './bpmn'
import { laneActorHeading } from './bpmnLaneActorBinding'
import { DelayedTooltipController } from './bpmnLaneTooltip'

export const BPMN_ELEMENT_TOOLTIP_DELAY_MS = 100

export interface BpmnElementTooltipTarget {
  id: string
  name: string
  type: string
  lane?: string
  pool?: string
  x: number
  y: number
}

const TYPE_NAMES: Partial<Record<BpmnNodeKind, string>> = {
  bpmnTask: 'Task',
  bpmnSubProcess: 'Subprocess',
  bpmnCallActivity: 'Call activity',
  bpmnStartEvent: 'Start event',
  bpmnBoundaryEvent: 'Boundary event',
  bpmnIntermediateEvent: 'Intermediate event',
  bpmnEndEvent: 'End event',
  bpmnGateway: 'Gateway',
  bpmnDataObject: 'Data object',
  bpmnDataStore: 'Data store',
  bpmnDataInput: 'Data input',
  bpmnDataOutput: 'Data output',
  bpmnAnnotation: 'Annotation',
  bpmnGroup: 'Group',
  bpmnConversation: 'Conversation',
  bpmnSubConversation: 'Sub-conversation',
  bpmnCallConversation: 'Call conversation',
}

function readableSubtype(value: unknown) {
  return String(value || '')
    .replace(/^bpmn/i, '')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .trim()
    .toLowerCase()
}

function withSubtype(subtype: string, suffix: string, fallback: string) {
  if (!subtype || subtype === suffix.toLowerCase()) return fallback
  if (subtype.endsWith(` ${suffix.toLowerCase()}`)) return subtype.replace(/^./, (value) => value.toUpperCase())
  return `${subtype.replace(/^./, (value) => value.toUpperCase())} ${suffix}`
}

export function bpmnElementTypeLabel(node: Pick<CanvasNode, 'node_type' | 'payload'>) {
  if (node.node_type === 'bpmnTask') {
    return withSubtype(readableSubtype(node.payload.bpmn_task_type || 'task'), 'task', 'Task')
  }
  if (node.node_type === 'bpmnGateway') {
    return withSubtype(readableSubtype(node.payload.bpmn_gateway_type || 'exclusive'), 'gateway', 'Gateway')
  }
  if (['bpmnStartEvent', 'bpmnBoundaryEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent'].includes(node.node_type)) {
    const rawDefinition = readableSubtype(node.payload.bpmn_event_definition)
    const definition = rawDefinition === 'none' ? '' : rawDefinition
    const eventName = TYPE_NAMES[node.node_type as BpmnNodeKind] || 'Event'
    return definition ? `${definition.replace(/^./, (value) => value.toUpperCase())} ${eventName.toLowerCase()}` : eventName
  }
  return TYPE_NAMES[node.node_type as BpmnNodeKind] || 'BPMN element'
}

export function bpmnElementTooltipTarget(
  board: BoardDocument,
  node: CanvasNode | undefined | null,
  point: { x: number; y: number },
): BpmnElementTooltipTarget | null {
  if (!isBpmnNode(node) || isBpmnStructuralNode(node)) return null
  const name = String(node.label.text || '').trim()
  if (!name) return null
  const lane = bpmnLaneForNode(board, node)
  const pool = bpmnPoolForNode(board, node)
  const process = bpmnProcessForNode(board, node)
  const poolContext = pool || process
  return {
    id: node.id,
    name,
    type: bpmnElementTypeLabel(node),
    ...(lane ? { lane: laneActorHeading(lane) } : {}),
    ...(poolContext ? { pool: bpmnParticipantBoundaryLabel(poolContext) } : {}),
    x: point.x,
    y: point.y,
  }
}

export class BpmnElementTooltipController extends DelayedTooltipController<BpmnElementTooltipTarget> {
  constructor(show: (target: BpmnElementTooltipTarget) => void, hide: () => void, delayMs = BPMN_ELEMENT_TOOLTIP_DELAY_MS) {
    super(show, hide, delayMs)
  }
}
