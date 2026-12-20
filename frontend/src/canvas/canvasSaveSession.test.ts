import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setAccessToken } from '../api'
import type { BoardDocument } from '../types'
import { makeBpmnNode } from './bpmn'
import { createCanvasStore } from './engine/store'
import { createCanvasSaveSession } from './canvasSaveSession'
import { restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'

const token = (user: string, nonce = 'initial') => `header.${btoa(JSON.stringify({ sub: user, nonce })).replace(/=+$/, '')}.signature`
const cleanupSessions: Array<{ dispose: () => void }> = []
function setup(label = 'Saved title', key = 'A:board:unsaved', onEnd = vi.fn(), baselineId = 'board') {
  const node = makeBpmnNode({ id: 'task', boardId: 'board', kind: 'bpmnTask', label, x: 100, y: 100 })
  const board: BoardDocument = { id: 'board', name: 'Board', revision: 1,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [], nodes: { task: node }, edges: {}, order: ['task'] }
  const store = createCanvasStore(board)
  const baseline = structuredClone(store.doc.board)
  baseline.id = baselineId
  const api = { save: vi.fn(async () => ({ revision: 2 })) }
  const session = createCanvasSaveSession(api, store, key, () => baseline, onEnd)
  cleanupSessions.push(session)
  const edit = (text: string) => store.actions.updateNode('task', { label: { ...store.doc.board.nodes.task.label, text } })
  return { store, baseline, api, session, edit, onEnd }
}
beforeEach(() => { setAccessToken(token('A')); localStorage.clear() })
afterEach(() => {
  for (const session of cleanupSessions.splice(0)) session.dispose()
  localStorage.clear(); setAccessToken(''); vi.useRealTimers(); vi.restoreAllMocks()
})

describe('user-owned canvas save lifetime', () => {
  it('keeps the original user’s dirty board and stops saving when the account changes', async () => {
    const { session, baseline, api, edit, onEnd } = setup()
    edit('A unfinished title')
    setAccessToken(token('B'))
    expect(session.current()).toBe(false)
    expect(onEnd).toHaveBeenCalledOnce()
    await expect(session.api.save()).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(api.save).not.toHaveBeenCalled()
    expect(restoreUnsavedCanvasChanges('A:board:unsaved', baseline)?.nodes.task.label.text).toBe('A unfinished title')
    expect(restoreUnsavedCanvasChanges('B:board:unsaved', baseline)).toBeNull()
  })
  it('lets a new user save without replaying the old user’s board', async () => {
    const first = setup()
    first.edit('A unfinished title')
    setAccessToken(token('B'))
    const second = setup('B authoritative title', 'B:board:unsaved')
    await expect(second.session.api.save()).resolves.toEqual({ revision: 2 })
    expect(second.api.save).toHaveBeenCalledOnce()
    expect(first.api.save).not.toHaveBeenCalled()
    expect(second.store.doc.board.nodes.task.label.text).toBe('B authoritative title')
    expect(restoreUnsavedCanvasChanges('A:board:unsaved', first.baseline)?.nodes.task.label.text).toBe('A unfinished title')
  })
  it('cancels a queued save timer before it can run for the next account', () => {
    vi.useFakeTimers()
    let timer: number | undefined
    const state = setup('Saved title', 'A:board:unsaved', vi.fn(() => window.clearTimeout(timer)))
    state.edit('Queued A edit')
    timer = window.setTimeout(() => { void state.session.api.save() }, 60)
    setAccessToken(token('B'))
    vi.advanceTimersByTime(1000)
    expect(state.api.save).not.toHaveBeenCalled()
    expect(restoreUnsavedCanvasChanges('A:board:unsaved', state.baseline)?.nodes.task.label.text).toBe('Queued A edit')
  })
  it('does not close a live board when the same user’s token renews', async () => {
    const state = setup()
    state.edit('Still editing')
    setAccessToken(token('A', 'renewed'))
    expect(state.session.current()).toBe(true)
    expect(state.onEnd).not.toHaveBeenCalled()
    await expect(state.session.api.save()).resolves.toEqual({ revision: 2 })
    expect(localStorage.getItem('A:board:unsaved')).toBeNull()
  })
  it('keeps edits when leaving the board and prevents callbacks from starting another save', async () => {
    const state = setup()
    state.edit('Title before leaving')
    state.session.dispose()
    expect(state.session.current()).toBe(false)
    await expect(state.session.api.save()).rejects.toThrow('This board was closed')
    expect(state.api.save).not.toHaveBeenCalled()
    expect(restoreUnsavedCanvasChanges('A:board:unsaved', state.baseline)?.nodes.task.label.text).toBe('Title before leaving')
  })
  it('does not acknowledge an old response after its board has closed', async () => {
    let finish!: (value: { revision: number }) => void
    const state = setup()
    state.api.save.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    state.edit('A pending write')
    const pending = state.session.api.save()
    state.session.dispose()
    finish({ revision: 2 })
    const response = await pending
    expect(() => state.session.own(response)).toThrow('This board was closed')
    expect(restoreUnsavedCanvasChanges('A:board:unsaved', state.baseline)?.nodes.task.label.text).toBe('A pending write')
  })
  it('does not overwrite recovery data using another board’s baseline', () => {
    localStorage.setItem('A:board:unsaved', 'existing recovery')
    const state = setup('Saved title', 'A:board:unsaved', vi.fn(), 'different-board')
    state.edit('Unmatched state')
    state.session.dispose()
    expect(localStorage.getItem('A:board:unsaved')).toBe('existing recovery')
  })
  it('does not create recovery storage for an unchanged successful board', () => {
    const state = setup()
    state.session.dispose()
    expect(localStorage.getItem('A:board:unsaved')).toBeNull()
  })
})


it('keeps pending board edits on pagehide before a request has failed',async()=>{
  const state=setup();state.edit('Before an abrupt reload')
  window.dispatchEvent(new Event('pagehide'))
  expect(restoreUnsavedCanvasChanges('A:board:unsaved',state.baseline)?.nodes.task.label.text).toBe('Before an abrupt reload')
  expect(state.session.current()).toBe(true)
  await expect(state.session.api.save()).resolves.toEqual({revision:2})
})
