import { authSessionRevision, assertAuthSession, onAuthSessionChange } from './authSession'
import { atom } from 'nanostores'
import { request } from './api'
import { isTransientNormativeConflict } from './bpmnNormativeAuthority'
import type { BpmnNormativeMutationRequest, BpmnNormativeMutationResult } from './types'

export interface BpmnDraftStatus {
  storage_available: boolean
  prepared: boolean
  base_id: string | null
  project_id: string
  definition_id: string
  board_id: string
  process_id: string
  definition_revision: number
  board_revision: number
  graph_sha256: string | null
  requires_validation: boolean
  pending_edit_count: number
  pending_node_ids: string[]
  pending_edge_ids: string[]
  validation?: { valid: boolean; findings: Array<{code: string; severity: string; message: string; element_refs?: string[]; data?: {node_ids?: string[]; edge_ids?: string[]}}> }
}
export const bpmnDraftStates = atom<Record<string, BpmnDraftStatus>>({})
const preparing = new Map<string, Promise<BpmnDraftStatus>>()
onAuthSessionChange(() => { bpmnDraftStates.set({}); preparing.clear() })
const key = (boardId: string, definitionId: string, processId: string) => `${boardId}:${definitionId}:${processId}`
const prefix = (projectId: string, definitionId: string) => `/projects/${projectId}/bpmn/definitions/${definitionId}/drafts`

