/** Opt-in isolated HTTP QA. These store/API tests do not prove Chrome paint. */
import { afterEach, expect, it, vi } from 'vitest'
import { writeFileSync } from 'node:fs'
import { api, setAccessToken } from '../api'
import { bpmnDraftStates, readBpmnDraft, validateBpmnDraft } from '../bpmnDrafts'
import type { BoardDocument, BoardSnapshot, BpmnNormativeMutationRequest, CanvasEdge } from '../types'
import { boardFromSnapshot, createCanvasStore } from './engine/store'
import { diffBoards } from './engine/diff'
import { buildBpmnRouteMutationRequest, partitionGovernedBpmnOperations } from './bpmnRouteSync'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas } from './bpmnCreationRecovery'
import { captureBpmnRecoveryChanges } from './bpmnRecoveryPatches'
import { applyBpmnCanvasReceipt } from './bpmnCanvasReceipt'
import { restoreUnsavedCanvasChanges, clearUnsavedCanvasChanges } from './unsavedCanvasChanges'

const enabled = Boolean(process.env.BPMN_QA_BASE && process.env.BPMN_QA_TOKEN && process.env.BPMN_QA_CREATOR_TOKEN && process.env.BPMN_QA_FIXTURES)
const scopes = enabled ? JSON.parse(process.env.BPMN_QA_FIXTURES!) : []
const rows: Array<Record<string, unknown>> = []
const modes = ['normal-mixed-receipt', 'move-collaborator', 'route-collaborator', 'label-collaborator', 'rewire-collaborator', 'move-undo', 'route-undo', 'aggregate-collaborator']
afterEach(() => { vi.restoreAllMocks(); setAccessToken(''); bpmnDraftStates.set({}); localStorage.clear() })
for (const count of [10, 100, 500]) for (const mode of modes) it.skipIf(!enabled)(`${mode} on the ${count}-task agent board`, async () => {
  const scope = scopes.find((value: { count: number }) => value.count === count)
  const base = process.env.BPMN_QA_BASE!, nativeFetch = globalThis.fetch.bind(globalThis)
  const samples: Array<Record<string, unknown>> = []
  let loseReply = false
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input).startsWith('/api/v1') ? base + String(input).slice('/api/v1'.length) : String(input)
    const started = performance.now(), response = await nativeFetch(url, init)
    await response.clone().arrayBuffer()
    if (url.endsWith('/operations')) samples.push({ seconds: (performance.now() - started) / 1000, status: response.status, actor: 'human' })
    if (loseReply && url.endsWith('/drafts/operations')) { loseReply = false; throw new TypeError('Simulated lost reply after the native edit committed') }
    return response
  })
  setAccessToken(process.env.BPMN_QA_TOKEN!)
  expect((await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)).requires_validation).toBe(false)
  const originalSnapshot = await api.snapshot(scope.board), original = boardFromSnapshot(originalSnapshot)
  const node = Object.values(original.nodes).find(item => item.payload.bpmn_semantic_key === (count === 500 ? 'Extra_0' : 'Task_0'))!
  const flow = Object.values(original.edges).find(item => item.source_node_id === node.id && item.style.bpmnFlowKind === 'sequence')
    || Object.values(original.edges).find(item => item.target_node_id === node.id && item.style.bpmnFlowKind === 'sequence')!
  expect(node).toBeDefined(); expect(flow).toBeDefined()
  const alternative = Object.values(original.nodes).find(item => item.node_type === 'bpmnTask' && item.id !== flow.source_node_id && item.id !== flow.target_node_id)!
  const kind = mode.startsWith('normal') ? 'move' : mode.split('-')[0]
  const sent = structuredClone(original)
  const undo = mode.endsWith('undo'), normal = mode === 'normal-mixed-receipt'
  if (kind === 'move') { sent.nodes[node.id].x += 40; if (!undo) sent.nodes[node.id].label.fontSize = 27 }
  if (kind === 'route') { sent.edges[flow.id].waypoints = [{ x: node.x + 200, y: node.y + 150 }]; sent.edges[flow.id].style.manualRoute = true }
  if (kind === 'label') sent.edges[flow.id].label = 'Human label before missing reply'
  if (kind === 'rewire') { sent.edges[flow.id].target_node_id = alternative.id; sent.edges[flow.id].target = { port: 'left', offset: .5 } }
  if (kind === 'aggregate') {
    for (const item of Object.values(sent.nodes)) { item.x += 30; item.y += 20 }
    for (const edge of Object.values(sent.edges)) {
      edge.waypoints = edge.waypoints.map(point => ({ x: point.x + 30, y: point.y + 20 }))
      for (const endpoint of [edge.source, edge.target]) { if (endpoint.x !== undefined) endpoint.x += 30; if (endpoint.y !== undefined) endpoint.y += 20 }
    }
    sent.nodes[scope.process].style.fill = '#bbeeff'
  }
  if (['route', 'label', 'rewire'].includes(kind) && !undo) sent.edges[flow.id].style.stroke = '#bbaadd'
  const partition = partitionGovernedBpmnOperations(original, sent, originalSnapshot, diffBoards(original, sent))
  expect(partition.mutationGroups).toHaveLength(1)
  const request = buildBpmnRouteMutationRequest(partition.mutationGroups[0], crypto.randomUUID())
  const key = `qa-v97:${process.env.BPMN_QA_APP}:${process.env.BPMN_QA_HUMAN}:${scope.board}:unsaved`
  const recovery = createBpmnCanvasRecovery(key, scope.project, scope.board)
  const send = (payload: BpmnNormativeMutationRequest) => api.applyBpmnNormativeOperations(scope.project, scope.definition, payload, { draft: true })
  const envelope = (snapshot: BoardSnapshot, operations: BpmnNormativeMutationRequest['operations']): BpmnNormativeMutationRequest => {
    const definition = snapshot.bpmnDefinitions!.find(item => item.id === scope.definition)!
    return { format: 'costruct.bpmn.normative-mutation-request.v1', board_id: scope.board, process_id: scope.process, client_request_id: crypto.randomUUID(), expected_board_revision: snapshot.board.revision, expected_definition_revision: definition.revision, expected_graph_sha256: definition.normativeAuthority!.graphSha256!, operations }
  }
  const routeOperation = (edge: CanvasEdge, rewire = false): BpmnNormativeMutationRequest['operations'][number] => ({
    kind: rewire ? 'rewire_flow' : 'set_di_edge_route', semantic_edge_key: String(edge.style.bpmn_semantic_key),
    ...(rewire ? { source_node_key: String(original.nodes[edge.source_node_id!].payload.bpmn_semantic_key), target_node_key: String(original.nodes[edge.target_node_id!].payload.bpmn_semantic_key) } : {}),
    source_side: edge.source.port || 'right', source_offset: edge.source.offset ?? .5,
    target_side: edge.target.port || 'left', target_offset: edge.target.offset ?? .5,
    waypoints: edge.style.manualRoute === true ? edge.waypoints : [],
  } as BpmnNormativeMutationRequest['operations'][number])
  let normalSaveSeconds: number | undefined, row: Record<string, unknown> | undefined
  const started = performance.now()
  recovery.prepare({ projectId: scope.project, definitionId: scope.definition, request, mode: 'change', changes: captureBpmnRecoveryChanges(original, sent, request), nodes: [], edges: [] }, original, sent)
  try {
    if (normal) {
      const baseline = structuredClone(original), captured = structuredClone(sent), store = createCanvasStore(structuredClone(sent), originalSnapshot)
      const result = await send(recovery.pending()!.request)
      expect(applyBpmnCanvasReceipt(store, baseline, captured, recovery.pending()!, result)).toBe(true)
      recovery.complete(baseline, store.doc.board)
      expect(store.doc.board.nodes[node.id].label.fontSize).toBe(27)
      const appearance = diffBoards(baseline, captured)
      expect(appearance).toHaveLength(1)
      expect(Object.keys(appearance[0].data!)).toEqual(['label'])
      await api.boardOperations(scope.board, { baseRevision: baseline.revision, clientRequestId: crypto.randomUUID(), operations: appearance })
      normalSaveSeconds = (performance.now() - started) / 1000
    } else {
      loseReply = true
      await expect(send(recovery.pending()!.request)).rejects.toBeInstanceOf(TypeError)
      const local = undo ? structuredClone(original) : sent
      recovery.preserve(original, local)
      if (!undo) {
        const snapshot = await api.snapshot(scope.board), board = boardFromSnapshot(snapshot)
        let operations: BpmnNormativeMutationRequest['operations']
        if (kind === 'move') {
          const item = board.nodes[node.id]
          operations = [{ kind: 'move_di_shape', semantic_node_key: String(item.payload.bpmn_semantic_key), x: item.x + 75, y: item.y + 25, width: item.width, height: item.height, target_lane_key: item.payload.bpmn_lane_id ? String(board.nodes[String(item.payload.bpmn_lane_id)].payload.bpmn_semantic_key) : null }]
        } else if (kind === 'aggregate') operations = [{ kind: 'translate_di_aggregate', semantic_root_key: String(board.nodes[scope.process].payload.bpmn_semantic_key), dx: -5, dy: 11 }]
        else if (kind === 'label') operations = [{ kind: 'edit_flow_label', semantic_edge_key: String(flow.style.bpmn_semantic_key), name: 'Creator newer label' }]
        else {
          const latest = structuredClone(board.edges[flow.id])
          if (kind === 'rewire') latest.target_node_id = flow.target_node_id
          else { latest.waypoints = [{ x: node.x + 300, y: node.y + 250 }]; latest.style.manualRoute = true }
          operations = [routeOperation(latest, kind === 'rewire')]
        }
        const status = await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
        const began = performance.now(), response = await nativeFetch(`${base}/projects/${scope.project}/bpmn/definitions/${scope.definition}/drafts/operations`, {
          method: 'POST', headers: { Authorization: `Bearer ${process.env.BPMN_QA_CREATOR_TOKEN!}`, 'Content-Type': 'application/json' },
          body: JSON.stringify({ base_id: status.base_id, board_id: scope.board, process_id: scope.process, client_request_id: crypto.randomUUID(), expected_board_revision: snapshot.board.revision, operations }),
        })
        const value = await response.json()
        samples.push({ status: response.status, seconds: (performance.now() - began) / 1000, actor: 'creator-collaborator' })
        expect(response.status, JSON.stringify(value)).toBe(200)
      }
      const snapshot = await api.snapshot(scope.board), baseline = boardFromSnapshot(snapshot)
      const restored = restoreUnsavedCanvasChanges(key, baseline)!
      const reopened = createBpmnCanvasRecovery(key, scope.project, scope.board)
      expect(reopened.pending()!.request).toEqual(request)
      const result = await send(reopened.pending()!.request)
      const freshSnapshot = await api.snapshot(scope.board), fresh = boardFromSnapshot(freshSnapshot)
      const recovered = rebaseRecoveredBpmnCanvas(fresh, baseline, restored, reopened.pending()!, result)
      if (undo) {
        if (kind === 'move') expect(recovered.nodes[node.id].x).toBe(node.x)
        else { expect(recovered.edges[flow.id].waypoints).toEqual(flow.waypoints); expect(recovered.edges[flow.id].style.manualRoute).toBe(flow.style.manualRoute) }
      } else {
        for (const item of Object.values(fresh.nodes)) expect(recovered.nodes[item.id]).toMatchObject({ x: item.x, y: item.y })
        expect(recovered.edges[flow.id]).toMatchObject({ waypoints: fresh.edges[flow.id].waypoints, source_node_id: fresh.edges[flow.id].source_node_id, target_node_id: fresh.edges[flow.id].target_node_id, label: fresh.edges[flow.id].label })
        if (kind === 'move') expect(recovered.nodes[node.id].label.fontSize).toBe(27)
        if (kind === 'aggregate') expect(recovered.nodes[scope.process].style.fill).toBe('#bbeeff')
        if (['route', 'label', 'rewire'].includes(kind)) expect(recovered.edges[flow.id].style.stroke).toBe('#bbaadd')
      }
      expect((await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)).pending_edit_count).toBe(undo ? 1 : 2)
      reopened.complete(fresh, recovered)
      const remaining = partitionGovernedBpmnOperations(fresh, recovered, freshSnapshot, diffBoards(fresh, recovered))
      if (!undo) expect(remaining.mutationGroups, JSON.stringify({ groups: remaining.mutationGroups.map(group => group.operations), differences: diffBoards(fresh, recovered) })).toHaveLength(0)
      for (const group of remaining.mutationGroups) await send(buildBpmnRouteMutationRequest(group, crypto.randomUUID()))
      if (remaining.genericOperations.length) {
        const saved = await api.snapshot(scope.board)
        await api.boardOperations(scope.board, { baseRevision: saved.board.revision, clientRequestId: crypto.randomUUID(), operations: remaining.genericOperations })
      }
    }
    row = { app: process.env.BPMN_QA_APP, count, mode, board: scope.board, operations: samples, normal_combined_save_seconds: normalSaveSeconds,
      exact_request_replay_verified: !normal, collaborator_change_preserved: !normal && !undo, local_undo_survives_reopen: undo,
      physical_chrome_verified: false, method: 'Actual partition, request storage/replay, receipt/rebase helpers and public HTTP, MCP-created isolated board, distinct human and creator collaborator. No physical Chrome proof.' }
    rows.push(row)
  } finally {
    loseReply = false
    // Restore original user content through typed operations, keeping all
    // request failures and timings. No database reset or history deletion.
    let snapshot = await api.snapshot(scope.board), board = boardFromSnapshot(snapshot)
    if (kind === 'aggregate') {
      const dx = original.nodes[scope.process].x - board.nodes[scope.process].x, dy = original.nodes[scope.process].y - board.nodes[scope.process].y
      if (dx || dy) await send(envelope(snapshot, [{ kind: 'translate_di_aggregate', semantic_root_key: String(original.nodes[scope.process].payload.bpmn_semantic_key), dx, dy }]))
    } else if (kind === 'move' && (board.nodes[node.id].x !== node.x || board.nodes[node.id].y !== node.y)) {
      await send(envelope(snapshot, [{ kind: 'move_di_shape', semantic_node_key: String(node.payload.bpmn_semantic_key), x: node.x, y: node.y, width: node.width, height: node.height, target_lane_key: node.payload.bpmn_lane_id ? String(original.nodes[String(node.payload.bpmn_lane_id)].payload.bpmn_semantic_key) : null }]))
    }
    snapshot = await api.snapshot(scope.board); board = boardFromSnapshot(snapshot)
    const changedFlow = board.edges[flow.id]
    if (changedFlow.source_node_id !== flow.source_node_id || changedFlow.target_node_id !== flow.target_node_id) await send(envelope(snapshot, [routeOperation(flow, true)]))
    snapshot = await api.snapshot(scope.board); board = boardFromSnapshot(snapshot)
    for (const old of Object.values(original.edges)) {
      const current = board.edges[old.id]
      if (JSON.stringify([current.source, current.target, current.waypoints, current.style.manualRoute]) !== JSON.stringify([old.source, old.target, old.waypoints, old.style.manualRoute])) {
        await send(envelope(snapshot, [routeOperation(old)]))
      }
    }
    snapshot = await api.snapshot(scope.board); board = boardFromSnapshot(snapshot)
    if (board.edges[flow.id].label !== flow.label) await send(envelope(snapshot, [{ kind: 'edit_flow_label', semantic_edge_key: String(flow.style.bpmn_semantic_key), name: flow.label }]))
    snapshot = await api.snapshot(scope.board); board = boardFromSnapshot(snapshot)
    const presentation = diffBoards(board, original).flatMap(operation => {
      const data = Object.fromEntries(Object.entries(operation.data || {}).filter(([field]) => field === 'style' || field === 'label'))
      return Object.keys(data).length ? [{ ...operation, data }] : []
    })
    if (presentation.length) await api.boardOperations(scope.board, { baseRevision: board.revision, clientRequestId: crypto.randomUUID(), operations: presentation })
    const began = performance.now(), validated = await validateBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
    const validationSeconds = (performance.now() - began) / 1000
    expect(validated?.validated).toBe(true)
    const final = boardFromSnapshot(await api.snapshot(scope.board))
    expect(Object.keys(final.nodes).sort()).toEqual(Object.keys(original.nodes).sort())
    expect(Object.keys(final.edges).sort()).toEqual(Object.keys(original.edges).sort())
    for (const item of Object.values(original.nodes)) expect(final.nodes[item.id]).toMatchObject({ model_object_id: item.model_object_id, x: item.x, y: item.y, label: item.label, style: item.style })
    for (const edge of Object.values(original.edges)) expect(final.edges[edge.id]).toMatchObject({ model_object_id: edge.model_object_id, source_node_id: edge.source_node_id, target_node_id: edge.target_node_id, label: edge.label, waypoints: edge.waypoints, style: edge.style })
    clearUnsavedCanvasChanges(key)
    if (row) { row.original_fixture_restored = true; row.optional_validate_seconds = validationSeconds }
    writeFileSync(process.env.BPMN_QA_OUTPUT!, JSON.stringify(rows, null, 2))
  }
}, 90_000)
