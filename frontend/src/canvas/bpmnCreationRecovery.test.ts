import { afterEach, expect, it, vi } from 'vitest'
import type { BoardDocument, BpmnNormativeMutationResult, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { createBpmnCreationRecovery, rebaseRecoveredBpmnCreation, type PendingBpmnCreation } from './bpmnCreationRecovery'
import { keepUnsavedCanvasChanges, restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { createCanvasSaveSession } from './canvasSaveSession'
import { createCanvasStore } from './engine/store'

const key = 'user:project:board:unsaved'
function setup() {
  const existing = makeBpmnNode({ id: 'existing', boardId: 'board', kind: 'bpmnTask', label: 'Existing', x: 10, y: 10 })
  const created = makeBpmnNode({ id: 'created', boardId: 'board', kind: 'bpmnTask', label: 'Created', x: 200, y: 10 })
  const baseline: BoardDocument = { id: 'board', name: 'Board', revision: 1, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 1, distance: 1000, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { existing }, edges: {}, order: ['existing'] }
  const current = structuredClone(baseline)
  current.nodes.created = created; current.order.push('created')
  const entry: PendingBpmnCreation = { projectId: 'project', definitionId: 'definition',
    request: { format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process', client_request_id: 'original-id', expected_board_revision: 1, expected_definition_revision: 3, expected_graph_sha256: 'original-graph', operations: [{ kind: 'create_node', client_node_id: created.id, node_type: 'bpmnTask', name: 'Created', subtype: 'task', x: 200, y: 10, width: 100, height: 80, parent_node_key: null, style: {}, label_style: {}, payload: {} }] }, nodes: [structuredClone(created)], edges: [] }
  const authoritative = structuredClone(current)
  authoritative.revision = 4
  authoritative.nodes.created.model_object_id = 'saved-model'
  authoritative.nodes.created.payload.bpmn_semantic_key = 'saved-key'
  authoritative.nodes.created.revision = 2
  const result = { project_id: 'project', board_id: 'board', definition_id: 'definition', board_revision: 2, changed_nodes: [structuredClone(authoritative.nodes.created)], changed_edges: [] } as unknown as BpmnNormativeMutationResult
  const recovery = createBpmnCreationRecovery(key, 'project', 'board')
  return { baseline, current, entry, authoritative, result, recovery }
}
afterEach(() => { localStorage.clear(); vi.restoreAllMocks() })

it('reopens the exact request after a lost reply, including unchanged original authority', () => {
  const { recovery, entry, baseline, current } = setup()
  recovery.prepare(entry, baseline, current)
  entry.request.client_request_id = 'mutated-by-caller'
  current.nodes.created.x = 280
  keepUnsavedCanvasChanges(key, baseline, current) // pagehide / later failed save
  const reopened = createBpmnCreationRecovery(key, 'project', 'board')
  expect(reopened.persisted()).toBe(true)
  expect(reopened.pending()?.request).toMatchObject({ client_request_id: 'original-id', expected_board_revision: 1, expected_definition_revision: 3, expected_graph_sha256: 'original-graph' })
  expect(restoreUnsavedCanvasChanges(key, baseline)?.nodes.created.x).toBe(280)
  expect(() => reopened.prepare(entry, baseline, current)).toThrow('previous BPMN creation')
})

it('atomically retires a reconciled request while keeping later local changes', () => {
  const { recovery, entry, baseline, current, authoritative } = setup()
  recovery.prepare(entry, baseline, current)
  current.nodes.existing.label.text = 'Later edit'
  recovery.complete(authoritative, current)
  expect(createBpmnCreationRecovery(key, 'project', 'board').hasPending()).toBe(false)
  const saved = JSON.parse(localStorage.getItem(key)!)
  expect(saved.bpmnCreation).toBeUndefined()
  expect(saved.baseline.revision).toBe(4)
  expect(saved.current.nodes.existing.label.text).toBe('Later edit')
})

it('keeps tab-only recovery when browser storage is unavailable', () => {
  const { recovery, entry, baseline, current } = setup()
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  recovery.prepare(entry, baseline, current)
  expect(recovery.persisted()).toBe(false)
  expect(recovery.pending()?.request.client_request_id).toBe('original-id')
  recovery.complete(baseline, current)
  expect(recovery.hasPending()).toBe(false)
})

it('persists the original request if storage becomes available before the tab closes', () => {
  const { recovery, entry, baseline, current } = setup()
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  recovery.prepare(entry, baseline, current)
  write.mockRestore()
  current.nodes.created.label.fontSize = 24
  expect(recovery.preserve(baseline, current)).toBe(true)
  expect(recovery.persisted()).toBe(true)
  expect(createBpmnCreationRecovery(key, 'project', 'board').pending()?.request.client_request_id).toBe('original-id')
})

it('keeps an ambiguous request on pagehide even after Undo removes every visible difference', () => {
  const { recovery, entry, baseline, current } = setup()
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  recovery.prepare(entry, baseline, current)
  write.mockRestore()
  const store = createCanvasStore(structuredClone(baseline)) // Undo while reply is missing.
  const session = createCanvasSaveSession({}, store, key, () => baseline, () => {}, (before, live) => recovery.preserve(before, live))
  try {
    window.dispatchEvent(new Event('pagehide'))
    expect(createBpmnCreationRecovery(key, 'project', 'board').pending()?.request.client_request_id).toBe('original-id')
  } finally { session.dispose() }
})

it('retains a durable request if updating its recovery copy fails', () => {
  const { recovery, entry, baseline, current } = setup()
  recovery.prepare(entry, baseline, current)
  const before = localStorage.getItem(key)
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  expect(() => recovery.complete(baseline, current)).toThrow('recovery copy')
  expect(localStorage.getItem(key)).toBe(before)
  expect(recovery.hasPending()).toBe(true)
})

it.each(['board', 'project'])('does not replay a saved request into a different %s', scope => {
  const { recovery, entry, baseline, current } = setup()
  recovery.prepare(entry, baseline, current)
  const other = createBpmnCreationRecovery(key, scope === 'project' ? 'other' : 'project', scope === 'board' ? 'other' : 'board')
  expect(() => other.pending()).toThrow('needs attention')
  expect(createBpmnCreationRecovery('other-user:board', 'project', 'board').hasPending()).toBe(false)
})

it('keeps malformed creation metadata for review rather than silently generating a second request', () => {
  const { recovery, entry, baseline, current } = setup()
  recovery.prepare(entry, baseline, current)
  const saved = JSON.parse(localStorage.getItem(key)!)
  saved.bpmnCreation.request.operations = [{ kind: 'unexpected' }]
  localStorage.setItem(key, JSON.stringify(saved))
  const reopened = createBpmnCreationRecovery(key, 'project', 'board')
  expect(reopened.hasPending()).toBe(true)
  expect(() => reopened.pending()).toThrow('needs attention')
})

it('preserves later collaborator changes to created rows and applies only later local edits', () => {
  const { baseline, current, authoritative, entry, result } = setup()
  authoritative.nodes.created.x = 500
  authoritative.nodes.created.label = { text: 'Collaborator title', fontSize: 30 }
  authoritative.nodes.created.style = { fill: '#aabbcc' }
  current.nodes.created.label.fontSize = 22
  current.nodes.existing.label.text = 'Unrelated unsaved edit'
  const rebased = rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result)
  expect(rebased.nodes.created.x).toBe(500)
  expect(rebased.nodes.created.label).toEqual({ text: 'Collaborator title', fontSize: 22 })
  expect(rebased.nodes.created.model_object_id).toBe('saved-model')
  expect(rebased.nodes.created.payload.bpmn_semantic_key).toBe('saved-key')
  expect(rebased.nodes.created.style.fill).toBe('#aabbcc')
  expect(rebased.nodes.existing.label.text).toBe('Unrelated unsaved edit')
})

it('recovers a new node and connector together while preserving a later local bend', () => {
  const { baseline, current, authoritative, entry, result } = setup()
  const flow = { id: 'flow', board_id: 'board', source_node_id: 'existing', target_node_id: 'created', source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true }, label: 'Original', revision: 0, sort_order: 2, directed: true, rewirable: true } as CanvasEdge
  entry.edges = [structuredClone(flow)]
  current.edges.flow = structuredClone(flow)
  current.edges.flow.waypoints = [{ x: 150, y: 100 }]
  authoritative.edges.flow = { ...flow, label: 'Collaborator label', model_object_id: 'flow-model', revision: 2, style: { ...flow.style, bpmn_semantic_key: 'Flow_saved' } }
  result.changed_edges = [structuredClone(authoritative.edges.flow)]
  const rebased = rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result)
  expect(rebased.edges.flow.waypoints).toEqual([{ x: 150, y: 100 }])
  expect(rebased.edges.flow.label).toBe('Collaborator label')
  expect(rebased.edges.flow.model_object_id).toBe('flow-model')
})

it.each(['removed', 'replaced', 'missing-receipt'])('does not resurrect a %s recovered node', scenario => {
  const { baseline, current, authoritative, entry, result } = setup()
  current.nodes.created.x = 250
  if (scenario === 'removed') delete authoritative.nodes.created
  if (scenario === 'replaced') authoritative.nodes.created.model_object_id = 'other-model'
  if (scenario === 'missing-receipt') result.changed_nodes = []
  const before = JSON.stringify({ baseline, current, authoritative })
  expect(() => rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result)).toThrow('will not be created again')
  expect(JSON.stringify({ baseline, current, authoritative })).toBe(before)
})

