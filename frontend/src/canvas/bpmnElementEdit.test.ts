import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, setAccessToken } from '../api'
import * as authorityApi from '../bpmnNormativeAuthority'
import type { BoardDocument, BpmnDefinition, BpmnNormativeMutationResult } from '../types'
import { makeBpmnNode } from './bpmn'
import { saveBpmnElementEdit } from './bpmnElementEdit'
import { createCanvasStore } from './engine/store'

function legacyStore() {
  const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0 })
  const task = makeBpmnNode({
    id: 'task', boardId: 'board', kind: 'bpmnTask', label: 'Review', x: 100, y: 100,
    parentId: process.id, processId: process.id, payload: { bpmn_task_type: 'userTask' },
  })
  const board: BoardDocument = {
    id: 'board', name: 'Board', revision: 0,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [], nodes: { process, task }, edges: {}, order: ['process', 'task'],
  }
  return createCanvasStore(board)
}

const options = (store: ReturnType<typeof legacyStore>) => ({
  store, projectId: 'project', boardId: 'board', canEdit: true,
  getBoardRevision: () => 0,
  flushCurrentBoard: async () => {}, reloadCurrentBoard: async () => {}, afterCanonicalSave: async () => {},
})

describe('legacy BPMN element editing', () => {
  it('changes the task tag and name on the same canvas node', async () => {
    const store = legacyStore()
    await saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnTask', name: 'Send order', subtype: 'serviceTask' })
    expect(store.doc.board.nodes.task.id).toBe('task')
    expect(store.doc.board.nodes.task.label.text).toBe('Send order')
    expect(store.doc.board.nodes.task.payload.bpmn_task_type).toBe('serviceTask')
    await saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnGateway', name: 'Decision', subtype: 'exclusive' })
    expect(store.doc.board.nodes.task.id).toBe('task')
    expect(store.doc.board.nodes.task.node_type).toBe('bpmnGateway')
    expect(store.doc.board.nodes.task.payload.bpmn_gateway_type).toBe('exclusive')
  })

  it('refuses editing a locked node without changing it', async () => {
    const store = legacyStore()
    store.actions.updateNode('task', { locked: true })
    const before = store.doc.board.nodes.task
    await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnGateway', name: 'Decision', subtype: 'exclusive' })).rejects.toThrow('cannot be edited')
    expect(store.doc.board.nodes.task).toEqual(before)
  })
})

describe('normative BPMN lane actor editing', () => {
  afterEach(() => vi.restoreAllMocks())

  it('commits the actor binding through the normative operation', async () => {
    const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0 })
    process.model_object_id = 'model'
    process.payload.bpmn_semantic_key = 'Process'
    const lane = makeBpmnNode({
      id: 'lane', boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 48,
      parentId: process.id, processId: process.id, payload: { bpmn_semantic_key: 'Lane_review' },
    })
    const store = createCanvasStore({
      id: 'board', name: 'Board', revision: 1,
      camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
      layers: [], nodes: { process, lane }, edges: {}, order: ['process', 'lane'],
    })
    store.data.snapshot.bpmnDefinitions = [{
      id: 'definition', processModelObjectId: 'model', revision: 3,
      normativeAuthority: { graphSha256: 'a'.repeat(64) },
    } as BpmnDefinition]
    const actorBinding = {
      schema_version: 1 as const, actor_kind: 'human' as const, mapping_state: 'draft' as const,
      role_release: { release_key: 'finance', version: 1, content_digest: `sha256:${'b'.repeat(64)}` },
      primary_business_role: { role_key: 'invoice-reviewer', role_version: 1, name: 'Invoice Reviewer' },
      application_roles: [], secondary_responsibilities: [],
    }
    const result = { result_graph_sha256: 'c'.repeat(64), changed_nodes: [lane] } as BpmnNormativeMutationResult
    const call = vi.spyOn(api, 'applyBpmnNormativeOperations').mockResolvedValue(result)
    const reloadCurrentBoard = vi.fn(async () => {})
    const applyCanonicalResult = vi.fn()

    await saveBpmnElementEdit({
      ...options(store), getBoardRevision: () => 1, reloadCurrentBoard, applyCanonicalResult,
    }, lane.id, { nodeType: 'bpmnLane', name: 'Review invoices', subtype: '', actorBinding })

    expect(call.mock.calls[0][2].operations[0]).toMatchObject({
      kind: 'edit_element', semantic_node_key: 'Lane_review', actor_binding: actorBinding,
    })
    expect(applyCanonicalResult).toHaveBeenCalledWith(result, expect.objectContaining({ id: 'board', revision: 1,
      nodes: expect.objectContaining({ lane: expect.objectContaining({ node_type: 'bpmnLane' }) }) }))
    expect(reloadCurrentBoard).not.toHaveBeenCalled()
  })
})


