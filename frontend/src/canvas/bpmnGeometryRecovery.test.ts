import { afterEach, expect, it } from 'vitest'
import type { BoardDocument, BpmnNormativeMutationRequest, BpmnNormativeMutationResult, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas, type PendingBpmnCreation } from './bpmnCreationRecovery'
import { captureBpmnRecoveryChanges } from './bpmnRecoveryPatches'
import { restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { applyBpmnCanvasReceipt } from './bpmnCanvasReceipt'
import { createCanvasStore } from './engine/store'

const key = 'user:project:board:unsaved'
function fixture(kind: 'move' | 'route' | 'label' | 'rewire' | 'aggregate' = 'move') {
  const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0 })
  process.payload.bpmn_semantic_key = 'Process'
  const task = (id: string, x: number) => {
    const value = makeBpmnNode({ id, boardId: 'board', kind: 'bpmnTask', label: id, x, y: 80, parentId: 'process', processId: 'process' })
    value.model_object_id = `${id}-model`; value.payload.bpmn_semantic_key = id
    return value
  }
  const a = task('a', 10), b = task('b', 300), c = task('c', 600)
  const flow: CanvasEdge = { id: 'flow', board_id: 'board', model_object_id: 'flow-model', source_node_id: 'a', target_node_id: 'b',
    source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'smoothstep',
    style: { bpmnFlow: true, bpmn_semantic_key: 'Flow', stroke: '#000' }, label: 'Original', directed: true, rewirable: true, sort_order: 3, revision: 1 }
  const baseline: BoardDocument = { id: 'board', name: 'Board', revision: 1, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 1, distance: 1000, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { process, a, b, c }, edges: { flow }, order: ['process', 'a', 'b', 'c', 'flow'] }
  const sent = structuredClone(baseline)
  const operations: BpmnNormativeMutationRequest['operations'] = []
  if (kind === 'move') {
    sent.nodes.a.x = 50
    operations.push({ kind: 'move_di_shape', semantic_node_key: 'a', x: 50, y: a.y, width: a.width, height: a.height, target_lane_key: null })
  } else if (kind === 'aggregate') {
    Object.values(sent.nodes).forEach(node => { node.x += 50; node.y += 20 })
    operations.push({ kind: 'translate_di_aggregate', semantic_root_key: 'Process', dx: 50, dy: 20 })
  } else if (kind === 'label') {
    sent.edges.flow.label = 'My first label'
    operations.push({ kind: 'edit_flow_label', semantic_edge_key: 'Flow', name: sent.edges.flow.label })
  } else {
    sent.edges.flow.waypoints = [{ x: 200, y: 200 }]; sent.edges.flow.style.manualRoute = true
    if (kind === 'rewire') sent.edges.flow.target_node_id = 'c'
    operations.push({ kind: kind === 'rewire' ? 'rewire_flow' : 'set_di_edge_route', semantic_edge_key: 'Flow',
      ...(kind === 'rewire' ? { source_node_key: 'a', target_node_key: 'c' } : {}),
      source_side: 'right', source_offset: .5, target_side: 'left', target_offset: .5, waypoints: sent.edges.flow.waypoints } as BpmnNormativeMutationRequest['operations'][number])
  }
  const request: BpmnNormativeMutationRequest = { format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process', client_request_id: 'original-request', expected_board_revision: 1, expected_definition_revision: 2, expected_graph_sha256: 'original-sha', operations }
  const entry: PendingBpmnCreation = { projectId: 'project', definitionId: 'definition', request, mode: 'change', nodes: [], edges: [], changes: captureBpmnRecoveryChanges(baseline, sent, request) }
  const accepted = structuredClone(sent)
  accepted.revision = 2
  const result = { project_id: 'project', board_id: 'board', definition_id: 'definition', process_id:'process', board_revision: 2, changed_nodes: Object.values(accepted.nodes), changed_edges: Object.values(accepted.edges) } as BpmnNormativeMutationResult
  const recovery = createBpmnCanvasRecovery(key, 'project', 'board')
  return { baseline, sent, entry, result, accepted, recovery }
}
afterEach(() => localStorage.clear())

