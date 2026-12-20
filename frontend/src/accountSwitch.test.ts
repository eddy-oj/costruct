import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, AUTH_EXPIRED_EVENT, getAccessToken, request, setAccessToken } from './api'
import { bpmnDraftStates, prepareBpmnDraft, rememberBpmnDraft, validateBpmnDraft, type BpmnDraftStatus } from './bpmnDrafts'

function token(user: string, nonce: string) {
  const encode = (value: unknown) => btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode({ sub: user, nonce })}.test-signature`
}
function response(status: number, body: unknown): Response {
  return { status, ok: status >= 200 && status < 300, json: vi.fn().mockResolvedValue(body) } as unknown as Response
}
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}
const privateDraft: BpmnDraftStatus = { storage_available: true, prepared: true, base_id: 'base', project_id: 'project',
  definition_id: 'definition', board_id: 'board', process_id: 'process', definition_revision: 2, board_revision: 7,
  graph_sha256: 'graph', requires_validation: true, pending_edit_count: 1, pending_node_ids: ['task'], pending_edge_ids: [],
  validation: { valid: false, findings: [{ code: 'private_warning', severity: 'warning', message: 'Private note for user A' }] } }

beforeEach(() => { vi.restoreAllMocks(); setAccessToken(token('A', 'old')); bpmnDraftStates.set({}) })
afterEach(() => { vi.restoreAllMocks(); setAccessToken(''); bpmnDraftStates.set({}) })

describe('account changes during canvas work', () => {
  it('clears the previous user’s saved draft warnings when another user signs in', () => {
    rememberBpmnDraft(privateDraft)
    setAccessToken(token('B', 'signed-in'))
    expect(bpmnDraftStates.get()).toEqual({})
  })
  it('discards a previous account’s late successful response', async () => {
    const pending = deferred<Response>()
    vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(pending.promise)
    const result = request('/boards/board/snapshot')
    setAccessToken(token('B', 'signed-in'))
    pending.resolve(response(200, { private: 'user A snapshot' }))
    await expect(result).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(getAccessToken()).toBe(token('B', 'signed-in'))
  })
  it('never retries an old edit with the next account’s token', async () => {
    const pending = deferred<Response>()
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(response(200, { access_token: token('B', 'renewed'), user: { id: 'B' } }))
      .mockResolvedValueOnce(response(200, { saved: true }))
    const result = request('/boards/board/operations', { method: 'POST', body: JSON.stringify({ title: 'User A edit' }) })
    setAccessToken(token('B', 'signed-in'))
    pending.resolve(response(401, { detail: 'Expired old access token' }))
    await expect(result).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(getAccessToken()).toBe(token('B', 'signed-in'))
  })
  it('keeps draft warnings while the same account renews an expired token', async () => {
    rememberBpmnDraft(privateDraft)
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, { detail: 'Expired' }))
      .mockResolvedValueOnce(response(200, { access_token: token('A', 'renewed'), user: { id: 'A' } }))
      .mockResolvedValueOnce(response(200, { saved: true }))
    await expect(request('/boards/board/operations', { method: 'POST' })).resolves.toEqual({ saved: true })
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(Object.values(bpmnDraftStates.get())[0].validation?.findings[0].message).toBe('Private note for user A')
  })
})

it('discards an old body that finishes decoding after an account change', async () => {
  const body = deferred<unknown>()
  const json = vi.fn(() => body.promise)
  vi.spyOn(globalThis, 'fetch').mockResolvedValue({ status: 200, ok: true, json } as unknown as Response)
  const pending = request('/boards/board/snapshot')
  await vi.waitFor(() => expect(json).toHaveBeenCalledOnce())
  setAccessToken(token('B', 'signed-in'))
  body.resolve({ private: 'user A body' })
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
})

it('does not turn an old network error into work for the next account', async () => {
  let reject!: (error: Error) => void
  const network = new Promise<Response>((_resolve, fail) => { reject = fail })
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockReturnValue(network)
  const pending = request('/boards/board/operations', { method: 'POST' })
  setAccessToken(token('B', 'signed-in'))
  reject(new TypeError('Connection dropped'))
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(fetchMock).toHaveBeenCalledOnce()
})

it('does not sign out the next account when an old refresh fails', async () => {
  const refresh = deferred<Response>()
  const expired = vi.fn()
  window.addEventListener(AUTH_EXPIRED_EVENT, expired)
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, { detail: 'Expired' }))
    .mockReturnValueOnce(refresh.promise)
  const pending = request('/boards/board/operations', { method: 'POST' })
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
  setAccessToken(token('B', 'signed-in'))
  refresh.resolve(response(401, { detail: 'Old refresh expired' }))
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(getAccessToken()).toBe(token('B', 'signed-in'))
  expect(expired).not.toHaveBeenCalled()
  window.removeEventListener(AUTH_EXPIRED_EVENT, expired)
})

it('refuses to replay an edit when the refresh cookie belongs to another account', async () => {
  rememberBpmnDraft(privateDraft)
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, { detail: 'Expired' }))
    .mockResolvedValueOnce(response(200, { access_token: token('B', 'refreshed'), user: { id: 'B' } }))
  await expect(request('/boards/board/operations', { method: 'POST' })).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(getAccessToken()).toBe('')
  expect(bpmnDraftStates.get()).toEqual({})
})

it('keeps editing state after a temporary token-renewal connection failure', async () => {
  rememberBpmnDraft(privateDraft)
  vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, { detail: 'Expired' }))
    .mockRejectedValueOnce(new TypeError('Network unavailable'))
  await expect(request('/boards/board/operations', { method: 'POST' })).rejects.toThrow('Network unavailable')
  expect(getAccessToken()).toBe(token('A', 'old'))
  expect(Object.values(bpmnDraftStates.get())[0].requires_validation).toBe(true)
})

it('does not let an old refresh promise erase the new account’s active refresh', async () => {
  const old = deferred<Response>(), next = deferred<Response>()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(old.promise).mockReturnValueOnce(next.promise)
  const first = api.refresh()
  setAccessToken(token('B', 'signed-in'))
  const second = api.refresh()
  old.resolve(response(200, { access_token: token('A', 'renewed'), user: { id: 'A' } }))
  await expect(first).rejects.toMatchObject({ code: 'auth_session_changed' })
  const third = api.refresh()
  expect(third).toBe(second)
  expect(fetchMock).toHaveBeenCalledTimes(2)
  next.resolve(response(200, { access_token: token('B', 'renewed'), user: { id: 'B' } }))
  expect((await third).user.id).toBe('B')
})

it('keeps draft state when an inactivity refresh renews the same account', async () => {
  rememberBpmnDraft(privateDraft)
  vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(200, { access_token: token('A', 'renewed'), user: { id: 'A' } }))
  const renewed = await api.refresh()
  setAccessToken(renewed.access_token)
  expect(Object.values(bpmnDraftStates.get())[0].validation?.findings[0].message).toBe('Private note for user A')
})

it('does not start an old BPMN save after its transport finishes loading for another account', async () => {
  rememberBpmnDraft(privateDraft)
  const fetchMock = vi.spyOn(globalThis, 'fetch')
  const pending = api.applyBpmnNormativeOperations('project', 'definition', {
    format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process', client_request_id: 'old-edit',
    expected_board_revision: 7, expected_definition_revision: 2, expected_graph_sha256: 'graph',
    operations: [{ kind: 'edit_element', semantic_node_key: 'Task', node_type: 'bpmnTask', name: 'User A edit', subtype: 'task' }],
  }, { draft: true })
  setAccessToken(token('B', 'signed-in'))
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(fetchMock).not.toHaveBeenCalled()
})

it('separates pending preparation requests for different accounts on the same board', async () => {
  const old = deferred<Response>(), next = deferred<Response>()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(old.promise).mockReturnValueOnce(next.promise)
  const first = prepareBpmnDraft('project', 'definition', 'board', 'process')
  setAccessToken(token('B', 'signed-in'))
  const second = prepareBpmnDraft('project', 'definition', 'board', 'process')
  old.resolve(response(200, { ...privateDraft, base_id: 'old-base' }))
  await expect(first).rejects.toMatchObject({ code: 'auth_session_changed' })
  const third = prepareBpmnDraft('project', 'definition', 'board', 'process')
  expect(third).toBe(second)
  expect(fetchMock).toHaveBeenCalledTimes(2)
  next.resolve(response(200, { ...privateDraft, base_id: 'new-base', board_revision: 2, validation: undefined }))
  await third
  expect(Object.values(bpmnDraftStates.get())[0].base_id).toBe('new-base')
})

it('does not apply the previous account’s late validation assessment', async () => {
  const validation = deferred<Response>()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(200, privateDraft)).mockReturnValueOnce(validation.promise)
  const pending = validateBpmnDraft('project', 'definition', 'board', 'process')
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
  setAccessToken(token('B', 'signed-in'))
  rememberBpmnDraft({ ...privateDraft, base_id: 'B-base', board_revision: 2, validation: undefined })
  validation.resolve(response(200, { ...privateDraft, validated: false }))
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(Object.values(bpmnDraftStates.get())[0].base_id).toBe('B-base')
})

it('discards an old export response before reading its body', async () => {
  const pendingResponse = deferred<Response>()
  const read = vi.fn().mockResolvedValue(new ArrayBuffer(0))
  vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(pendingResponse.promise)
  const pending = api.exportBpmnDefinition('project', 'definition')
  setAccessToken(token('B', 'signed-in'))
  pendingResponse.resolve({ status: 200, ok: true, headers: new Headers(), arrayBuffer: read } as unknown as Response)
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
  expect(read).not.toHaveBeenCalled()
})

it('discards an export whose binary body arrives after an account change', async () => {
  const bytes = deferred<ArrayBuffer>()
  const read = vi.fn(() => bytes.promise)
  vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({ status: 200, ok: true, headers: new Headers(), arrayBuffer: read } as unknown as Response)
  const pending = api.exportBpmnDefinition('project', 'definition')
  await vi.waitFor(() => expect(read).toHaveBeenCalledOnce())
  setAccessToken(token('B', 'signed-in'))
  bytes.resolve(new ArrayBuffer(0))
  await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
})

it('allows the old logout to finish without affecting a subsequent account', async () => {
  const logout = deferred<Response>()
  vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(logout.promise)
  const pending = api.logout()
  setAccessToken('')
  setAccessToken(token('B', 'signed-in'))
  logout.resolve(response(204, undefined))
  await expect(pending).resolves.toBeUndefined()
  expect(getAccessToken()).toBe(token('B', 'signed-in'))
})