describe('governed edit concurrency', () => {
  it('shows the proposed label before the flush or server completes without changing persisted board diffs', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    let finishFlush!: () => void
    const waiting = new Promise<void>(resolve => { finishFlush = resolve })
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockResolvedValue({ changed_nodes: [] } as unknown as BpmnNormativeMutationResult)
    const save = saveBpmnElementEdit({ ...options(store), flushCurrentBoard: () => waiting }, 'task', { nodeType: 'bpmnTask', name: 'Instant preview', subtype: 'task' })
    expect(store.$nodeEditPreviews.get().task.label?.text).toBe('Instant preview')
    expect(store.doc.board.nodes.task.label.text).toBe('Review')
    expect(send).not.toHaveBeenCalled()
    finishFlush()
    await save
    expect(store.$nodeEditPreviews.get().task).toBeUndefined()
  })
  it('retains the proposed label when a save fails so it can be corrected and retried', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValue({ status: 422 })
    await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnTask', name: 'Keep this edit', subtype: 'task' })).rejects.toEqual({ status: 422 })
    expect(store.$nodeEditPreviews.get().task.label?.text).toBe('Keep this edit')
    expect(store.doc.board.nodes.task.label.text).toBe('Review')
  })

  afterEach(() => vi.restoreAllMocks())
  it('flushes movement and retries only stale authority with one request ID', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    const flush = vi.fn(async () => {})
    vi.spyOn(authorityApi, 'readBpmnNormativeAuthority').mockResolvedValue({ board_revision: 4, definition_revision: 3, graph_sha256: 'fresh' })
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValueOnce({ status: 409, body: { detail: { code: 'stale_board_revision' } } })
      .mockResolvedValueOnce({ changed_nodes: [] } as unknown as BpmnNormativeMutationResult)
    await saveBpmnElementEdit({ ...options(store), flushCurrentBoard: flush }, 'task', { nodeType: 'bpmnTask', name: 'Changed', subtype: 'task' })
    expect(flush).toHaveBeenCalledOnce()
    expect(send).toHaveBeenCalledTimes(2)
    expect(send.mock.calls[1][2]).toMatchObject({ expected_board_revision: 4, expected_definition_revision: 3, expected_graph_sha256: 'fresh', client_request_id: send.mock.calls[0][2].client_request_id })
  })
  it('does not retry structural errors or unknown conflicts', async () => {
    for (const error of [{ status: 422 }, { status: 409, body: { detail: { code: 'locked' } } }]) {
      const store = legacyStore()
      store.doc.board.nodes.process.model_object_id = 'model'
      store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
        normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
      const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValue(error)
      await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnTask', name: 'Changed', subtype: 'task' })).rejects.toEqual(error)
      expect(send).toHaveBeenCalledOnce()
      send.mockRestore()
    }
  })
})


