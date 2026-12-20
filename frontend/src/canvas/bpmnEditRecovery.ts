import { isTransientNormativeConflict } from '../bpmnNormativeAuthority'
import { assertAuthSession, authSessionRevision, onAuthSessionChange } from '../authSession'
import type { BpmnEditElementOperation, BpmnNormativeMutationRequest, CanvasNode } from '../types'
import type { CanvasStore } from './engine/store'
import { bpmnNodeDefaults, bpmnNodeSize, bpmnProcessForNode, isBpmnNodeKind } from './bpmn'

export const BPMN_PENDING_FIELDS = Symbol.for('canvas.bpmn.pending-edit-fields')
export const BPMN_PENDING_REQUEST = Symbol.for('canvas.bpmn.pending-edit-request')
export type PendingBpmnOperation = BpmnEditElementOperation & {
  view_binding?: unknown; agent_binding?: unknown; catalogue_binding?: unknown
  primary_participant_name?: string; actor_binding_source_revision_id?: string | null
}
export interface PendingBpmnEdit {
  id: string; projectId: string; boardId: string; definitionId: string; processId: string; nodeId: string
  operation: PendingBpmnOperation; draft: boolean; attempted: boolean; review?: boolean; request?: BpmnNormativeMutationRequest
}
export interface BpmnRecoveryState {
  state: 'saving' | 'offline' | 'attention' | 'saved'; pending: number; persisted: boolean; message: string
}
export function bpmnAwareCanvasStatus(status: string, recovery?: Pick<BpmnRecoveryState, 'state' | 'pending'>) {
  if (status !== 'saved' || !recovery?.pending) return status
  return recovery.state === 'attention' ? 'save failed' : recovery.state === 'offline' ? 'offline' : 'saving'
}
export class BpmnEditQueuedError extends Error {
  readonly queued = true
  constructor(message: string, readonly retryable: boolean, readonly persisted: boolean) { super(message) }
}
export function retryableBpmnSave(error: unknown) {
  const status = (error as {status?: number})?.status
  return status === undefined || status >= 500 || [408, 429].includes(status) || isTransientNormativeConflict(error)
}
export function bpmnRecoveryError(message: string, status = 409) {
  return Object.assign(new Error(message), { status })
}
const bindingKeys = {
  actor_binding: 'bpmn_actor_binding', actor_binding_source_revision_id: 'bpmn_actor_binding_source_revision_id',
  agent_binding: 'bpmn_agent_activity_binding', view_binding: 'bpmn_process_view_binding',
  catalogue_binding: 'bpmn_process_catalogue_binding', primary_participant_name: 'bpmn_participant_name',
} as const

export function showPendingBpmnEdit(store: CanvasStore, entry: PendingBpmnEdit) {
  if (!Object.hasOwn(store.doc.board.nodes, entry.nodeId)) return false
  const original = store.doc.board.nodes[entry.nodeId]
  const process = bpmnProcessForNode(store.doc.board, original)
  if (!process || process.id !== entry.processId || original.board_id !== entry.boardId) return false
  const key = String(original.payload.bpmn_semantic_key || original.id)
  if (entry.operation.semantic_node_key !== key && !(entry.operation.semantic_node_key === original.id && !entry.attempted)) return false
  const prior = store.$nodeEditPreviews.get()[entry.nodeId]
  const current = { ...original, ...prior }
  const payload = { ...current.payload }
  for (const key of ['bpmn_task_type', 'bpmn_gateway_type', 'bpmn_event_definition']) delete payload[key]
  const operation = entry.operation
  if (operation.node_type === 'bpmnTask') payload.bpmn_task_type = operation.subtype || 'task'
  if (operation.node_type === 'bpmnGateway') payload.bpmn_gateway_type = operation.subtype || 'exclusive'
  if (operation.node_type.includes('Event')) payload.bpmn_event_definition = operation.subtype === 'none' ? '' : operation.subtype
  payload.bpmn_kind = operation.node_type.replace(/^bpmn/, '').replace(/^[A-Z]/, value => value.toLowerCase())
  const fields = new Set<string>(Object.getOwnPropertyDescriptor(prior || {}, BPMN_PENDING_FIELDS)?.value || [])
  for (const [field, target] of Object.entries(bindingKeys)) {
    if (!Object.hasOwn(operation, field)) continue
    fields.add(target)
    const value = (operation as unknown as Record<string, unknown>)[field]
    if (value === null && field !== 'actor_binding_source_revision_id') delete payload[target]
    else payload[target] = structuredClone(value)
  }
  // A changed actor without a selected source revision explicitly clears the old selection.
  if (Object.hasOwn(operation, 'actor_binding') && !Object.hasOwn(operation, 'actor_binding_source_revision_id')) delete payload.bpmn_actor_binding_source_revision_id
  const preview: Partial<CanvasNode> = { node_type: operation.node_type, payload,
    label: { ...current.label, text: operation.name, anchor: bpmnNodeDefaults(operation.node_type).label.anchor } }
  if (!entry.draft && current.node_type !== operation.node_type) {
    const size = bpmnNodeSize(operation.node_type)
    Object.assign(preview, size, { x: original.x + (original.width - size.width) / 2, y: original.y + (original.height - size.height) / 2 })
  }
  Object.defineProperty(preview, BPMN_PENDING_FIELDS, { value: fields })
  Object.defineProperty(preview, BPMN_PENDING_REQUEST, { value: entry.id })
  store.$nodeEditPreviews.set({ ...store.$nodeEditPreviews.get(), [entry.nodeId]: preview })
  return true
}
export function acknowledgePendingBpmnEdit(store: CanvasStore, entry: PendingBpmnEdit) {
  const previews = { ...store.$nodeEditPreviews.get() }
  if (Object.getOwnPropertyDescriptor(previews[entry.nodeId] || {}, BPMN_PENDING_REQUEST)?.value === entry.id) {
    delete previews[entry.nodeId]; store.$nodeEditPreviews.set(previews)
  }
}

