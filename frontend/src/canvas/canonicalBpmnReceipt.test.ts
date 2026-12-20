import { describe, expect, it } from 'vitest'
import type { BoardDocument, BpmnNormativeMutationResult, CanvasEdge, CanvasNode } from '../types'
import { createCanvasStore } from './engine/store'
import { applyCanonicalBpmnReceipt } from './canonicalBpmnReceipt'
const node: CanvasNode = { id: 'task', board_id: 'board', node_type: 'bpmnTask', x: 10, y: 20, width: 100, height: 80, style: {}, label: { text: 'Review' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 }
const edge: CanvasEdge = { id: 'flow', board_id: 'board', source_node_id: 'task', target_node_id: null, source: { port: 'right', offset: .5 }, target: { x: 300, y: 60 }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: '', directed: true, rewirable: true, sort_order: 0, revision: 0 }
const board: BoardDocument = { id: 'board', name: 'Board', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { task: node }, edges: { flow: edge }, order: ['task', 'flow'] }
function fixture() {
  const baseline = structuredClone(board), captured = structuredClone(board)
  captured.nodes.task.x = 120
  const store = createCanvasStore(structuredClone(captured))
  store.data.snapshot.nodes = Object.values(structuredClone(board.nodes))
  store.data.snapshot.edges = Object.values(structuredClone(board.edges))
  const result = { board_revision: 8, changed_nodes: [{ ...node, x: 125, revision: 2 }], changed_edges: [{ ...edge, waypoints: [{ x: 220, y: 60 }, { x: 220, y: 100 }], revision: 2 }] } as BpmnNormativeMutationResult
  return { store, baseline, captured, result }
}
describe('canonical geometry save receipts', () => {
  it('merges saved text with a drag and formatting changed while that save was in flight', () => {
    const { store, baseline, captured, result } = fixture()
    store.doc.board.nodes.task.x = 180
    store.doc.board.nodes.task.label = { text: 'Review', fontSize: 22 }
    result.changed_nodes[0].label = { text: 'Saved title', fontSize: 16 }
    expect(applyCanonicalBpmnReceipt(store, baseline, captured, result)).toBe(true)
    expect(store.doc.board.nodes.task.x).toBe(180)
    expect(store.doc.board.nodes.task.label).toEqual({ text: 'Saved title', fontSize: 22 })
    expect(baseline.nodes.task.label).toEqual({ text: 'Saved title', fontSize: 16 })
    expect(store.doc.board.nodes.task.revision).toBe(2)
  })
  it.each(['baseline', 'captured', 'canvas', 'snapshot'])('keeps a newer %s revision when an older response arrives', (source) => {
    const { store, baseline, captured, result } = fixture()
    if (source === 'baseline') baseline.revision = 9
    if (source === 'captured') captured.revision = 9
    if (source === 'canvas') store.doc.board.revision = 9
    if (source === 'snapshot') store.data.snapshot.board.revision = 9
    const before = JSON.stringify({ baseline, captured, board: store.doc.board, snapshot: store.data.snapshot })
    expect(applyCanonicalBpmnReceipt(store, baseline, captured, result)).toBe(false)
    expect(JSON.stringify({ baseline, captured, board: store.doc.board, snapshot: store.data.snapshot })).toBe(before)
  })
  it('uses acknowledged nodes and routes without a whole-board download', () => {
    const { store, baseline, captured, result } = fixture()
    expect(applyCanonicalBpmnReceipt(store, baseline, captured, result)).toBe(true)
    expect(store.doc.board.nodes.task.x).toBe(125)
    expect(store.doc.board.edges.flow.waypoints).toEqual(result.changed_edges![0].waypoints)
    expect(store.data.snapshot.nodes[0].revision).toBe(2)
    expect(baseline.revision).toBe(8)
    expect(captured.nodes.task.x).toBe(125)
  })
  it('keeps a newer drag and connector label while advancing the saved baseline', () => {
    const { store, baseline, captured, result } = fixture()
    store.doc.board.nodes.task.x = 180
    store.doc.board.edges.flow.label = 'My next edit'
    expect(applyCanonicalBpmnReceipt(store, baseline, captured, result)).toBe(true)
    expect(store.doc.board.nodes.task.x).toBe(180)
    expect(store.doc.board.edges.flow.label).toBe('My next edit')
    expect(baseline.nodes.task.x).toBe(125)
    expect(baseline.edges.flow.label).toBe('')
  })
  it('falls back without changing the draft when the server lacks complete receipts', () => {
    const { store, baseline, captured, result } = fixture()
    delete result.changed_edges
    expect(applyCanonicalBpmnReceipt(store, baseline, captured, result)).toBe(false)
    expect(store.doc.board.nodes.task.x).toBe(120)
    expect(baseline.revision).toBe(0)
  })
})
