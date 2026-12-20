import { invalidateAuthSession } from './authSession'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { request } from './api'
import { applyBpmnOperations, applyDraftOrCanonical, bpmnDraftStates, clearBpmnDraft, rememberBpmnDraft, validateBpmnDraft, type BpmnDraftStatus } from './bpmnDrafts'
import type { BpmnNormativeMutationRequest, BpmnNormativeMutationResult } from './types'
vi.mock('./api', () => ({ request: vi.fn() }))

const status: BpmnDraftStatus = { storage_available: true, prepared: true, base_id: 'base', project_id: 'project', definition_id: 'definition',
  board_id: 'board', process_id: 'process', definition_revision: 2, board_revision: 3, graph_sha256: 'graph', requires_validation: false,
  pending_edit_count: 0, pending_node_ids: [], pending_edge_ids: [] }
const payload: BpmnNormativeMutationRequest = { format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process',
  client_request_id: 'same-request', expected_board_revision: 3, expected_definition_revision: 2, expected_graph_sha256: 'graph', operations: [
    { kind: 'edit_element', semantic_node_key: 'Task', node_type: 'bpmnTask', name: 'Updated', subtype: 'task' }] }
const result = { format: 'costruct.bpmn.draft-edit-result.v1', operation: 'draft_canvas_patch', definition_id: 'definition', board_revision: 4,
  definition_revision: 2, project_id: 'project', board_id: 'board', process_id: 'process', changed_nodes: [], changed_edges: [], requires_validation: true,
  pending_edit_count: 1, pending_node_ids: ['task'], pending_edge_ids: [] } as unknown as BpmnNormativeMutationResult
const mock = vi.mocked(request)
beforeEach(() => { mock.mockReset(); bpmnDraftStates.set({}) })

describe('recoverable BPMN save transport', () => {
  it('prepares once and sends typed draft intents without requesting canonical authority', async () => {
    mock.mockResolvedValueOnce(status).mockResolvedValueOnce(result)
    expect(await applyDraftOrCanonical('project', 'definition', payload)).toEqual(result)
    expect(mock.mock.calls.map(call => call[0])).toEqual(['/projects/project/bpmn/definitions/definition/drafts/prepare', '/projects/project/bpmn/definitions/definition/drafts/operations'])
    const body = JSON.parse(String(mock.mock.calls[1][1]?.body))
    expect(body.client_request_id).toBe('same-request')
    expect(body.base_id).toBe('base')
    expect(body).not.toHaveProperty('after_rows')
  })
  it('retries a revision conflict against draft status with the same request ID', async () => {
    mock.mockResolvedValueOnce(status).mockRejectedValueOnce({ status: 409, body: { detail: { code: 'stale_board_revision' } } })
      .mockResolvedValueOnce({ ...status, board_revision: 4 }).mockResolvedValueOnce({ ...result, board_revision: 5 })
    await applyDraftOrCanonical('project', 'definition', payload)
    const writes = mock.mock.calls.filter(call => call[0].endsWith('/drafts/operations')).map(call => JSON.parse(String(call[1]?.body)))
    expect(writes.map(write => write.client_request_id)).toEqual(['same-request', 'same-request'])
    expect(writes.map(write => write.expected_board_revision)).toEqual([3, 4])
  })
  it.each([403, 500])('does not hide a %s failure by switching save paths', async code => {
    const error = { status: code, body: { detail: { code: 'hard_failure' } } }
    mock.mockResolvedValueOnce(status).mockRejectedValueOnce(error)
    await expect(applyDraftOrCanonical('project', 'definition', payload)).rejects.toEqual(error)
    expect(mock).toHaveBeenCalledTimes(2)
  })
  it('keeps warnings and draft state after unsuccessful validation', async () => {
    const pending = { ...status, requires_validation: true, pending_edit_count: 1, pending_node_ids: ['task'] }
    const assessment = { ...pending, validated: false, validation: { valid: false, findings: [{ code: 'name_required', severity: 'warning', message: 'Enter a name' }] } }
    mock.mockResolvedValueOnce(pending).mockResolvedValueOnce(assessment)
    expect(await validateBpmnDraft('project', 'definition', 'board', 'process')).toEqual(assessment)
    expect(Object.values(bpmnDraftStates.get())[0].requires_validation).toBe(true)
  })
  it('cannot let an older reply clear or downgrade a newer draft state', () => {
    rememberBpmnDraft({ ...status, board_revision: 9, requires_validation: true, pending_edit_count: 2 })
    rememberBpmnDraft({ ...status, board_revision: 8 })
    clearBpmnDraft('project', 'definition', 'board', 'process', 8)
    expect(Object.values(bpmnDraftStates.get())[0].board_revision).toBe(9)
    expect(Object.values(bpmnDraftStates.get())[0].requires_validation).toBe(true)
  })
  it('falls back for a deployment without draft storage', async () => {
    mock.mockRejectedValueOnce({ status: 503, body: { detail: { code: 'bpmn_draft_storage_unavailable' } } }).mockResolvedValueOnce(result)
    await applyDraftOrCanonical('project', 'definition', payload)
    expect(mock.mock.calls[1][0]).toContain('/normative/operations')
  })
  it('accepts a verified replacement baseline after another editor validates', async () => {
    mock.mockResolvedValueOnce(status).mockRejectedValueOnce({ status: 409, body: { detail: { code: 'bpmn_draft_authority_drift' } } })
      .mockResolvedValueOnce({ ...status, base_id: 'new-base', board_revision: 5 }).mockResolvedValueOnce({ ...result, board_revision: 6 })
    await applyDraftOrCanonical('project', 'definition', payload)
    expect(JSON.parse(String(mock.mock.calls[3][1]?.body)).base_id).toBe('new-base')
  })
})


