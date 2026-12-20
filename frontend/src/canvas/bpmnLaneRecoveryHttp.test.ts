/** Isolated opt-in production-helper/API QA; no physical Chrome proof. */
import { afterEach, expect, it, vi } from 'vitest'
import { writeFileSync } from 'node:fs'
import { api, setAccessToken } from '../api'
import { bpmnDraftStates, readBpmnDraft, validateBpmnDraft } from '../bpmnDrafts'
import type { BoardDocument, BoardSnapshot, BpmnNormativeMutationRequest } from '../types'
import { createCanvasStore, boardFromSnapshot } from './engine/store'
import { diffBoards } from './engine/diff'
import { applyCommittedCanvasBatch } from './engine/operationBatches'
import { buildBpmnRouteMutationRequest, partitionGovernedBpmnOperations } from './bpmnRouteSync'
import { captureBpmnRecoveryChanges } from './bpmnRecoveryPatches'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas } from './bpmnCreationRecovery'
import { applyBpmnCanvasReceipt } from './bpmnCanvasReceipt'
import { applyCanonicalBpmnReceipt } from './canonicalBpmnReceipt'
import { restoreUnsavedCanvasChanges, clearUnsavedCanvasChanges } from './unsavedCanvasChanges'
import { drainCanvasFlush } from './canvasFlushDrain'
import { saveBpmnElementEdit, sendPendingBpmnElementEdit, type SaveBpmnElementOptions } from './bpmnElementEdit'
import { createBpmnEditRecovery, type BpmnEditRecovery } from './bpmnEditRecovery'

