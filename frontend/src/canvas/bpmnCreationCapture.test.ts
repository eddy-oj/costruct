import { afterEach, expect, it } from 'vitest'
import type { BoardDocument, BpmnNormativeMutationResult, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { createCanvasStore } from './engine/store'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas, type PendingBpmnCreation } from './bpmnCreationRecovery'
import { applyBpmnCanvasReceipt } from './bpmnCanvasReceipt'
import { restoreUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { diffBoards } from './engine/diff'

function setup(flow = false) {
  const a = makeBpmnNode({ id: 'a', boardId: 'board', kind: 'bpmnTask', label: 'Original', x: 10, y: 80, parentId: 'process', processId: 'process' })
  a.model_object_id = 'a-model'; a.payload.bpmn_semantic_key = 'Activity'; a.label.fontSize = 16; a.style.fill = '#ffffff'
  const b = { ...structuredClone(a), id: 'b', model_object_id: 'b-model', x: 300, payload: { ...a.payload, bpmn_semantic_key: 'Other' } }
  const base: BoardDocument = { id: 'board', name: 'Board', revision: 1, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 1, distance: 1000, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { a, b }, edges: {}, order: ['a', 'b'] }
  const savedFlow: CanvasEdge = { id: 'flow', board_id: 'board', model_object_id: null, source_node_id: 'a', target_node_id: 'b', source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'smoothstep', style: { bpmnFlow: true, bpmnFlowKind: 'sequence', bpmn_semantic_key: 'Flow', stroke: '#000000', strokeWidth: 2 }, label: 'Saved flow', directed: true, rewirable: true, sort_order: 3, revision: 2 }
  const current = structuredClone(base)
  if (flow) current.edges.flow = structuredClone(savedFlow)
  else delete base.nodes.a
  const entry: PendingBpmnCreation = { projectId: 'project', definitionId: 'definition', nodes: flow ? [] : [structuredClone(a)], edges: flow ? [structuredClone(savedFlow)] : [], request: {
    format: 'costruct.bpmn.normative-mutation-request.v1', board_id: 'board', process_id: 'process', client_request_id: 'restore-original', expected_board_revision: 1, expected_definition_revision: 2, expected_graph_sha256: 'sha', operations: flow ? [{ kind: 'create_flow', client_edge_id: 'flow', flow_kind: 'sequence', source_node_key: 'Activity', target_node_key: 'Other', source_side: 'right', source_offset: .5, target_side: 'left', target_offset: .5, waypoints: [], label: 'Saved flow' }] : [{ kind: 'restore_node', client_node_id: 'a' }],
  } }
  const savedNode = structuredClone(a); savedNode.payload.bpmn_draft_restored_from = 'first-restoration'
  const result = { project_id: 'project', board_id: 'board', definition_id: 'definition', process_id:'process', board_revision: 2, operation: 'draft_canvas_patch', requires_validation: true, changed_nodes: flow ? [] : [savedNode], changed_edges: flow ? [structuredClone(savedFlow)] : [], deleted_node_ids: [], deleted_edge_ids: [] } as unknown as BpmnNormativeMutationResult
  return { base, current, entry, result, savedNode, savedFlow }
}
afterEach(() => localStorage.clear())

it('keeps geometry and formatting edited after Undo instead of acknowledging them as restored', () => {
  const { base, current, entry, result } = setup()
  current.nodes.a.x = 200; current.nodes.a.label.fontSize = 27
  entry.nodes = [structuredClone(current.nodes.a)]
  const store = createCanvasStore(structuredClone(current))
  expect(applyBpmnCanvasReceipt(store, base, current, entry, result)).toBe(true)
  expect(store.doc.board.nodes.a).toMatchObject({ x: 200, label: { fontSize: 27 }, payload: { bpmn_draft_restored_from: 'first-restoration' } })
  expect(base.nodes.a).toMatchObject({ x: 10, label: { fontSize: 16 } })
  expect(current.nodes.a).toMatchObject({ x: 200, label: { fontSize: 27 } })
  expect(diffBoards(base, current)[0].data).toMatchObject({ x: 200, label: { fontSize: 27 } })
})

it('preserves an explicit visual-property removal made before the restore was sent', () => {
  const { base, current, entry, result } = setup()
  delete current.nodes.a.style.fill; entry.nodes = [structuredClone(current.nodes.a)]
  const store = createCanvasStore(structuredClone(current))
  expect(applyBpmnCanvasReceipt(store, base, current, entry, result)).toBe(true)
  expect(store.doc.board.nodes.a.style.fill).toBeUndefined()
  expect(base.nodes.a.style.fill).toBe('#ffffff')
})

it('keeps unsubmitted Undo formatting after a lost restore reply while preserving newer collaborator values', () => {
  const { base, current, entry, result, savedNode } = setup()
  current.nodes.a.label.fontSize = 27; entry.nodes = [structuredClone(current.nodes.a)]
  const recovery = createBpmnCanvasRecovery('draft', 'project', 'board')
  recovery.prepare(entry, base, current)
  const fresh = structuredClone(base); fresh.revision = 5; fresh.nodes.a = { ...structuredClone(savedNode), x: 500, label: { ...savedNode.label, text: 'Collaborator title', fontSize: 32 }, payload: { ...savedNode.payload, bpmn_draft_restored_from: 'newer-restoration' } }
  const restored = restoreUnsavedCanvasChanges('draft', fresh)!
  const reopened = createBpmnCanvasRecovery('draft', 'project', 'board')
  const board = rebaseRecoveredBpmnCanvas(fresh, fresh, restored, reopened.pending()!, result)
  expect(board.nodes.a).toMatchObject({ x: 500, label: { text: 'Collaborator title', fontSize: 27 }, payload: { bpmn_draft_restored_from: 'newer-restoration' } })
})

it('keeps a new connector’s unsent appearance while accepting its saved identity/defaults', () => {
  const { base, current, entry, result } = setup(true)
  delete current.edges.flow.style.bpmn_semantic_key
  current.edges.flow.style.stroke = '#aabbcc'
  entry.edges = [structuredClone(current.edges.flow)]
  const store = createCanvasStore(structuredClone(current))
  expect(applyBpmnCanvasReceipt(store, base, current, entry, result)).toBe(true)
  expect(store.doc.board.edges.flow.style).toMatchObject({ stroke: '#aabbcc', bpmn_semantic_key: 'Flow' })
  expect(base.edges.flow.style.stroke).toBe('#000000')
  expect(diffBoards(base, current).map(operation => Object.keys(operation.data!))).toEqual([['style']])
})

it('does not overwrite a collaborator’s later connector style when the new flow already had the requested default', () => {
  const { base, current, entry, result, savedFlow } = setup(true)
  delete current.edges.flow.style.bpmn_semantic_key; entry.edges = [structuredClone(current.edges.flow)]
  const fresh = structuredClone(base); fresh.revision = 5; fresh.edges.flow = { ...savedFlow, style: { ...savedFlow.style, stroke: '#ff0000' } }
  expect(rebaseRecoveredBpmnCanvas(fresh, base, current, entry, result).edges.flow.style.stroke).toBe('#ff0000')
})

it('keeps a restored connector’s unsubmitted colour without repeating its already saved label', () => {
  const { base, current, entry, result, savedFlow } = setup(true)
  current.edges.flow.style.stroke = '#aabbcc'; entry.edges = [structuredClone(current.edges.flow)]
  const fresh = structuredClone(base); fresh.revision = 5; fresh.edges.flow = { ...savedFlow, label: 'Collaborator newer label', style: { ...savedFlow.style, stroke: '#ff0000', bpmn_draft_restored_from: 'newer-restoration' } }
  const board = rebaseRecoveredBpmnCanvas(fresh, base, current, entry, result)
  expect(board.edges.flow).toMatchObject({ label: 'Collaborator newer label', style: { stroke: '#aabbcc', bpmn_draft_restored_from: 'newer-restoration' } })
})


it.each(['receipt', 'replay'])('keeps Undo connector bends while a restored endpoint still awaits its requested position (%s)', mode => {
  const { base, current, entry, result, savedFlow } = setup()
  current.edges.flow = { ...structuredClone(savedFlow), style: { ...savedFlow.style, manualRoute: true }, waypoints: [{ x: 200, y: 120 }] }
  entry.edges = [structuredClone(current.edges.flow)]
  entry.request.operations.push({ kind: 'create_flow', client_edge_id: 'flow', flow_kind: 'sequence', source_node_key: 'Activity', target_node_key: 'Other', source_side: 'right', source_offset: .5, target_side: 'left', target_offset: .5, waypoints: current.edges.flow.waypoints, label: savedFlow.label })
  result.changed_nodes[0].x = 500
  result.changed_edges = [{ ...structuredClone(current.edges.flow), source: { port: 'right', offset: .5, x: 660, y: 120 }, waypoints: [{ x: 660, y: 120 }, { x: 200, y: 120 }] }]
  let local: BoardDocument
  if (mode === 'receipt') {
    const store = createCanvasStore(structuredClone(current))
    expect(applyBpmnCanvasReceipt(store, base, current, entry, result)).toBe(true)
    local = store.doc.board
    expect(base.nodes.a.x).toBe(500)
    expect(base.edges.flow.waypoints).toEqual(result.changed_edges[0].waypoints)
  } else {
    const fresh = structuredClone(base); fresh.revision = result.board_revision
    fresh.nodes.a = structuredClone(result.changed_nodes[0]); fresh.edges.flow = structuredClone(result.changed_edges[0])
    local = rebaseRecoveredBpmnCanvas(fresh, base, current, entry, result)
  }
  expect(local.nodes.a.x).toBe(10)
  expect(local.edges.flow.waypoints).toEqual([{ x: 200, y: 120 }])
})


it.each(['receipt', 'replay'])('keeps bends when endpoint geometry is still pending from an earlier restoration batch (%s)', mode => {
  const { base, current, entry, result, savedFlow } = setup(true)
  current.nodes.a.x = 100
  current.edges.flow.waypoints = [{ x: 260, y: 130 }]
  current.edges.flow.style.manualRoute = true
  entry.edges = [structuredClone(current.edges.flow)]
  result.changed_edges = [{ ...structuredClone(current.edges.flow), waypoints: [{ x: 170, y: 130 }, { x: 260, y: 130 }] }]
  let local: BoardDocument
  if (mode === 'receipt') {
    const store = createCanvasStore(structuredClone(current))
    expect(applyBpmnCanvasReceipt(store, base, current, entry, result)).toBe(true)
    local = store.doc.board
  } else {
    const fresh=structuredClone(base);fresh.revision=result.board_revision;fresh.edges.flow=structuredClone(result.changed_edges[0])
    local=rebaseRecoveredBpmnCanvas(fresh,base,current,entry,result)
  }
  expect(local.nodes.a.x).toBe(100)
  expect(local.edges.flow.waypoints).toEqual([{ x: 260, y: 130 }])
})

it.each(['receipt','replay'])('keeps later geometry and formatting through a grouped Undo (%s)', mode => {
  const {base,current,entry,result}=setup()
  entry.request.operations=[{kind:'restore_elements',node_ids:['a'],flows:[]}]
  current.nodes.a.x=180;current.nodes.a.label.fontSize=32;entry.nodes=[structuredClone(current.nodes.a)]
  const recovery=createBpmnCanvasRecovery('bundle-reopen','project','board')
  recovery.prepare(entry,base,current)
  const reopened=createBpmnCanvasRecovery('bundle-reopen','project','board')
  expect(reopened.pending()?.request).toEqual(entry.request)
  if(mode==='receipt') {
    const store=createCanvasStore(structuredClone(current))
    expect(applyBpmnCanvasReceipt(store,base,current,reopened.pending()!,result)).toBe(true)
    expect(store.doc.board.nodes.a).toMatchObject({x:180,label:{fontSize:32}})
    expect(base.nodes.a.x).toBe(10)
  } else {
    const fresh=structuredClone(base);fresh.revision=result.board_revision;fresh.nodes.a=structuredClone(result.changed_nodes[0])
    expect(rebaseRecoveredBpmnCanvas(fresh,base,current,reopened.pending()!,result).nodes.a).toMatchObject({x:180,label:{fontSize:32}})
  }
})

it.each(['node','flow'])('rejects a grouped acknowledgement missing a requested %s outside the local footprint', missing => {
  const {base,current,entry,result}=setup()
  entry.request.operations=[{kind:'restore_elements',node_ids:['a',...(missing==='node'?['missing']:[])],flows:missing==='flow'?[{kind:'create_flow',client_edge_id:'missing-flow',flow_kind:'sequence',source_node_key:'Activity',target_node_key:'Other',source_side:'right',source_offset:.5,target_side:'left',target_offset:.5,waypoints:[],label:''}]:[]}]
  const saved=structuredClone(base);const store=createCanvasStore(structuredClone(current))
  expect(applyBpmnCanvasReceipt(store,base,current,entry,result)).toBe(false)
  expect(base).toEqual(saved)
})