describe('draft type changes', () => {
  afterEach(() => vi.restoreAllMocks())
  it('previews a gateway immediately and saves it through the draft path without moving it', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    const original = structuredClone(store.doc.board.nodes.task)
    let finishFlush!: () => void
    const waiting = new Promise<void>(resolve => { finishFlush = resolve })
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockResolvedValue({ changed_nodes: [] } as unknown as BpmnNormativeMutationResult)
    const save = saveBpmnElementEdit({ ...options(store), flushCurrentBoard: () => waiting }, 'task', {
      nodeType: 'bpmnGateway', name: 'Decision draft', subtype: 'parallel',
    })
    expect(store.$nodeEditPreviews.get().task).toMatchObject({ node_type: 'bpmnGateway',
      payload: expect.objectContaining({ bpmn_gateway_type: 'parallel' }), label: expect.objectContaining({ text: 'Decision draft' }) })
    expect(store.$nodeEditPreviews.get().task.width).toBeUndefined()
    expect(store.doc.board.nodes.task).toEqual(original)
    expect(send).not.toHaveBeenCalled()
    finishFlush()
    await save
    expect(send.mock.calls[0][3]).toEqual({ draft: true })
    expect(send.mock.calls[0][2].operations[0]).toMatchObject({ node_type: 'bpmnGateway', subtype: 'parallel' })
  })
  it('keeps the proposed type visible if the connection drops', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValue(new Error('Connection dropped'))
    await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnEndEvent', name: 'End draft', subtype: '' }))
      .rejects.toThrow('Connection dropped')
    expect(store.$nodeEditPreviews.get().task.node_type).toBe('bpmnEndEvent')
    expect(store.doc.board.nodes.task.node_type).toBe('bpmnTask')
  })
})


describe('unfinished non-flow type conversions', () => {
  afterEach(() => vi.restoreAllMocks())
  it.each(['bpmnDataObject', 'bpmnAnnotation'] as const)('keeps connected %s conversions editable as drafts', async nodeType => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    store.doc.board.edges.flow = { id: 'flow', source_node_id: 'task', target_node_id: 'task',
      style: { bpmnFlow: true }, label: '', source: {}, target: {}, waypoints: [], board_id: 'board',
      routing: 'smoothstep', directed: true, rewirable: true, sort_order: 0, revision: 0 }
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockResolvedValue({ changed_nodes: [] } as unknown as BpmnNormativeMutationResult)
    await saveBpmnElementEdit(options(store), 'task', { nodeType, name: 'Unfinished conversion', subtype: '' })
    expect(send.mock.calls[0][3]).toEqual({ draft: true })
    expect(send.mock.calls[0][2].operations[0]).toMatchObject({ node_type: nodeType })
    expect(store.doc.board.edges.flow.source_node_id).toBe('task')
  })
})