it('retains the same move request and does not capture unsaved formatting as already committed', () => {
  const { baseline, sent, entry, recovery } = fixture()
  sent.nodes.a.label.fontSize = 24; sent.nodes.a.style.fill = '#aabbcc'
  recovery.prepare(entry, baseline, sent)
  const reopened = createBpmnCanvasRecovery(key, 'project', 'board')
  expect(reopened.pending()?.request.client_request_id).toBe('original-request')
  expect(reopened.pending()?.changes).toEqual([{ entity: 'node', id: 'a', modelObjectId: 'a-model', paths: [{ path: ['x'], present: true, value: 50 }] }])
})

it('preserves successive collaborator updates while retaining newer unsaved local formatting', () => {
  const { baseline, sent, entry, result, accepted, recovery } = fixture()
  sent.nodes.a.label.fontSize = 24
  recovery.prepare(entry, baseline, sent)
  const reopening = structuredClone(accepted); reopening.nodes.a.x = 300; reopening.nodes.a.label.text = 'Collaborator first title'
  const current = restoreUnsavedCanvasChanges(key, reopening)!
  expect(current.nodes.a.x).toBe(50)
  const fresh = structuredClone(reopening); fresh.revision = 5; fresh.nodes.a.x = 400; fresh.nodes.a.label.text = 'Collaborator latest title'
  const recovered = rebaseRecoveredBpmnCanvas(fresh, reopening, current, entry, result)
  expect(recovered.nodes.a.x).toBe(400)
  expect(recovered.nodes.a.label).toMatchObject({ text: 'Collaborator latest title', fontSize: 24 })
})

it.each(['move', 'route', 'label', 'rewire'] as const)('retains a local Undo of a %s across reopen after the server accepted it', kind => {
  const { baseline, sent, entry, result, accepted, recovery } = fixture(kind)
  recovery.prepare(entry, baseline, sent)
  recovery.preserve(baseline, baseline) // Undo all the way to the pre-save state.
  const current = restoreUnsavedCanvasChanges(key, accepted)!
  const recovered = rebaseRecoveredBpmnCanvas(accepted, accepted, current, entry, result)
  if (kind === 'move') expect(recovered.nodes.a.x).toBe(baseline.nodes.a.x)
  else {
    expect(recovered.edges.flow.label).toBe(baseline.edges.flow.label)
    expect(recovered.edges.flow.target_node_id).toBe(baseline.edges.flow.target_node_id)
    expect(recovered.edges.flow.waypoints).toEqual(baseline.edges.flow.waypoints)
    expect(recovered.edges.flow.style.manualRoute).toBeUndefined()
  }
})

it.each(['route', 'label', 'rewire'] as const)('preserves another editor’s newer %s after the original reply was lost', kind => {
  const { baseline, sent, entry, result, accepted, recovery } = fixture(kind)
  sent.edges.flow.style.stroke = '#aabbcc'
  recovery.prepare(entry, baseline, sent)
  const fresh = structuredClone(accepted); fresh.revision = 4
  fresh.edges.flow.label = 'Their newer label'
  fresh.edges.flow.waypoints = [{ x: 280, y: 300 }]
  fresh.edges.flow.target_node_id = 'b'
  const current = restoreUnsavedCanvasChanges(key, fresh)!
  const recovered = rebaseRecoveredBpmnCanvas(fresh, fresh, current, entry, result)
  expect(recovered.edges.flow.label).toBe('Their newer label')
  expect(recovered.edges.flow.waypoints).toEqual([{ x: 280, y: 300 }])
  expect(recovered.edges.flow.target_node_id).toBe('b')
  expect(recovered.edges.flow.style.stroke).toBe('#aabbcc')
})

it('keeps a second local drag while dropping only the acknowledged first drag', () => {
  const { baseline, sent, entry, result, accepted, recovery } = fixture()
  recovery.prepare(entry, baseline, sent)
  sent.nodes.a.x = 70
  recovery.preserve(baseline, sent)
  const fresh = structuredClone(accepted); fresh.nodes.a.x = 400; fresh.revision = 5
  const recovered = rebaseRecoveredBpmnCanvas(fresh, fresh, restoreUnsavedCanvasChanges(key, fresh)!, entry, result)
  expect(recovered.nodes.a.x).toBe(70)
})