function operationTrace(operations: BpmnNormativeMutationRequest['operations']) {
  return {operation_kinds:operations.map(operation=>operation.kind),
    grouped_restore_node_count:operations.reduce((count,operation)=>count+(operation.kind==='restore_elements'?operation.node_ids.length:0),0),
    grouped_restore_flow_count:operations.reduce((count,operation)=>count+(operation.kind==='restore_elements'?operation.flows.length:0),0)}
}
const enabled = Boolean(process.env.BPMN_QA_BASE && process.env.BPMN_QA_TOKEN && process.env.BPMN_QA_CREATOR_TOKEN && process.env.BPMN_QA_FIXTURES)
const scopes = enabled ? JSON.parse(process.env.BPMN_QA_FIXTURES!) : []
const rows: Array<Record<string, unknown>> = []
const semanticControllers: BpmnEditRecovery[] = []
const modes = ['delete-lane-lost-reply', 'lane-undo-font', 'lane-undo-collaborator', 'lane-undo-title']
afterEach(() => { for (const item of semanticControllers.splice(0)) item.dispose(); vi.restoreAllMocks(); setAccessToken(''); bpmnDraftStates.set({}); localStorage.clear(); if(enabled)writeFileSync(process.env.BPMN_QA_OUTPUT!,JSON.stringify(rows,null,2)) })
for (const count of [10, 100, 500]) for (const mode of modes) it.skipIf(!enabled)(`${mode} on the ${count}-task agent board`, async () => {
  const scope = scopes.find((item: { count: number }) => item.count === count), baseUrl = process.env.BPMN_QA_BASE!
  const nativeFetch = globalThis.fetch.bind(globalThis), operations: Array<Record<string, unknown>> = [], requests:Array<Record<string,unknown>>=[]
  const attempt:Record<string,unknown>={app:process.env.BPMN_QA_APP,count,mode,board:scope.board,operations,requests,completed:false}
  rows.push(attempt)
  let loseReply = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input).startsWith('/api/v1') ? baseUrl + String(input).slice('/api/v1'.length) : String(input)
    const started = performance.now(), response = await nativeFetch(url, init)
    await response.clone().arrayBuffer()
    requests.push({path:new URL(url).pathname,method:init?.method||'GET',status:response.status,seconds:(performance.now()-started)/1000})
    if (url.endsWith('/operations')) operations.push({ status: response.status, seconds: (performance.now() - started) / 1000, actor: 'human', ...operationTrace(JSON.parse(String(init?.body || '{}')).operations || []) })
    if (loseReply && url.endsWith('/drafts/operations')) { loseReply = false; throw new TypeError('Lost deletion reply after commit') }
    return response
  })
  setAccessToken(process.env.BPMN_QA_TOKEN!)
  expect((await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)).requires_validation).toBe(false)
  const originalSnapshot = await api.snapshot(scope.board), original = boardFromSnapshot(originalSnapshot)
  const node = Object.values(original.nodes).find(item => item.payload.bpmn_semantic_key === 'Operations')!
  const flow = Object.values(original.edges).find(item => item.style.bpmnFlowKind === 'sequence')!
  expect(node).toBeDefined(); expect(flow).toBeDefined()
  const historyStore = createCanvasStore(structuredClone(original), originalSnapshot)
  const deletePreviewStarted=performance.now()
  historyStore.actions.setSelection([node.id]); historyStore.actions.deleteSelection()
  const deletePreviewMs=performance.now()-deletePreviewStarted
  const deleted = structuredClone(historyStore.doc.board), flowOnly = mode === 'delete-flow-lost-reply'
  const removedNodeIds = new Set<string>()
  if (!flowOnly) {
    removedNodeIds.add(node.id)
    for (const item of Object.values(original.nodes)) if (item.payload.bpmn_attached_to_key === node.payload.bpmn_semantic_key) removedNodeIds.add(item.id)
    let added=true
    while(added) {
      added=false
      for(const item of Object.values(original.nodes)) if(item.parent_node_id&&removedNodeIds.has(item.parent_node_id)&&!removedNodeIds.has(item.id)) { removedNodeIds.add(item.id);added=true }
    }
    for (const id of removedNodeIds) delete deleted.nodes[id]
  }
  for (const edge of Object.values(original.edges)) if (edge.id === flow.id || removedNodeIds.has(edge.source_node_id || '') || removedNodeIds.has(edge.target_node_id || '')) delete deleted.edges[edge.id]
  expect(Object.keys(deleted.nodes).sort()).toEqual(Object.keys(historyStore.doc.board.nodes).sort())
  expect(Object.keys(deleted.edges).sort()).toEqual(Object.keys(historyStore.doc.board.edges).sort())
  const firstGroup = partitionGovernedBpmnOperations(original, deleted, originalSnapshot, diffBoards(original, deleted)).mutationGroups
  expect(firstGroup).toHaveLength(1); expect(firstGroup[0].mode).toBe('remove')
  const key = `qa-v100-lane:${process.env.BPMN_QA_APP}:${process.env.BPMN_QA_HUMAN}:${scope.board}:unsaved`
  const send = (request: BpmnNormativeMutationRequest) => api.applyBpmnNormativeOperations(scope.project, scope.definition, request, { draft: true })
  const initial = createBpmnCanvasRecovery(key, scope.project, scope.board)
  initial.prepare({ projectId: scope.project, definitionId: scope.definition, mode: 'remove',
    request: buildBpmnRouteMutationRequest(firstGroup[0], crypto.randomUUID()),
    nodes: firstGroup[0].nodeIds.map(id => structuredClone(original.nodes[id])), edges: firstGroup[0].edgeIds.map(id => structuredClone(original.edges[id])),
  }, original, deleted)
  const deleteRequest = initial.pending()!.request
  function open(snapshot: BoardSnapshot) {
    let baseline = boardFromSnapshot(snapshot)
    const store = createCanvasStore(restoreUnsavedCanvasChanges(key, baseline) || structuredClone(baseline), snapshot)
    const recovery = createBpmnCanvasRecovery(key, scope.project, scope.board, store.doc.board)
    const remaining = () => {
      const diff = diffBoards(baseline, store.doc.board), pending = recovery.pending()?.request.client_request_id || null
      return diff.length || pending ? JSON.stringify({ diff, pending }) : null
    }
    const reconcile = async (result: Awaited<ReturnType<typeof send>>) => {
      const freshSnapshot = await api.snapshot(scope.board), fresh = boardFromSnapshot(freshSnapshot)
      const board = rebaseRecoveredBpmnCanvas(fresh, baseline, store.doc.board, recovery.pending()!, result)
      recovery.complete(fresh, board)
      baseline = structuredClone(fresh)
      store.actions.loadBoard(board, { preserveSelection: true }); store.actions.loadSnapshot(freshSnapshot)
    }
    const one = async () => {
      if (recovery.hasPending()) { await reconcile(await send(recovery.pending()!.request)); return }
      const captured = structuredClone(store.doc.board), diff = diffBoards(baseline, captured)
      if (!diff.length) return
      const partition = partitionGovernedBpmnOperations(baseline, captured, store.data.snapshot, diff)
      if (partition.mutationGroups.length) {
        const group = partition.mutationGroups[0], definition = store.data.snapshot.bpmnDefinitions!.find(item => item.id === group.definitionId)!
        const request = buildBpmnRouteMutationRequest({ ...group, expectedBoardRevision: baseline.revision, expectedDefinitionRevision: definition.revision, expectedGraphSha256: definition.normativeAuthority!.graphSha256! }, crypto.randomUUID(), { expectedBoardRevision: baseline.revision })
        if (group.mode === 'remove') recovery.prepare({ projectId: scope.project, definitionId: scope.definition, request, mode: 'remove', nodes: group.nodeIds.map(id => structuredClone(baseline.nodes[id])), edges: group.edgeIds.map(id => structuredClone(baseline.edges[id])) }, baseline, store.doc.board)
        else if (group.mode === 'create') recovery.prepare({ projectId: scope.project, definitionId: scope.definition, request, nodes: group.nodeIds.map(id => structuredClone(captured.nodes[id])), edges: group.edgeIds.map(id => structuredClone(captured.edges[id])) }, baseline, store.doc.board)
        else recovery.prepare({ projectId: scope.project, definitionId: scope.definition, request, mode: 'change', nodes: [], edges: [], changes: captureBpmnRecoveryChanges(baseline, captured, request) }, baseline, store.doc.board)
        const result = await send(recovery.pending()!.request)
        if (applyBpmnCanvasReceipt(store, baseline, captured, recovery.pending()!, result)) recovery.complete(baseline, store.doc.board)
        else await reconcile(result)
        return
      }
      const result = await api.boardOperations(scope.board, { baseRevision: baseline.revision, clientRequestId: crypto.randomUUID(), operations: partition.genericOperations })
      applyCommittedCanvasBatch(baseline, store.doc.board, captured, partition.genericOperations, result)
      store.data.snapshot.board.revision = result.revision
    }
    const drain = () => drainCanvasFlush({ current: () => true, flush: one, remaining, failed: () => false, stalled: () => { throw new Error('Recovery/restore made no progress: ' + remaining()) } })
    return { store, recovery, drain, baseline: () => baseline }
  }
  const creatorRequest = async (snapshot: BoardSnapshot, request: BpmnNormativeMutationRequest) => {
    const status = await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
    const started = performance.now(), response = await nativeFetch(`${baseUrl}/projects/${scope.project}/bpmn/definitions/${scope.definition}/drafts/operations`, {
      method: 'POST', headers: { Authorization: `Bearer ${process.env.BPMN_QA_CREATOR_TOKEN!}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_id: status.base_id, board_id: scope.board, process_id: scope.process, client_request_id: request.client_request_id, expected_board_revision: snapshot.board.revision, operations: request.operations }),
    })
    const value = await response.json(); operations.push({ status: response.status, seconds: (performance.now() - started) / 1000, actor: 'creator-collaborator', ...operationTrace(request.operations) })
    expect(response.status, JSON.stringify(value)).toBe(200)
    return value
  }
  const moveCreator = async (dx: number) => {
    const snapshot = await api.snapshot(scope.board), board = boardFromSnapshot(snapshot), moved = structuredClone(board)
    moved.nodes[node.id].x = node.x + dx
    const group = partitionGovernedBpmnOperations(board, moved, snapshot, diffBoards(board, moved)).mutationGroups[0]
    await creatorRequest(snapshot, buildBpmnRouteMutationRequest(group, crypto.randomUUID()))
  }
  let row: Record<string, unknown> | undefined
  try {
    loseReply = true; await expect(send(deleteRequest)).rejects.toBeInstanceOf(TypeError)
    const undo = mode.includes('undo')
    let undoPreviewMs: number | undefined
    if (undo) { const started=performance.now();historyStore.actions.undo();undoPreviewMs=performance.now()-started }
    const desired = undo ? structuredClone(historyStore.doc.board) : deleted
    if (undo && mode !== 'node-undo-redo') {
      if (mode === 'lane-undo-font') desired.nodes[node.id].x += 35
      desired.nodes[node.id].label.fontSize = 27
      if (mode === 'lane-undo-collaborator') desired.edges[flow.id].style.stroke = '#aabbcc'
    }
    initial.observe(desired)
    const redo = mode === 'node-undo-redo'
    if (redo) initial.observe(deleted)
    initial.preserve(original, redo ? deleted : desired)
    const collaboration = mode.includes('collaborator') || redo
    if (collaboration) {
      for(let phase=0;phase<30;phase++) {
        const snapshot = await api.snapshot(scope.board), board = boardFromSnapshot(snapshot)
        const group = partitionGovernedBpmnOperations(board, original, snapshot, diffBoards(board, original)).mutationGroups.find(item => item.mode === 'create')
        if(!group)break
        if(phase===29)throw new Error('Creator lane restoration did not finish')
        expect(group.operations.length).toBeLessThanOrEqual(256)
        await creatorRequest(snapshot, buildBpmnRouteMutationRequest(group, crypto.randomUUID()))
      }
      await moveCreator(90)
    }
    const opened = open(await api.snapshot(scope.board))
    if (mode === 'lane-undo-collaborator') await moveCreator(120) // A newer change after reopening too.
    let inlinePreviewMs: number | undefined
    const pipelineRequestStart=requests.length
    const pipelineStarted=performance.now()
    if (mode === 'lane-undo-title') {
      const options: SaveBpmnElementOptions = { store: opened.store, projectId: scope.project, boardId: scope.board, canEdit: true,
        getBoardRevision: () => opened.baseline().revision, flushCurrentBoard: opened.drain,
        reloadCurrentBoard: async () => { throw new Error('Complete receipts should suffice after restoration') }, afterCanonicalSave: async () => {},
        applyCanonicalResult: (result, captured) => applyCanonicalBpmnReceipt(opened.store, opened.baseline(), captured, result),
      }
      const controller = createBpmnEditRecovery({ store: opened.store, projectId: scope.project, boardId: scope.board, key: key + ':bpmn', send: (entry, before, current) => sendPendingBpmnElementEdit(options, entry, before, current) })
      semanticControllers.push(controller)
      const started = performance.now(), saving = saveBpmnElementEdit({ ...options, recovery: controller }, node.id, { nodeType: 'bpmnLane', name: 'Title after deletion Undo', subtype: '' })
      expect(opened.store.$nodeEditPreviews.get()[node.id].label?.text).toBe('Title after deletion Undo')
      inlinePreviewMs = performance.now() - started
      await saving
      expect(controller.pending()).toEqual([])
    } else await opened.drain()
    const savePipelineSeconds=(performance.now()-pipelineStarted)/1000
    const pipelineSnapshotReads=requests.slice(pipelineRequestStart).filter(row=>String(row.path).endsWith('/snapshot')).length
    const freshSnapshot = await api.snapshot(scope.board), fresh = boardFromSnapshot(freshSnapshot)
    if (flowOnly) { expect(fresh.edges[flow.id]).toBeUndefined(); expect(fresh.nodes[node.id]).toBeDefined() }
    else if (!undo && !collaboration || redo) { expect(fresh.nodes[node.id]).toBeUndefined() }
    else {
      expect(fresh.nodes[node.id].model_object_id).toBe(node.model_object_id)
      if (mode === 'lane-undo-font') expect(fresh.nodes[node.id]).toMatchObject({ x: node.x + 35, label: { fontSize: 27 } })
      if (mode === 'lane-undo-collaborator') expect(fresh.nodes[node.id]).toMatchObject({ x: node.x + 120, label: { fontSize: 27 } })
      if (mode === 'node-collaborator-restores') expect(fresh.nodes[node.id].x).toBe(node.x + 90)
      if (mode === 'lane-undo-title') expect(fresh.nodes[node.id].label.text).toBe('Title after deletion Undo')
      expect(fresh.edges[flow.id]).toBeDefined()
    }
    expect(opened.recovery.hasPending()).toBe(false)
    expect(diffBoards(opened.baseline(), opened.store.doc.board)).toEqual([])
    row = { app: process.env.BPMN_QA_APP, count, mode, board: scope.board, operations,
      store_delete_undo_actions_verified: true, exact_original_deletion_replayed: true, removed_node_count: removedNodeIds.size, removed_flow_count: Object.keys(original.edges).length-Object.keys(deleted.edges).length, original_request_id: deleteRequest.client_request_id,
      undo_survives_reopen: undo && !redo, explicit_redo_retained: redo, collaborator_restoration_preserved: collaboration && !redo,
      inline_preview_state_ms: inlinePreviewMs, delete_preview_state_ms:deletePreviewMs, undo_preview_state_ms:undoPreviewMs, whole_save_pipeline_seconds:savePipelineSeconds, pipeline_snapshot_reads:pipelineSnapshotReads, pipeline_operation_requests:requests.slice(pipelineRequestStart).filter(item=>String(item.path).endsWith('/operations')).length, physical_chrome_verified: false,
      method: 'Actual production partition, recovery/receipt/flush-drain/semantic-edit helpers and public HTTP on isolated MCP-created lane/subprocess boards with separate human and creator accounts. No physical Chrome proof.' }
    Object.assign(attempt,row,{completed:true});row=attempt
  } finally {
    loseReply = false
    for (const controller of semanticControllers.splice(0)) controller.dispose()
    let snapshot = await api.snapshot(scope.board), board = boardFromSnapshot(snapshot)
    const current = board.nodes[node.id]
    if (current && current.label.text !== node.label.text) {
      const definition = snapshot.bpmnDefinitions!.find(item => item.id === scope.definition)!
      await send({ format: 'costruct.bpmn.normative-mutation-request.v1', board_id: scope.board, process_id: scope.process, client_request_id: crypto.randomUUID(), expected_board_revision: board.revision, expected_definition_revision: definition.revision, expected_graph_sha256: definition.normativeAuthority!.graphSha256!, operations: [{ kind: 'edit_element', semantic_node_key: String(node.payload.bpmn_semantic_key), node_type: 'bpmnLane', name: String(node.label.text || ''), subtype: '' }] })
    }
    clearUnsavedCanvasChanges(key)
    snapshot = await api.snapshot(scope.board); board = boardFromSnapshot(snapshot)
    const cleanup = open(snapshot), wanted = structuredClone(original)
    wanted.revision = board.revision
    for (const item of Object.values(wanted.nodes)) {
      const marker = board.nodes[item.id]?.payload.bpmn_draft_restored_from
      if (marker !== undefined) item.payload.bpmn_draft_restored_from = marker
    }
    for (const edge of Object.values(wanted.edges)) {
      const saved = board.edges[edge.id], marker = saved?.style.bpmn_draft_restored_from
      if (marker !== undefined) edge.style.bpmn_draft_restored_from = marker
      if (saved) { edge.source = { ...saved.source, ...edge.source }; edge.target = { ...saved.target, ...edge.target } }
    }
    const cleanupPartition = partitionGovernedBpmnOperations(board, wanted, snapshot, diffBoards(board, wanted))
    cleanup.store.actions.loadBoard(wanted)
    await cleanup.drain()
    const started = performance.now(), validation = await validateBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
    const validationSeconds = (performance.now() - started) / 1000
    expect(validation?.validated).toBe(true)
    const final = boardFromSnapshot(await api.snapshot(scope.board))
    expect(Object.keys(final.nodes).sort()).toEqual(Object.keys(original.nodes).sort())
    expect(Object.keys(final.edges).sort()).toEqual(Object.keys(original.edges).sort())
    for (const item of Object.values(original.nodes)) expect(final.nodes[item.id]).toMatchObject({ model_object_id: item.model_object_id, x: item.x, y: item.y, label: item.label })
    for (const edge of Object.values(original.edges)) {
      const { bpmn_draft_restored_from: _marker, ...style } = edge.style
      if (JSON.stringify(final.edges[edge.id].waypoints) !== JSON.stringify(edge.waypoints)) console.error('RESTORED_ROUTE_DIAGNOSTIC', JSON.stringify({ count, mode, beforeNode: board.nodes[node.id], wantedNode: wanted.nodes[node.id], edge, before: board.edges[edge.id], wanted: wanted.edges[edge.id], final: final.edges[edge.id], groups: cleanupPartition.mutationGroups }))
      expect(final.edges[edge.id]).toMatchObject({ model_object_id: edge.model_object_id, source_node_id: edge.source_node_id, target_node_id: edge.target_node_id, label: edge.label, style, waypoints: edge.waypoints })
    }
    clearUnsavedCanvasChanges(key)
    if (row) { row.original_user_content_restored = true; row.optional_validate_seconds = validationSeconds }
    writeFileSync(process.env.BPMN_QA_OUTPUT!, JSON.stringify(rows, null, 2))
  }
}, 180_000)