describe('editing a retained preview', () => {
  afterEach(() => vi.restoreAllMocks())
  it('retains a failed type preview while saving a corrected name', async () => {
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Connection dropped'))
      .mockResolvedValueOnce({ changed_nodes: [] } as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnGateway', name: 'Draft decision', subtype: 'parallel' }))
      .rejects.toThrow('Connection dropped')
    let finishFlush!: () => void
    const waiting = new Promise<void>(resolve => { finishFlush = resolve })
    const correction = saveBpmnElementEdit({ ...options(store), flushCurrentBoard: () => waiting }, 'task', {
      nodeType: 'bpmnGateway', name: 'Corrected decision', subtype: 'parallel',
    })
    expect(store.$nodeEditPreviews.get().task).toMatchObject({ node_type: 'bpmnGateway',
      label: expect.objectContaining({ text: 'Corrected decision' }), payload: expect.objectContaining({ bpmn_gateway_type: 'parallel' }) })
    expect(store.doc.board.nodes.task.node_type).toBe('bpmnTask')
    finishFlush()
    await correction
    expect(send.mock.calls[1][3]).toEqual({ draft: true })
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({ node_type: 'bpmnGateway', subtype: 'parallel', name: 'Corrected decision' })
  })
})


describe('account changes while an element waits for the board flush', () => {
  afterEach(() => { vi.restoreAllMocks(); setAccessToken('') })
  it('never sends the waiting element edit as the next user', async () => {
    setAccessToken('user-A-test-token')
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    let finish!: () => void
    const flush = new Promise<void>(done => { finish = done })
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations')
    const pending = saveBpmnElementEdit({ ...options(store), flushCurrentBoard: () => flush }, 'task', {
      nodeType: 'bpmnTask', name: 'User A pending title', subtype: 'userTask',
    })
    setAccessToken('user-B-test-token')
    finish()
    await expect(pending).rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(send).not.toHaveBeenCalled()
  })
})


describe('account changes while resolving an element edit conflict', () => {
  afterEach(() => { vi.restoreAllMocks(); setAccessToken('') })
  it('does not send the retry as the next user after reading authority', async () => {
    setAccessToken('user-A-test-token')
    const store = legacyStore()
    store.doc.board.nodes.process.model_object_id = 'model'
    store.data.snapshot.bpmnDefinitions = [{ id: 'definition', processModelObjectId: 'model', revision: 1,
      normativeAuthority: { graphSha256: 'old' } } as BpmnDefinition]
    const send = vi.spyOn(api, 'applyBpmnNormativeOperations').mockRejectedValue({ status: 409, body: { detail: { code: 'stale_board_revision' } } })
    vi.spyOn(authorityApi, 'readBpmnNormativeAuthority').mockImplementationOnce(async () => {
      setAccessToken('user-B-test-token')
      return { board_revision: 2, definition_revision: 1, graph_sha256: 'new' }
    })
    await expect(saveBpmnElementEdit(options(store), 'task', { nodeType: 'bpmnTask', name: 'Old account edit', subtype: 'task' }))
      .rejects.toMatchObject({ code: 'auth_session_changed' })
    expect(send).toHaveBeenCalledTimes(1)
  })
})


function laneDraftStore() {
  const store=legacyStore()
  store.doc.board.nodes.process.model_object_id='model'
  store.doc.board.nodes.task=makeBpmnNode({ id:'task',boardId:'board',kind:'bpmnLane',label:'Review invoices',x:0,y:48,
    parentId:'process',processId:'process',payload:{bpmn_semantic_key:'Lane_review'} })
  store.data.snapshot.bpmnDefinitions=[{ id:'definition',processModelObjectId:'model',revision:1,
    normativeAuthority:{graphSha256:'old'} } as BpmnDefinition]
  return store
}
const laneProposal={schema_version:1 as const,actor_kind:'human' as const,mapping_state:'draft' as const,
  role_release:{release_key:'roles',version:1,content_digest:'sha256:'+'a'.repeat(64)},
  primary_business_role:{role_key:'reviewer',role_version:1,name:'Invoice Reviewer'},application_roles:[],secondary_responsibilities:[]}

describe('recoverable lane actor proposals',()=>{
  afterEach(()=>vi.restoreAllMocks())
  it('shows the actor proposal immediately while its previous board save is still waiting',async()=>{
    const store=laneDraftStore()
    let finish!:()=>void
    const waiting=new Promise<void>(done=>{finish=done})
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    const pending=saveBpmnElementEdit({...options(store),flushCurrentBoard:()=>waiting},'task',{
      nodeType:'bpmnLane',name:'Review invoices',subtype:'',actorBinding:laneProposal,
    })
    expect(store.$nodeEditPreviews.get().task.payload?.bpmn_actor_binding).toEqual(laneProposal)
    expect(store.doc.board.nodes.task.payload.bpmn_actor_binding).toBeUndefined()
    expect(send).not.toHaveBeenCalled()
    finish();await pending
    expect(send.mock.calls[0][3]).toEqual({draft:true})
    expect(send.mock.calls[0][2].operations[0]).toMatchObject({actor_binding:laneProposal})
  })
  it('carries a failed actor proposal into a later name correction',async()=>{
    const store=laneDraftStore()
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Connection dropped'))
      .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Review invoices',subtype:'',actorBinding:laneProposal}))
      .rejects.toThrow('Connection dropped')
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Corrected lane title',subtype:''})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({name:'Corrected lane title',actor_binding:laneProposal})
    expect(send.mock.calls[1][3]).toEqual({draft:true})
  })
  it('keeps a failed removal explicit when a later edit corrects the lane title',async()=>{
    const store=laneDraftStore();store.doc.board.nodes.task.payload.bpmn_actor_binding=laneProposal
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Connection dropped'))
      .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Review invoices',subtype:'',actorBinding:null}))
      .rejects.toThrow('Connection dropped')
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Unassigned lane',subtype:''})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({actor_binding:null})
  })
})


it('does not rewrite an unchanged actor because JSON keys arrived in another order',async()=>{
  const store=laneDraftStore()
  store.doc.board.nodes.task.payload.bpmn_actor_binding=laneProposal
  const reordered=Object.fromEntries(Object.entries(laneProposal).reverse()) as typeof laneProposal
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Changed title only',subtype:'',actorBinding:reordered})
    expect(send.mock.calls[0][2].operations[0]).not.toHaveProperty('actor_binding')
  } finally {vi.restoreAllMocks()}
})


