import type { BoardDocument, CanvasNode, CanvasEdge, BpmnNormativeMutationResult } from '../types'
import type { PendingBpmnCreation } from './bpmnCreationRecovery'
import { mergeSavedCanvasRow } from './mergeSavedCanvasRow'
import { rebaseBoardChanges } from '../boardSync'

export interface BpmnRemovalRows { nodes: Record<string, CanvasNode>; edges: Record<string, CanvasEdge> }
export interface BpmnRemovalContext { intent: BpmnRemovalRows; visible?: BpmnRemovalRows; seen: Record<string, boolean> }
export interface BpmnRemovalIntents { nodes: Record<string, 'undo' | 'redo'>; edges: Record<string, 'undo' | 'redo'> }

const sections = ['nodes', 'edges'] as const
function rowsFrom(entry: PendingBpmnCreation, board: BoardDocument): BpmnRemovalRows {
  const result: BpmnRemovalRows = { nodes: {}, edges: {} }
  for (const section of sections) for (const row of entry[section]) {
    const value = Object.hasOwn(board[section], row.id) ? board[section][row.id] : undefined
    if (value) (result[section] as Record<string, CanvasNode | CanvasEdge>)[row.id] = structuredClone(value)
  }
  return result
}
export function removalContext(entry: PendingBpmnCreation, intent: BoardDocument, visible?: BoardDocument): BpmnRemovalContext {
  const current = visible || intent
  return { intent: rowsFrom(entry, intent), visible: visible ? rowsFrom(entry, visible) : undefined,
    seen: Object.fromEntries(sections.flatMap(section => entry[section].map(row => [`${section}:${row.id}`, Object.hasOwn(current[section], row.id)]))) }
}
export function observeRemoval(entry: PendingBpmnCreation, context: BpmnRemovalContext, current: BoardDocument) {
  for (const section of sections) for (const row of entry[section]) {
    const key = `${section}:${row.id}`, present = Object.hasOwn(current[section], row.id)
    if (context.seen[key] !== present || present && !entry.removalIntents?.[section]?.[row.id]) {
      entry.removalIntents ||= { nodes: {}, edges: {} }
      entry.removalIntents[section][row.id] = present ? 'undo' : 'redo'
    }
    context.seen[key] = present
  }
}
export function validRemovalIntents(entry: PendingBpmnCreation) {
  if (!entry.removalIntents) return true
  return sections.every(section => entry.removalIntents?.[section] && Object.entries(entry.removalIntents[section]).every(([id, value]) =>
    entry[section].some(row => row.id === id) && ['undo', 'redo'].includes(value)))
}

/** Recreate the visible Undo from the original local intent. A server-restored
 * row contributes its newer fields; a still-deleted row stays a local restore. */
export function restoreRemovalView(restored: BoardDocument, originalCurrent: BoardDocument, entry: PendingBpmnCreation, authoritative = restored) {
  for (const section of sections) for (const before of entry[section]) {
    const local = Object.hasOwn(originalCurrent[section], before.id) ? originalCurrent[section][before.id] : undefined
    const saved = authoritative[section][before.id]
    if (!local) { delete restored[section][before.id]; continue }
    ;(restored[section] as Record<string, CanvasNode | CanvasEdge>)[before.id] = saved
      ? mergeSavedCanvasRow(before, local, saved) : structuredClone(local)
  }
  restored.order = [...new Set([...restored.order, ...Object.keys(restored.nodes), ...Object.keys(restored.edges)])]
    .filter(id => Object.hasOwn(restored.nodes, id) || Object.hasOwn(restored.edges, id))
}

/** Strip remote fields introduced by reopening back out of the stored local
 * proposal, while retaining any subsequent local edits to that visible row. */
export function removalLocalIntent(entry: PendingBpmnCreation, context: BpmnRemovalContext, baseline: BoardDocument, current: BoardDocument) {
  const view = context.visible || (() => {
    const board = structuredClone(baseline)
    const intent = { ...current, ...context.intent } as BoardDocument
    restoreRemovalView(board, intent, entry)
    return rowsFrom(entry, board)
  })()
  const result = structuredClone(current)
  for (const section of sections) for (const before of entry[section]) {
    const local = current[section][before.id], original = context.intent[section][before.id], visible = view[section][before.id]
    if (!local) { delete result[section][before.id]; continue }
    const value = original && visible
      ? mergeSavedCanvasRow(visible, local, original) : structuredClone(local)
    // Restoration provenance belongs to signed server history, not to a
    // pending local appearance proposal from an older Undo snapshot.
    const metadata = 'node_type' in value ? value.payload : value.style
    const prior = 'node_type' in before ? before.payload : before.style
    if (Object.hasOwn(prior, 'bpmn_draft_restored_from')) metadata.bpmn_draft_restored_from = prior.bpmn_draft_restored_from
    else delete metadata.bpmn_draft_restored_from
    ;(result[section] as Record<string, CanvasNode | CanvasEdge>)[before.id] = value
  }
  return result
}

export function rebaseBpmnRemoval(authoritative: BoardDocument, baseline: BoardDocument, current: BoardDocument,
  entry: PendingBpmnCreation, result: BpmnNormativeMutationResult) {
  const captured = structuredClone(baseline)
  const context = entry.removalContext || removalContext(entry, current, current)
  const local = removalLocalIntent(entry, context, baseline, current)
  for (const section of sections) for (const before of entry[section]) {
    const deleted = section === 'nodes' ? result.deleted_node_ids : result.deleted_edge_ids
    const fresh = authoritative[section][before.id]
    const key = (row: CanvasNode | CanvasEdge) => 'node_type' in row ? row.payload.bpmn_semantic_key : row.style.bpmn_semantic_key
    const intent = local[section][before.id]
    if (!deleted?.includes(before.id) || fresh && (fresh.model_object_id !== before.model_object_id || key(fresh) !== key(before))
        || intent && (intent.model_object_id !== before.model_object_id || key(intent) !== key(before))) {
      throw Object.assign(new Error('A recovered BPMN deletion no longer matches the saved item. Your local draft is kept for review.'), {
        status: 409, body: { detail: { code: 'bpmn_canvas_recovery_needs_review' } },
      })
    }
    const newlyDeleted = entry.removalIntents?.[section]?.[before.id] === 'redo'
      || context.visible?.[section]?.[before.id] && !current[section][before.id]
    // The original delete is acknowledged. A newer server restoration wins
    // unless the user explicitly performed another Delete/Redo after it.
    if (intent && fresh || !intent && newlyDeleted) {
      ;(captured[section] as Record<string, CanvasNode | CanvasEdge>)[before.id] = structuredClone(before)
    } else delete captured[section][before.id]
  }
  return rebaseBoardChanges(authoritative, captured, local)
}
