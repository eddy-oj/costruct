import type { BoardDocument, BpmnNormativeMutationRequest, BpmnNormativeMutationResult, CanvasNode, CanvasEdge } from '../types'
import { classifyBoardSyncChanges, rebaseBoardChanges } from '../boardSync'
import { keepUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { applyCapturedBpmnChanges, validBpmnRecoveryChange, type BpmnRecoveryChange } from './bpmnRecoveryPatches'
import { removalContext, observeRemoval, removalLocalIntent, rebaseBpmnRemoval, validRemovalIntents, type BpmnRemovalContext, type BpmnRemovalIntents } from './bpmnRemovalRecovery'
import { creationNodeCapture, creationEdgeCapture } from './bpmnCreationCapture'

export interface PendingBpmnCreation {
  projectId: string
  definitionId: string
  request: BpmnNormativeMutationRequest
  nodes: CanvasNode[]
  edges: CanvasEdge[]
  mode?: 'change' | 'remove'
  changes?: BpmnRecoveryChange[]
  removalIntents?: BpmnRemovalIntents
  removalContext?: BpmnRemovalContext // Per-tab view provenance; never written to browser storage.
}
const reviewError = (message: string) => Object.assign(new Error(message), {
  status: 409, body: { detail: { code: 'bpmn_canvas_recovery_needs_review' } },
})

/** One creation transaction is sent at a time. Persist its exact envelope
 * before sending, so an uncertain reply is replayed rather than recreated. */
export function createBpmnCreationRecovery(key: string, projectId: string, boardId: string, initialView?: BoardDocument) {
  let entry: PendingBpmnCreation | null = null
  let invalid = false
  let durable = false
  let latestPersisted = false
  let removal: BpmnRemovalContext | undefined
  try {
    const raw = localStorage.getItem(key)
    const saved = raw && JSON.parse(raw)
    if (saved?.bpmnCreation) {
      const value = saved.bpmnCreation as PendingBpmnCreation
      const request = value.request
      const changing = value.mode === 'change'
      const removing = value.mode === 'remove'
      const supported = removing ? ['remove_bpmn_element'] : changing ? ['move_di_shape', 'translate_di_aggregate', 'detach_boundary_event', 'set_di_edge_route', 'rewire_flow', 'edit_flow_label'] : ['create_node', 'restore_node', 'restore_elements', 'create_flow']
      if (saved.baseline?.id !== boardId || saved.current?.id !== boardId || value.projectId !== projectId
          || typeof value.definitionId !== 'string' || request?.board_id !== boardId
          || request.format !== 'costruct.bpmn.normative-mutation-request.v1'
          || typeof request.client_request_id !== 'string' || typeof request.process_id !== 'string'
          || !Array.isArray(request.operations) || !request.operations.length
          || value.mode !== undefined && !changing && !removing
          || request.operations.some(op => !op || !supported.includes(op.kind)
            || op.kind === 'restore_elements' && (!Array.isArray(op.node_ids) || op.node_ids.length > 1024
              || !op.node_ids.every(id => typeof id === 'string') || new Set(op.node_ids).size !== op.node_ids.length
              || !Array.isArray(op.flows) || op.flows.length > 2048 || !op.node_ids.length && !op.flows.length
              || !op.flows.every(flow => flow?.kind === 'create_flow' && typeof flow.client_edge_id === 'string')
              || new Set(op.flows.map(flow => flow.client_edge_id)).size !== op.flows.length
              || request.operations.length !== 1))
          || !Array.isArray(value.nodes) || !Array.isArray(value.edges)
          || (changing ? !Array.isArray(value.changes) || !value.changes.length || !value.changes.every(validBpmnRecoveryChange) : !value.nodes.length && !value.edges.length)
          || value.nodes.some(node => !node || node.board_id !== boardId || !node.node_type?.startsWith('bpmn'))
          || value.edges.some(edge => !edge || edge.board_id !== boardId || edge.style?.bpmnFlow !== true)) invalid = true
      else if (removing && !validRemovalIntents(value)) invalid = true
      else {
        delete value.removalContext
        entry = value; durable = latestPersisted = true
        if (removing) removal = removalContext(entry, saved.current, initialView)
      }
    }
  } catch { /* Unavailable browser storage still permits saving in this tab. */ }
  const pending = () => {
    if (invalid) throw reviewError('The saved BPMN recovery record needs attention. Your draft has been kept.')
    return entry && structuredClone({ ...entry, ...(removal ? { removalContext: removal } : {}) })
  }
  return {
    pending,
    hasPending: () => Boolean(entry || invalid),
    persisted: () => latestPersisted,
    observe(current: BoardDocument) { if (entry?.mode === 'remove' && removal) observeRemoval(entry, removal, current) },
    preserve(baseline: BoardDocument, current: BoardDocument) {
      if (!entry && !invalid && !classifyBoardSyncChanges(baseline, current).hasContentChanges) return true
      let proposal = current
      if (entry?.mode === 'remove' && removal) {
        observeRemoval(entry, removal, current)
        proposal = removalLocalIntent(entry, removal, baseline, current)
        removal = removalContext(entry, proposal, current)
      }
      const stored = keepUnsavedCanvasChanges(key, baseline, proposal, entry || undefined)
      latestPersisted = stored
      if (entry && stored) durable = true
      return stored
    },
    prepare(value: PendingBpmnCreation, baseline: BoardDocument, current: BoardDocument) {
      if (pending()) throw reviewError('Finish recovering the previous BPMN creation or change before sending another one.')
      entry = structuredClone(value)
      delete entry.removalContext
      if (entry.mode === 'remove') {
        removal = removalContext(entry, current, current)
        observeRemoval(entry, removal, current)
      }
      durable = keepUnsavedCanvasChanges(key, baseline, current, entry)
      latestPersisted = durable
    },
    complete(baseline: BoardDocument, current: BoardDocument) {
      // The updated baseline/current pair and removal of the request must be
      // one write: a crash must never replay an old draft without its identity.
      const stored = keepUnsavedCanvasChanges(key, baseline, current, null)
      latestPersisted = stored
      if (durable && !stored) throw reviewError('The BPMN edit saved, but this browser could not update its recovery copy. Free some browser storage and retry.')
      entry = null
      removal = undefined
      durable = stored
    },
  }
}

/** After exact replay, use fresh authority rather than an old receipt. Only
 * changes made after the creation was sent are reapplied to the created rows. */
export function rebaseRecoveredBpmnCreation(
  authoritative: BoardDocument, baseline: BoardDocument, current: BoardDocument,
  entry: PendingBpmnCreation, result: BpmnNormativeMutationResult,
) {
  if (authoritative.id !== entry.request.board_id || baseline.id !== authoritative.id || current.id !== authoritative.id
      || result.board_id !== authoritative.id || result.project_id !== entry.projectId
      || result.definition_id !== entry.definitionId || authoritative.revision < result.board_revision
      || !Array.isArray(result.changed_nodes) || !Array.isArray(result.changed_edges)) {
    throw reviewError('The latest BPMN board could not be matched to this saved creation. Your draft has been kept.')
  }
  const captured = structuredClone(baseline)
  if (entry.mode === 'remove') return rebaseBpmnRemoval(authoritative, baseline, current, entry, result)
  if (entry.mode === 'change') {
    for (const change of entry.changes || []) {
      const section = change.entity === 'node' ? 'nodes' : 'edges'
      const fresh = authoritative[section][change.id]
      const accepted = (change.entity === 'node' ? result.changed_nodes : result.changed_edges).find(row => row.id === change.id)
      if (!validBpmnRecoveryChange(change) || !accepted
          || change.modelObjectId !== accepted.model_object_id
          || (!fresh && Object.hasOwn(current[section], change.id))
          || fresh && fresh.model_object_id !== accepted.model_object_id) {
        throw reviewError('A saved BPMN element was removed or replaced after your edit. Your draft is kept for review; it will not be created again.')
      }
    }
    applyCapturedBpmnChanges(captured, entry.changes || [], authoritative)
    return rebaseBoardChanges(authoritative, captured, current)
  }
  const local = structuredClone(current)
  for (const [rows, savedRows, target, receiptRows] of [
    [entry.nodes, authoritative.nodes, captured.nodes, result.changed_nodes],
    [entry.edges, authoritative.edges, captured.edges, result.changed_edges || []],
  ] as const) {
    for (const row of rows) {
      const fresh = savedRows[row.id]
      const accepted = receiptRows.find(item => item.id === row.id)
      const localRows = row.board_id === current.id && ('node_type' in row ? current.nodes : current.edges)
      const alreadyRemoved = !fresh && localRows && !Object.hasOwn(localRows, row.id)
      if (!accepted || !alreadyRemoved && (!fresh || fresh.model_object_id !== accepted.model_object_id)) {
        throw reviewError('A recovered BPMN element was removed or replaced after saving. Your local draft is kept for review; it will not be created again.')
      }
      const comparison = 'node_type' in row
        ? creationNodeCapture(entry, row, accepted as CanvasNode) : creationEdgeCapture(entry, row, accepted as CanvasEdge, result, baseline, current)
      ;(target as Record<string, CanvasNode | CanvasEdge>)[row.id] = comparison
      const live = 'node_type' in row ? local.nodes[row.id] : local.edges[row.id]
      if (live) {
        const metadata = 'node_type' in live ? live.payload : live.style
        const original = 'node_type' in comparison ? comparison.payload : comparison.style
        if (Object.hasOwn(original, 'bpmn_draft_restored_from')) metadata.bpmn_draft_restored_from = original.bpmn_draft_restored_from
        else delete metadata.bpmn_draft_restored_from
      }
    }
  }
  return rebaseBoardChanges(authoritative, captured, local)
}

// Retain the creation exports and stored field for existing browser drafts.
// Both creation and geometry transactions now use the same atomic protocol.
export const createBpmnCanvasRecovery = createBpmnCreationRecovery
export const rebaseRecoveredBpmnCanvas = rebaseRecoveredBpmnCreation