it('keeps a failed catalogue revision selection with a later title correction',async()=>{
  const store=laneDraftStore()
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Connection dropped'))
    .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'First',subtype:'',actorBinding:laneProposal,
      actorBindingSourceRevisionId:'00000000-0000-4000-8000-000000000001'})).rejects.toThrow('Connection dropped')
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Corrected',subtype:''})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({actor_binding:laneProposal,actor_binding_source_revision_id:'00000000-0000-4000-8000-000000000001'})
  } finally {vi.restoreAllMocks()}
})

it('does not reuse a failed catalogue selection when the user enters another manual actor',async()=>{
  const store=laneDraftStore()
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Connection dropped'))
    .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'First',subtype:'',actorBinding:laneProposal,
      actorBindingSourceRevisionId:'00000000-0000-4000-8000-000000000001'})).rejects.toThrow('Connection dropped')
    const manual={...laneProposal,primary_business_role:{...laneProposal.primary_business_role,name:'Another reviewer'}}
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Corrected',subtype:'',actorBinding:manual})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({actor_binding:manual})
    expect(send.mock.calls[1][2].operations[0]).not.toHaveProperty('actor_binding_source_revision_id')
  } finally {vi.restoreAllMocks()}
})


it('includes the current actor when only its catalogue revision is changed',async()=>{
  const store=laneDraftStore();store.doc.board.nodes.task.payload.bpmn_actor_binding=laneProposal
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnLane',name:'Review invoices',subtype:'',
      actorBindingSourceRevisionId:'00000000-0000-4000-8000-000000000001'})
    expect(send.mock.calls[0][2].operations[0]).toMatchObject({actor_binding:laneProposal,
      actor_binding_source_revision_id:'00000000-0000-4000-8000-000000000001'})
  } finally {vi.restoreAllMocks()}
})


function bindingDraftStore() {
  const store=legacyStore();store.doc.board.nodes.process.model_object_id='model'
  store.data.snapshot.bpmnDefinitions=[{id:'definition',processModelObjectId:'model',revision:1,normativeAuthority:{graphSha256:'old'}} as BpmnDefinition]
  return store
}
const aiDraft={schema_version:3 as const,agent_classification:'non-deterministic' as const}
const processViewDraft={schema_version:1 as const,view_kind:'execution_detail' as const,lane_basis:'execution_actor' as const}