describe('account changes between draft save requests', () => {
  it('does not use the canonical fallback after the account changes during preparation', async () => {
    mock.mockImplementationOnce(async () => {
      invalidateAuthSession()
      throw { status: 503, body: { detail: { code: 'bpmn_draft_storage_unavailable' } } }
    })
    await expect(applyDraftOrCanonical('project', 'definition', payload)).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(mock).toHaveBeenCalledTimes(1)
  })
  it('does not send an edit after preparation finishes under a different account', async () => {
    mock.mockImplementationOnce(async () => { invalidateAuthSession(); return status })
    await expect(applyDraftOrCanonical('project', 'definition', payload)).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(mock).toHaveBeenCalledTimes(1)
    expect(bpmnDraftStates.get()).toEqual({})
  })
  it('does not retry a conflict when reading the new revision changes the account', async () => {
    mock.mockResolvedValueOnce(status).mockRejectedValueOnce({ status: 409, body: { detail: { code: 'stale_board_revision' } } })
      .mockImplementationOnce(async () => { invalidateAuthSession(); return { ...status, board_revision: 4 } })
    await expect(applyDraftOrCanonical('project', 'definition', payload)).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(mock).toHaveBeenCalledTimes(3)
    expect(bpmnDraftStates.get()).toEqual({})
  })
  it('does not clear the next account warnings after an old canonical reply', async () => {
    const nextDraft = { ...status, board_revision: 9, requires_validation: true, pending_edit_count: 2 }
    mock.mockImplementationOnce(async () => {
      invalidateAuthSession()
      rememberBpmnDraft(nextDraft)
      return { ...result, board_revision: 10 }
    })
    await expect(applyBpmnOperations('project', 'definition', payload)).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(Object.values(bpmnDraftStates.get())).toEqual([nextDraft])
  })
  it('does not validate an old draft after the account changes while reading status', async () => {
    mock.mockImplementationOnce(async () => {
      invalidateAuthSession()
      return { ...status, requires_validation: true, pending_edit_count: 1 }
    })
    await expect(validateBpmnDraft('project', 'definition', 'board', 'process')).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(mock).toHaveBeenCalledTimes(1)
  })
})


describe('whole-process movement after unfinished title saves', () => {
  it('uses the native draft transport for a move and an authored route while validation is pending', async () => {
    rememberBpmnDraft({ ...status, requires_validation: true, pending_edit_count: 1, pending_node_ids: ['task'] })
    const operations: BpmnNormativeMutationRequest['operations'] = [
      { kind: 'translate_di_aggregate', semantic_root_key: 'Process', dx: 80, dy: 40 },
      { kind: 'set_di_edge_route', semantic_edge_key: 'Flow', source_side: 'right', target_side: 'left', source_offset: .5, target_offset: .5, waypoints: [{ x: 250, y: 120 }] },
    ]
    mock.mockResolvedValueOnce({ ...result, pending_edit_count: 2 })
    await applyBpmnOperations('project', 'definition', { ...payload, operations }, { draft: true })
    expect(mock.mock.calls.map(call => call[0])).toEqual(['/projects/project/bpmn/definitions/definition/drafts/operations'])
    expect(JSON.parse(String(mock.mock.calls[0][1]?.body))).toMatchObject({ base_id: 'base', operations })
    expect(Object.values(bpmnDraftStates.get())[0]).toMatchObject({ requires_validation: true, pending_edit_count: 2 })
  })
})

describe('bounded grouped draft restoration',()=>{
  beforeEach(()=>{vi.mocked(request).mockReset();bpmnDraftStates.set({})})
  it('sends the exact grouped request to draft storage',async()=>{
    const operations:BpmnNormativeMutationRequest['operations']=[{kind:'restore_elements',node_ids:['task'],flows:[]}]
    vi.mocked(request).mockResolvedValueOnce(status).mockResolvedValueOnce(result)
    await applyDraftOrCanonical('project','definition',{...payload,operations})
    expect(vi.mocked(request).mock.calls.map(call=>call[0])).toEqual(['/projects/project/bpmn/definitions/definition/drafts/prepare','/projects/project/bpmn/definitions/definition/drafts/operations'])
    expect(JSON.parse(String(vi.mocked(request).mock.calls[1][1]?.body))).toMatchObject({client_request_id:payload.client_request_id,operations})
  })
  it('keeps a large Undo recoverable when draft storage is unavailable without sending an unsupported canonical mutation',async()=>{
    const operations:BpmnNormativeMutationRequest['operations']=[{kind:'restore_elements',node_ids:['task'],flows:[]}]
    vi.mocked(request).mockResolvedValueOnce({...status,storage_available:false})
    await expect(applyDraftOrCanonical('project','definition',{...payload,operations})).rejects.toMatchObject({status:409,body:{detail:{code:'bpmn_draft_storage_unavailable'}}})
    expect(vi.mocked(request).mock.calls).toHaveLength(1)
  })
})