it('does not manufacture a route edit when the saved reconnection added endpoint coordinates', () => {
  const { baseline, sent, entry, result, accepted, recovery } = fixture('rewire')
  sent.edges.flow.target = { port: 'top', offset: .25 }
  entry.changes = captureBpmnRecoveryChanges(baseline, sent, entry.request)
  recovery.prepare(entry, baseline, sent)
  const fresh = structuredClone(accepted)
  fresh.revision = 5
  fresh.edges.flow.target = { port: 'left', offset: .5, x: 300, y: 120 }
  const recovered = rebaseRecoveredBpmnCanvas(fresh, fresh, restoreUnsavedCanvasChanges(key, fresh)!, entry, result)
  expect(recovered.edges.flow.target).toEqual(fresh.edges.flow.target)
})

it.each(['removed', 'replaced'])('does not overwrite or resurrect a %s moved object', scenario => {
  const { baseline, sent, entry, result, accepted } = fixture()
  if (scenario === 'removed') delete accepted.nodes.a
  else accepted.nodes.a.model_object_id = 'replacement-model'
  expect(() => rebaseRecoveredBpmnCanvas(accepted, baseline, sent, entry, result)).toThrow('will not be created again')
})

it('finishes an acknowledged move without resurrection if both editors have since removed its node', () => {
  const { baseline, sent, entry, result, accepted } = fixture()
  delete sent.nodes.a; delete accepted.nodes.a
  expect(rebaseRecoveredBpmnCanvas(accepted, baseline, sent, entry, result).nodes.a).toBeUndefined()
})

it('captures a process translation only within its own process, even when XML keys are reused', () => {
  const { baseline, sent, entry } = fixture('aggregate')
  const other = structuredClone(sent.nodes.a); other.id = 'other'; other.parent_node_id = null
  other.payload.bpmn_process_container_id = 'other-process'
  sent.nodes.other = other; baseline.nodes.other = { ...structuredClone(other), x: other.x - 90 }
  const changes = captureBpmnRecoveryChanges(baseline, sent, entry.request)
  expect(changes.map(change => change.id).sort()).toEqual(['a', 'b', 'c', 'process'])
  expect(changes.flatMap(change => change.paths.map(item => item.path.join('.'))).every(path => ['x', 'y'].includes(path))).toBe(true)
})

it('captures attachment and routing values moved with a host without consuming unrelated presentation edits', () => {
  const { baseline, sent, entry } = fixture()
  baseline.nodes.b.payload.bpmn_attached_to_key = 'a'; sent.nodes.b.payload.bpmn_attached_to_key = 'a'
  sent.nodes.b.x += 40
  sent.edges.flow.waypoints = [{ x: 170, y: 90 }]
  sent.edges.flow.style.stroke = '#aabbcc'
  const changes = captureBpmnRecoveryChanges(baseline, sent, entry.request)
  expect(changes.map(change => change.id).sort()).toEqual(['a', 'b', 'flow'])
  expect(changes.find(change => change.id === 'flow')!.paths).toEqual([{ path: ['waypoints'], present: true, value: [{ x: 170, y: 90 }] }])
})

it('keeps invalid captured paths for review instead of replaying damaged metadata', () => {
  const { baseline, sent, entry, recovery } = fixture()
  entry.changes![0].paths[0].path = ['style', '__proto__']
  recovery.prepare(entry, baseline, sent)
  const reopened = createBpmnCanvasRecovery(key, 'project', 'board')
  expect(reopened.hasPending()).toBe(true)
  expect(() => reopened.pending()).toThrow('needs attention')
})

it.each(['move', 'route', 'aggregate'] as const)('applies a normal %s receipt without dropping simultaneous unsaved presentation or downloading another board', kind => {
  const { baseline, sent, entry, result } = fixture(kind)
  sent.nodes.a.label.fontSize = 24
  sent.edges.flow.style.stroke = '#aabbcc'
  const store = createCanvasStore(structuredClone(sent))
  store.doc.board.nodes.a.label.fontSize = 28 // A further edit after the captured save.
  expect(applyBpmnCanvasReceipt(store, baseline, sent, entry, result)).toBe(true)
  expect(store.doc.board.nodes.a.label.fontSize).toBe(28)
  expect(store.doc.board.edges.flow.style.stroke).toBe('#aabbcc')
  expect(sent.nodes.a.label.fontSize).toBe(24)
  expect(sent.edges.flow.style.stroke).toBe('#aabbcc')
  expect(baseline.nodes.a.label.fontSize).not.toBe(24)
  expect(baseline.edges.flow.style.stroke).toBe('#000')
  expect(baseline.nodes.a.x).toBe(result.changed_nodes.find(node => node.id === 'a')!.x)
})