export function rememberBpmnDraft(status: BpmnDraftStatus) {
  const id = key(status.board_id, status.definition_id, status.process_id)
  const states = bpmnDraftStates.get()
  if (states[id] && states[id].board_revision > status.board_revision) return
  bpmnDraftStates.set({ ...states, [id]: status })
}
export function clearBpmnDraft(projectId: string, definitionId: string, boardId: string, processId: string, throughRevision = Infinity) {
  const id = key(boardId, definitionId, processId)
  const states = { ...bpmnDraftStates.get() }
  if (states[id]?.project_id === projectId && states[id].board_revision <= throughRevision) { delete states[id]; bpmnDraftStates.set(states) }
}
export async function readBpmnDraft(projectId: string, definitionId: string, boardId: string, processId: string) {
  const session = authSessionRevision()
  const search = new URLSearchParams({ board_id: boardId, process_id: processId })
  const status = await request<BpmnDraftStatus>(`${prefix(projectId, definitionId)}?${search}`)
  assertAuthSession(session)
  rememberBpmnDraft(status)
  return status
}
export function prepareBpmnDraft(projectId: string, definitionId: string, boardId: string, processId: string) {
  const session = authSessionRevision()
  const id = key(boardId, definitionId, processId)
  const current = bpmnDraftStates.get()[id]
  if (current?.prepared && current.base_id) return Promise.resolve(current)
  const pending = preparing.get(id)
  if (pending) return pending
  const promise = request<BpmnDraftStatus>(`${prefix(projectId, definitionId)}/prepare`, {
    method: 'POST', body: JSON.stringify({ board_id: boardId, process_id: processId }),
  }).then(status => { assertAuthSession(session); rememberBpmnDraft(status); return status })
    .finally(() => { if (preparing.get(id) === promise) preparing.delete(id) })
  preparing.set(id, promise)
  return promise
}
function errorCode(error: unknown) { return (error as {body?: {detail?: {code?: string}}})?.body?.detail?.code }
function storageUnavailable(error: unknown) {
  const value = error as {status?: number; body?: {detail?: unknown}}
  return errorCode(error) === 'bpmn_draft_storage_unavailable' || (value.status === 404 && value.body?.detail === 'Not Found')
}
async function applyCanonical(projectId: string, definitionId: string, payload: BpmnNormativeMutationRequest) {
  const session = authSessionRevision()
  const result = await request<BpmnNormativeMutationResult>(`/projects/${projectId}/bpmn/definitions/${definitionId}/normative/operations`, {
    method: 'POST', body: JSON.stringify(payload),
  })
  assertAuthSession(session)
  clearBpmnDraft(projectId, definitionId, payload.board_id, payload.process_id, result.board_revision)
  return result
}
export function applyBpmnOperations(projectId: string, definitionId: string, payload: BpmnNormativeMutationRequest, options: {draft?: boolean} = {}) {
  return options.draft ? applyDraftOrCanonical(projectId, definitionId, payload) : applyCanonical(projectId, definitionId, payload)
}
export async function applyDraftOrCanonical(projectId: string, definitionId: string, payload: BpmnNormativeMutationRequest) {
  const session = authSessionRevision()
  const canonical = () => {
    assertAuthSession(session)
    if (payload.operations.some(operation => operation.kind === 'restore_elements')) {
      const message = 'This large Undo needs recoverable draft storage. Your changes are kept here; retry when it is available.'
      throw Object.assign(new Error(message), { status: 409, body: { detail: { code: 'bpmn_draft_storage_unavailable', message } } })
    }
    return applyCanonical(projectId, definitionId, payload)
  }
  const supported = new Set(['edit_element', 'edit_flow_label', 'move_di_shape', 'set_di_edge_route', 'translate_di_aggregate', 'detach_boundary_event', 'rewire_flow', 'create_flow', 'create_node', 'restore_node', 'restore_elements', 'remove_bpmn_element'])
  if (!payload.operations.every(operation => supported.has(operation.kind))) return canonical()
  const cached = bpmnDraftStates.get()[key(payload.board_id, definitionId, payload.process_id)]
  if (cached && payload.expected_definition_revision > cached.definition_revision) clearBpmnDraft(projectId, definitionId, payload.board_id, payload.process_id)
  let status: BpmnDraftStatus
  try { status = await prepareBpmnDraft(projectId, definitionId, payload.board_id, payload.process_id) }
  catch (error) { assertAuthSession(session); if (storageUnavailable(error)) return canonical(); throw error }
  assertAuthSession(session)
  if (!status.storage_available) return canonical()
  if (!status.prepared || !status.base_id) throw new Error('This process changed while its draft was being prepared. Try saving again.')
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const result = await request<BpmnNormativeMutationResult>(`${prefix(projectId, definitionId)}/operations`, {
        method: 'POST', body: JSON.stringify({ base_id: status.base_id, board_id: payload.board_id, process_id: payload.process_id,
          client_request_id: payload.client_request_id, expected_board_revision: Math.max(payload.expected_board_revision, status.board_revision), operations: payload.operations }),
      })
      assertAuthSession(session)
      rememberBpmnDraft({ ...status, requires_validation: true, board_revision: result.board_revision,
        pending_edit_count: result.pending_edit_count || status.pending_edit_count+1,
        pending_node_ids: result.pending_node_ids || result.changed_nodes.map(node => node.id),
        pending_edge_ids: result.pending_edge_ids || (result.changed_edges || []).map(edge => edge.id), validation: undefined })
      return result
    } catch (error) {
      assertAuthSession(session)
      if (errorCode(error) === 'bpmn_draft_operation_unsupported' && !status.requires_validation
        && payload.operations.every(operation => operation.kind !== 'edit_element')) return canonical()
      const replacedBaseline = errorCode(error) === 'bpmn_draft_authority_drift'
      if (attempt === 2 || (!isTransientNormativeConflict(error) && !replacedBaseline)) throw error
      const fresh = await readBpmnDraft(projectId, definitionId, payload.board_id, payload.process_id)
      assertAuthSession(session)
      if (replacedBaseline && (!fresh.prepared || fresh.base_id === status.base_id)) throw error
      status = fresh
    }
  }
  throw new Error('The draft save did not complete. Your edit is still visible; try saving again.')
}
export async function validateBpmnDraft(projectId: string, definitionId: string, boardId: string, processId: string) {
  const session = authSessionRevision()
  let status: BpmnDraftStatus
  try { status = await readBpmnDraft(projectId, definitionId, boardId, processId) }
  catch (error) { assertAuthSession(session); if (storageUnavailable(error)) return null; throw error }
  assertAuthSession(session)
  if (!status.requires_validation || !status.base_id) return null
  const result = await request<(BpmnNormativeMutationResult & {validated: true; base_id: string}) | (BpmnDraftStatus & {validated: false})>(
    `${prefix(projectId, definitionId)}/validate`, { method: 'POST', body: JSON.stringify({ base_id: status.base_id,
      board_id: boardId, process_id: processId, expected_board_revision: status.board_revision }) })
  assertAuthSession(session)
  if (result.validated) {
    rememberBpmnDraft({ ...status, prepared: true, base_id: result.base_id, requires_validation: false,
      definition_revision: result.definition_revision, board_revision: result.board_revision, graph_sha256: result.result_graph_sha256,
      pending_edit_count: 0, pending_node_ids: [], pending_edge_ids: [], validation: undefined })
  } else rememberBpmnDraft(result)
  return result
}