it('keeps a local Undo made before the lost creation reply', () => {
  const { baseline, current, authoritative, entry, result } = setup()
  delete current.nodes.created
  const rebased = rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result)
  expect(rebased.nodes.created).toBeUndefined()
  expect(authoritative.nodes.created.model_object_id).toBe('saved-model')
})

it('restores that Undo after reopening even when the server already accepted the creation', () => {
  const { baseline, current, authoritative, entry, result, recovery } = setup()
  recovery.prepare(entry, baseline, current)
  delete current.nodes.created
  recovery.preserve(baseline, current)
  const restored = restoreUnsavedCanvasChanges(key, authoritative)!
  expect(restored.nodes.created).toBeUndefined()
  expect(rebaseRecoveredBpmnCreation(authoritative, authoritative, restored, entry, result).nodes.created).toBeUndefined()
})

it('finishes recovery when both the local Undo and another editor have already removed the created node', () => {
  const { baseline, current, authoritative, entry, result } = setup()
  delete current.nodes.created
  delete authoritative.nodes.created
  expect(rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result).nodes.created).toBeUndefined()
})

it('rejects a snapshot older than the accepted save', () => {
  const { baseline, current, authoritative, entry, result } = setup()
  authoritative.revision = 1
  expect(() => rebaseRecoveredBpmnCreation(authoritative, baseline, current, entry, result)).toThrow('could not be matched')
})
