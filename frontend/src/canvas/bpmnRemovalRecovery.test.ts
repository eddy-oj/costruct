import { afterEach, expect, it, vi } from 'vitest'
import type { BoardDocument, BpmnNormativeMutationResult, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas, type PendingBpmnCreation } from './bpmnCreationRecovery'
import { restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { createCanvasStore } from './engine/store'
import { createCanvasSaveSession } from './canvasSaveSession'
import { diffBoards } from './engine/diff'

const key = 'user:project:board:unsaved'
function fixture() {
  const node = makeBpmnNode({ id: 'a', boardId: 'board', kind: 'bpmnTask', label: 'Original', x: 10, y: 80, parentId: 'process', processId: 'process' })
  node.model_object_id = 'a-model'; node.payload.bpmn_semantic_key = 'Activity'
  node.label.fontSize = 16
  const other = { ...structuredClone(node), id: 'b', model_object_id: 'b-model', x: 300, payload: { ...node.payload, bpmn_semantic_key: 'Other' } }
  const flow: CanvasEdge = { id: 'flow', board_id: 'board', model_object_id: null, source_node_id: 'a', target_node_id: 'b', source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'sequence', bpmn_semantic_key: 'Flow', stroke: '#000' }, label: 'Original flow', directed: true, rewirable: true, sort_order: 3, revision: 1 }
  const original: BoardDocument = { id: 'board', name: 'Board', revision: 1, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 1, distance: 1000, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { a: node, b: other }, edges: { flow }, order: ['a', 'b', 'flow'] }
  const removed = structuredClone(original); removed.revision = 2; delete removed.nodes.a; delete removed.edges.flow
  const entry: PendingBpmnCreation = { projectId: 'project', definitionId: 'definition', mode: 'remove', nodes: [structuredClone(node)], edges: [structuredClone(flow)], request: {
    format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process', client_request_id: 'original-delete', expected_board_revision: 1, expected_definition_revision: 2, expected_graph_sha256: 'original-sha', operations: [{ kind: 'remove_bpmn_element', semantic_element_key: 'Activity' }],
  } }
  const result = { project_id: 'project', board_id: 'board', definition_id: 'definition', board_revision: 2, changed_nodes: [], changed_edges: [], deleted_node_ids: ['a'], deleted_edge_ids: ['flow'] } as unknown as BpmnNormativeMutationResult
  const recovery = createBpmnCanvasRecovery(key, 'project', 'board')
  const reopen = (server: BoardDocument) => {
    const current = restoreUnsavedCanvasChanges(key, server)!
    const controller = createBpmnCanvasRecovery(key, 'project', 'board', current)
    return { current, controller }
  }
  return { original, removed, entry, result, recovery, reopen }
}
afterEach(() => { localStorage.clear(); vi.restoreAllMocks() })

it('reopens the original deletion request and its dependency images without serializing tab view provenance', () => {
  const { original, removed, entry, recovery, reopen } = fixture()
  recovery.prepare(entry, original, removed)
  const { controller } = reopen(removed)
  expect(controller.pending()?.request).toEqual(entry.request)
  expect(controller.pending()?.nodes[0].model_object_id).toBe('a-model')
  expect(JSON.parse(localStorage.getItem(key)!).bpmnCreation.removalContext).toBeUndefined()
})

it('does not send another deletion when the original one already succeeded', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const { current, controller } = reopen(removed)
  const board = rebaseRecoveredBpmnCanvas(removed, removed, current, controller.pending()!, result)
  expect(diffBoards(removed, board)).toEqual([])
  controller.complete(removed, board)
  expect(createBpmnCanvasRecovery(key, 'project', 'board').hasPending()).toBe(false)
})

it('keeps a not-yet-sent deletion visible while reopening an unchanged server board', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const { current, controller } = reopen(original)
  expect(current.nodes.a).toBeUndefined()
  expect(current.edges.flow).toBeUndefined()
  expect(rebaseRecoveredBpmnCanvas(removed, original, current, controller.pending()!, result).nodes.a).toBeUndefined()
})

it('keeps Undo and later geometry/formatting after the deletion reply was lost', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const undo = structuredClone(original); undo.nodes.a.x = 200; undo.nodes.a.label.fontSize = 27
  recovery.observe(undo); recovery.preserve(original, undo)
  const { current, controller } = reopen(removed)
  const board = rebaseRecoveredBpmnCanvas(removed, removed, current, controller.pending()!, result)
  expect(board.nodes.a).toMatchObject({ x: 200, model_object_id: 'a-model', label: { fontSize: 27 } })
  expect(board.edges.flow.id).toBe('flow')
  expect(diffBoards(removed, board).map(op => [op.entity, op.action, op.id])).toEqual([['node', 'create', 'a'], ['edge', 'create', 'flow']])
})

it('preserves another editor’s newer restoration when the original delete is merely acknowledged', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const restored = structuredClone(original); restored.revision = 4
  restored.nodes.a.x = 500; restored.nodes.a.label.text = 'Their restored title'
  const { current, controller } = reopen(restored)
  const board = rebaseRecoveredBpmnCanvas(restored, restored, current, controller.pending()!, result)
  expect(board.nodes.a).toEqual(restored.nodes.a)
  expect(board.edges.flow).toEqual(restored.edges.flow)
  expect(diffBoards(restored, board)).toEqual([])
})

