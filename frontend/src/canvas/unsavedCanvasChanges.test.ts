import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import { clearUnsavedCanvasChanges, keepUnsavedCanvasChanges, restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'

const node: CanvasNode = { id: 'note', board_id: 'board', node_type: 'rect', x: 10, y: 20, width: 100, height: 60, style: {}, label: { text: 'Before' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 }
const board: BoardDocument = { id: 'board', name: 'Board', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { note: node }, edges: {}, order: ['note'] }
afterEach(() => { localStorage.clear(); vi.restoreAllMocks() })
describe('failed canvas drafts', () => {
  it('recovers local edits after reload while preserving another user’s changes', () => {
    const draft = structuredClone(board); draft.nodes.note.label.text = 'My unfinished edit'
    expect(keepUnsavedCanvasChanges('user:board', board, draft)).toBe(true)
    const remote = structuredClone(board); remote.revision = 8; remote.nodes.note.x = 300
    const recovered = restoreUnsavedCanvasChanges('user:board', remote)!
    expect(recovered.nodes.note.label.text).toBe('My unfinished edit')
    expect(recovered.nodes.note.x).toBe(300)
    expect(recovered.revision).toBe(8)
    expect(restoreUnsavedCanvasChanges('another-user:board', remote)).toBeNull()
    clearUnsavedCanvasChanges('user:board')
    expect(restoreUnsavedCanvasChanges('user:board', remote)).toBeNull()
  })
  it('does not load a draft into a different board or accept damaged storage', () => {
    keepUnsavedCanvasChanges('draft', board, board)
    expect(restoreUnsavedCanvasChanges('draft', { ...board, id: 'other' })).toBeNull()
    localStorage.setItem('draft', '{bad json')
    expect(restoreUnsavedCanvasChanges('draft', board)).toBeNull()
  })
  it('keeps a large board\u2019s draft small enough to store and restores the same edits', () => {
    const big = structuredClone(board)
    const schema = 'x'.repeat(20_000)
    for (let index = 0; index < 200; index += 1) {
      big.nodes[`table-${index}`] = { ...node, id: `table-${index}`, node_type: 'dbmlDatabase', x: index, sort_order: index + 1, payload: { dbml: schema, dbmlHeaderColor: '#111' }, style: { dbmlLayoutMode: 'balanced' } }
      big.order.push(`table-${index}`)
    }
    const draft = structuredClone(big)
    draft.nodes['table-3'].x = 999
    draft.nodes['table-4'].style = { dbmlLayoutMode: 'wide' }
    draft.nodes['table-5'].payload = { dbml: schema }
    delete draft.nodes['table-6']
    draft.order = draft.order.filter((id) => id !== 'table-6')
    draft.nodes.added = { ...node, id: 'added', sort_order: 999 }
    draft.order.push('added')
    draft.name = 'Renamed'

    expect(keepUnsavedCanvasChanges('big', big, draft)).toBe(true)
    expect(localStorage.getItem('big')!.length).toBeLessThan(5_000)

    const remote = structuredClone(big); remote.revision = 3; remote.nodes['table-3'].y = 77
    const recovered = restoreUnsavedCanvasChanges('big', remote)!
    expect(recovered.nodes['table-3']).toMatchObject({ x: 999, y: 77 })
    expect(recovered.nodes['table-4'].style).toEqual({ dbmlLayoutMode: 'wide' })
    expect(recovered.nodes['table-5'].payload).toEqual({ dbml: schema })
    expect(recovered.nodes['table-6']).toBeUndefined()
    expect(recovered.nodes.added).toEqual(draft.nodes.added)
    expect(recovered.nodes['table-7']).toEqual(big.nodes['table-7'])
    expect(recovered.name).toBe('Renamed')
    expect(recovered.revision).toBe(3)
  })
  it('reports unavailable storage without crashing or claiming persistence', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    expect(keepUnsavedCanvasChanges('draft', board, board)).toBe(false)
  })
})
