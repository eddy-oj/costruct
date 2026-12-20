import type { BoardDocument, ID } from '../types'
import { bpmnProcessForNode, isBpmnFlowNode } from './bpmn'

export type BpmnEdgeReconnectionPolicy =
  | { allowed: true }
  | { allowed: false; reason: string }

export const BPMN_EDGE_RECONNECTION_INVALID_MESSAGE =
  'That BPMN connector was not changed. Attach it to another flow node in the same BPMN process.'

/** Keeps endpoint rewiring inside one BPMN process and away from containers or annotations. */
export function bpmnEdgeReconnectionPolicy(
  board: BoardDocument,
  sourceNodeId: ID | null | undefined,
  targetNodeId: ID | null | undefined,
): BpmnEdgeReconnectionPolicy {
  const source = sourceNodeId ? board.nodes[sourceNodeId] : undefined
  const target = targetNodeId ? board.nodes[targetNodeId] : undefined
  if (!source || !target || source.id === target.id || !isBpmnFlowNode(source) || !isBpmnFlowNode(target)) {
    return { allowed: false, reason: BPMN_EDGE_RECONNECTION_INVALID_MESSAGE }
  }
  const sourceProcess = bpmnProcessForNode(board, source)
  const targetProcess = bpmnProcessForNode(board, target)
  if (!sourceProcess || sourceProcess.id !== targetProcess?.id) {
    return { allowed: false, reason: BPMN_EDGE_RECONNECTION_INVALID_MESSAGE }
  }
  return { allowed: true }
}