describe('durable AI and process setting previews',()=>{
  afterEach(()=>vi.restoreAllMocks())
  it.each(['agent','view'] as const)('shows %s changes before flushing and chooses draft saving',async(kind)=>{
    const store=bindingDraftStore();const id=kind==='agent'?'task':'process'
    let finish!:()=>void;const waiting=new Promise<void>(resolve=>{finish=resolve})
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    const pending=saveBpmnElementEdit({...options(store),flushCurrentBoard:()=>waiting},id,{
      nodeType:kind==='agent'?'bpmnTask':'bpmnContainer',name:'Changed',subtype:kind==='agent'?'task':'',
      ...(kind==='agent'?{agentBinding:aiDraft}:{viewBinding:processViewDraft}),
    })
    expect(store.$nodeEditPreviews.get()[id].payload?.[kind==='agent'?'bpmn_agent_activity_binding':'bpmn_process_view_binding'])
      .toEqual(kind==='agent'?aiDraft:processViewDraft)
    expect(send).not.toHaveBeenCalled();finish();await pending
    expect(send.mock.calls[0][3]).toEqual({draft:true})
  })
  it.each(['agent','view'] as const)('carries failed %s assignment and removal into later title edits',async(kind)=>{
    const store=bindingDraftStore();const id=kind==='agent'?'task':'process';const nodeType=kind==='agent'?'bpmnTask':'bpmnContainer';const subtype=kind==='agent'?'task':''
    const field=kind==='agent'?'agentBinding':'viewBinding';const payloadKey=kind==='agent'?'bpmn_agent_activity_binding':'bpmn_process_view_binding'
    const binding=kind==='agent'?aiDraft:processViewDraft
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Dropped'))
      .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store),id,{nodeType,name:'First',subtype,[field]:binding})).rejects.toThrow('Dropped')
    await saveBpmnElementEdit(options(store),id,{nodeType,name:'Later title',subtype})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({[kind==='agent'?'agent_binding':'view_binding']:binding})
    store.doc.board.nodes[id].payload[payloadKey]=binding
    send.mockRejectedValueOnce(new Error('Dropped removal')).mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store),id,{nodeType,name:'Remove',subtype,[field]:null})).rejects.toThrow('Dropped removal')
    await saveBpmnElementEdit(options(store),id,{nodeType,name:'Later unassigned title',subtype})
    expect(send.mock.calls[3][2].operations[0]).toMatchObject({[kind==='agent'?'agent_binding':'view_binding']:null})
  })
  it('keeps an explicit AI removal when a failed type change is corrected later',async()=>{
    const store=bindingDraftStore();store.doc.board.nodes.task.payload.bpmn_agent_activity_binding=aiDraft
    const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Dropped'))
      .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnGateway',name:'Decision',subtype:'exclusive',agentBinding:null})).rejects.toThrow('Dropped')
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnGateway',name:'Corrected decision',subtype:'exclusive'})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({node_type:'bpmnGateway',agent_binding:null})
  })
})


it('saves a blank primary pool name immediately and carries it into later correction',async()=>{
  const store=bindingDraftStore();store.doc.board.nodes.process.payload.bpmn_participant_name='Operations'
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Dropped'))
    .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await expect(saveBpmnElementEdit(options(store),'process',{nodeType:'bpmnContainer',name:'Process',subtype:'',participantName:''})).rejects.toThrow('Dropped')
    expect(store.$nodeEditPreviews.get().process.payload?.bpmn_participant_name).toBe('')
    await saveBpmnElementEdit(options(store),'process',{nodeType:'bpmnContainer',name:'Corrected process title',subtype:''})
    expect(send.mock.calls[1][2].operations[0]).toMatchObject({primary_participant_name:''})
    expect(send.mock.calls[1][3]).toEqual({draft:true})
  } finally {vi.restoreAllMocks()}
})

it('does not turn an unchanged primary pool label into a separate strict edit',async()=>{
  const store=bindingDraftStore();store.doc.board.nodes.process.payload.bpmn_participant_name='Operations'
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await saveBpmnElementEdit(options(store),'process',{nodeType:'bpmnContainer',name:'Renamed process',subtype:'',participantName:'Operations'})
    expect(send.mock.calls[0][2].operations[0]).not.toHaveProperty('primary_participant_name')
    expect(send.mock.calls[0][3]).toEqual({draft:true})
  } finally {vi.restoreAllMocks()}
})


it('does not overwrite another editor’s AI setting when retrying an unrelated subtype change',async()=>{
  const store=bindingDraftStore();store.doc.board.nodes.task.payload.bpmn_agent_activity_binding=aiDraft
  const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Dropped subtype change'))
    .mockResolvedValueOnce({changed_nodes:[]} as unknown as BpmnNormativeMutationResult)
  try {
    await expect(saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnTask',name:'First',subtype:'serviceTask'})).rejects.toThrow('Dropped subtype change')
    store.doc.board.nodes.task.payload.bpmn_agent_activity_binding={schema_version:3,agent_classification:'deterministic'}
    await saveBpmnElementEdit(options(store),'task',{nodeType:'bpmnTask',name:'Later title',subtype:'serviceTask'})
    expect(send.mock.calls[1][2].operations[0]).not.toHaveProperty('agent_binding')
  } finally {vi.restoreAllMocks()}
})