it('does not mistake restored remote fields for new local edits when Undo is reopened', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const undo = structuredClone(original); undo.nodes.a.label.fontSize = 27
  recovery.preserve(original, undo)
  const reopening = structuredClone(original); reopening.revision = 4
  reopening.nodes.a.x = 500; reopening.nodes.a.label.text = 'First remote title'
  reopening.nodes.a.label.fontSize = 30; reopening.nodes.a.payload.bpmn_draft_restored_from = 'first-restoration'
  const { current, controller } = reopen(reopening)
  expect(current.nodes.a).toMatchObject({ x: 500, label: { text: 'First remote title', fontSize: 27 } })
  const latest = structuredClone(reopening); latest.revision = 5
  latest.nodes.a.x = 600; latest.nodes.a.label.text = 'Latest remote title'
  latest.nodes.a.payload.bpmn_draft_restored_from = 'newest-restoration'
  const board = rebaseRecoveredBpmnCanvas(latest, reopening, current, controller.pending()!, result)
  expect(board.nodes.a).toMatchObject({ x: 600, label: { text: 'Latest remote title', fontSize: 27 }, payload: { bpmn_draft_restored_from: 'newest-restoration' } })
})

it('keeps newer local edits through another save/reopen without copying remote fields into the proposal', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed); recovery.preserve(original, original)
  const remote = structuredClone(original); remote.revision = 4; remote.nodes.a.x = 500; remote.nodes.a.label.text = 'Their title'
  const { current, controller } = reopen(remote)
  controller.preserve(remote, current)
  current.nodes.a.label.fontSize = 28
  controller.preserve(remote, current)
  const newer = structuredClone(remote); newer.revision = 5; newer.nodes.a.x = 700; newer.nodes.a.label.text = 'Newer remote title'
  const next = reopen(newer)
  const latest = structuredClone(newer); latest.revision = 6; latest.nodes.a.x = 800
  const board = rebaseRecoveredBpmnCanvas(latest, newer, next.current, next.controller.pending()!, result)
  expect(board.nodes.a).toMatchObject({ x: 800, label: { text: 'Newer remote title', fontSize: 28 } })
})

it('retains an explicit Redo after Undo even if it ends with no visible local difference', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  recovery.observe(original); recovery.observe(removed)
  recovery.preserve(original, removed)
  const restored = structuredClone(original); restored.revision = 4; restored.nodes.a.x = 500
  const { current, controller } = reopen(restored)
  expect(controller.pending()?.removalIntents?.nodes.a).toBe('redo')
  const board = rebaseRecoveredBpmnCanvas(restored, restored, current, controller.pending()!, result)
  expect(board.nodes.a).toBeUndefined()
  expect(board.edges.flow).toBeUndefined()
})

it.each(['model', 'semantic-key'])('holds a deletion for review if its original %s was replaced', kind => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const changed = structuredClone(original); changed.revision = 4
  if (kind === 'model') changed.nodes.a.model_object_id = 'other-model'
  else changed.nodes.a.payload.bpmn_semantic_key = 'Other-key'
  const { current, controller } = reopen(changed)
  expect(() => rebaseRecoveredBpmnCanvas(changed, changed, current, controller.pending()!, result)).toThrow('kept for review')
})

it('retains malformed presence intents for review instead of replaying foreign targets', () => {
  const { original, removed, entry, recovery } = fixture()
  recovery.prepare(entry, original, removed)
  const saved = JSON.parse(localStorage.getItem(key)!)
  saved.bpmnCreation.removalIntents = { nodes: { foreign: 'redo' }, edges: {} }
  localStorage.setItem(key, JSON.stringify(saved))
  expect(() => createBpmnCanvasRecovery(key, 'project', 'board').pending()).toThrow('needs attention')
})

it('reports tab-only new edits if storage stops working after the deletion request was retained', () => {
  const { original, removed, entry, recovery } = fixture()
  recovery.prepare(entry, original, removed)
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  expect(recovery.preserve(original, original)).toBe(false)
  expect(recovery.persisted()).toBe(false)
  expect(() => recovery.complete(removed, original)).toThrow('recovery copy')
  expect(recovery.hasPending()).toBe(true)
  write.mockRestore()
  expect(recovery.preserve(original, original)).toBe(true)
  expect(recovery.persisted()).toBe(true)
})

it('keeps Undo on pagehide when it exactly matches the pre-delete baseline', () => {
  const { original, removed, entry, recovery, reopen, result } = fixture()
  recovery.prepare(entry, original, removed)
  const store = createCanvasStore(structuredClone(original))
  const session = createCanvasSaveSession({}, store, key, () => original, () => {}, (before, live) => recovery.preserve(before, live))
  try { window.dispatchEvent(new Event('pagehide')) } finally { session.dispose() }
  const next = reopen(removed)
  expect(rebaseRecoveredBpmnCanvas(removed, removed, next.current, next.controller.pending()!, result).nodes.a).toBeDefined()
})