export interface BpmnRecoveryOptions {
  store: CanvasStore; projectId: string; boardId: string; key: string
  send: (entry: PendingBpmnEdit, beforeRequest: () => void, current: () => boolean) => Promise<void>
  onState?: (state: BpmnRecoveryState) => void
}
const MAX_STORAGE_CHARACTERS = 2_000_000
function validEntry(value: unknown, options: BpmnRecoveryOptions): value is PendingBpmnEdit {
  const entry = value as PendingBpmnEdit
  return Boolean(entry && typeof entry.id === 'string' && entry.id.length <= 100
    && entry.projectId === options.projectId && entry.boardId === options.boardId
    && ['nodeId', 'processId', 'definitionId'].every(key => typeof entry[key as keyof PendingBpmnEdit] === 'string')
    && entry.operation?.kind === 'edit_element' && typeof entry.operation.name === 'string' && entry.operation.name.length <= 200
    && isBpmnNodeKind(entry.operation.node_type)
    && typeof entry.operation.subtype === 'string' && typeof entry.operation.semantic_node_key === 'string'
    && typeof entry.draft === 'boolean' && typeof entry.attempted === 'boolean'
    && (!entry.request || entry.request.board_id === entry.boardId && entry.request.process_id === entry.processId
      && entry.request.client_request_id === entry.id && entry.request.operations?.length === 1
      && JSON.stringify(entry.request.operations[0]) === JSON.stringify(entry.operation)))
}
export function createBpmnEditRecovery(options: BpmnRecoveryOptions) {
  const session = authSessionRevision()
  let active = true, running: Promise<void> | null = null, timer: number | null = null, delay = 1000, persisted = true
  let entries: PendingBpmnEdit[] = []
  let activeEntry: PendingBpmnEdit | null = null
  let held = 0
  let reported: BpmnRecoveryState = { state: 'saved', pending: 0, persisted: true, message: '' }
  const waiters = new Map<string, { resolve: () => void; reject: (error: unknown) => void }>()
  try {
    const raw = localStorage.getItem(options.key)
    if (raw && raw.length <= MAX_STORAGE_CHARACTERS) {
      const stored = JSON.parse(raw)
      if (stored.version === 1 && Array.isArray(stored.entries)) entries = stored.entries.filter((entry: unknown) => validEntry(entry, options))
    }
  } catch { /* Unavailable/damaged storage must not stop the live editor. */ }
  const current = () => active && authSessionRevision() === session
  const persist = () => {
    try {
      if (!entries.length) localStorage.removeItem(options.key)
      else {
        const encoded = JSON.stringify({ version: 1, entries })
        if (encoded.length > MAX_STORAGE_CHARACTERS) throw new Error('Recovery storage is full')
        localStorage.setItem(options.key, encoded)
      }
      persisted = true
    } catch { persisted = false }
    return persisted
  }
  const status = (state: BpmnRecoveryState['state'], message: string) => {
    reported = { state, pending: entries.length, persisted, message }
    if (current()) options.onState?.(reported)
  }
  const schedule = () => {
    if (!current() || timer !== null || !entries.some(entry => !entry.review)) return
    timer = window.setTimeout(() => { timer = null; void resume() }, delay)
    delay = Math.min(30_000, delay * 2)
  }
  const drain = async () => {
    while (current() && held === 0) {
      const entry = entries.find(item => !item.review)
      if (!entry) { status(entries.length ? 'attention' : 'saved', entries.length ? 'Some BPMN edits need attention. Open the highlighted element to correct them.' : 'Your BPMN edits were saved.'); return }
      activeEntry = entry
      status('saving', 'Saving your BPMN edits.')
      try {
        assertAuthSession(session)
        await options.send(entry, () => { assertAuthSession(session); entry.attempted = true; persist() }, current)
        assertAuthSession(session)
        if (!current()) return
        entries = entries.filter(item => item.id !== entry.id); persist(); delay = 1000
        acknowledgePendingBpmnEdit(options.store, entry)
        waiters.get(entry.id)?.resolve(); waiters.delete(entry.id)
      } catch (error) {
        if (!current()) return
        const retryable = retryableBpmnSave(error)
        entry.review = !retryable
        persist()
        const message = retryable
          ? `Your BPMN edits are kept ${persisted ? 'in this browser, including after a reload' : 'in this tab'}. Saving will retry when the connection returns.`
          : `Your BPMN edit is still shown. ${(error as Error).message || 'Open the element to correct it and save again.'}`
        status(retryable ? 'offline' : 'attention', message)
        waiters.get(entry.id)?.reject(new BpmnEditQueuedError(message, retryable, persisted)); waiters.delete(entry.id)
        if (retryable) {
          for (const [id, waiter] of waiters) { waiter.reject(new BpmnEditQueuedError(message, true, persisted)); waiters.delete(id) }
          schedule(); return
        }
        // A rejected edit must not prevent unrelated elements from saving.
      } finally { activeEntry = null }
    }
  }
  const resume = () => {
    if (!current() || held > 0) return Promise.resolve()
    if (timer !== null) { window.clearTimeout(timer); timer = null }
    if (running) return running
    running = drain().finally(() => {
      running = null
      if (current() && held === 0 && timer === null && entries.some(entry => !entry.review)) queueMicrotask(() => { void resume() })
    })
    return running
  }
  const enqueue = (incoming: PendingBpmnEdit) => {
    assertAuthSession(session)
    if (!active) return Promise.reject(new Error('This board was closed. Reopen it to save the edit.'))
    const entry = structuredClone(incoming)
    // Never replace a request that may already have reached the server.
    const retained = entries.filter(item => item.nodeId !== entry.nodeId || item === activeEntry || item.attempted && !item.review)
    const superseded = entries.filter(item => !retained.includes(item))
    entries = [...retained, entry]
    showPendingBpmnEdit(options.store, entry); persist()
    if (held) status('saving', 'Your BPMN edit is kept while validation finishes.')
    for (const old of superseded) { waiters.get(old.id)?.resolve(); waiters.delete(old.id) }
    const promise = new Promise<void>((resolve, reject) => waiters.set(entry.id, { resolve, reject }))
    void resume()
    return promise
  }
  const online = () => { delay = 1000; void resume() }
  const pagehide = () => { if (current()) persist() }
  const dispose = () => {
    if (!active) return
    persist(); active = false
    if (timer !== null) window.clearTimeout(timer)
    window.removeEventListener('online', online); window.removeEventListener('pagehide', pagehide)
    unsubscribe()
    for (const waiter of waiters.values()) waiter.reject(new BpmnEditQueuedError('The board was closed. Your pending BPMN edits were kept for this account.', true, persisted))
    waiters.clear()
  }
  const unsubscribe = onAuthSessionChange(dispose)
  window.addEventListener('online', online); window.addEventListener('pagehide', pagehide)
  for (const entry of entries) {
    if (!showPendingBpmnEdit(options.store, entry)) entry.review = true
  }
  if (entries.length) { persist(); status(entries.some(entry => entry.review) ? 'attention' : 'offline', 'Recovered your pending BPMN edits. They will be saved again when possible.') }
  const holdForValidation = async (processId: string) => {
    assertAuthSession(session)
    if (!active) throw new Error('Reopen this board before validating its edits.')
    await resume()
    assertAuthSession(session)
    if (entries.some(entry => entry.processId === processId)) throw new Error('Save or correct the pending BPMN edits before validating. Your local proposals are still kept.')
    held++
    let released = false
    return () => { if (!released) { released = true; held--; void resume() } }
  }
  const retry = () => { for (const entry of entries) entry.review = !showPendingBpmnEdit(options.store, entry); persist(); return resume() }
  return { store: options.store, enqueue, resume, retry, holdForValidation, dispose, state: () => ({ ...reported, pending: entries.length, persisted }), pending: () => entries.map(entry => structuredClone(entry)) }
}
export type BpmnEditRecovery = ReturnType<typeof createBpmnEditRecovery>
