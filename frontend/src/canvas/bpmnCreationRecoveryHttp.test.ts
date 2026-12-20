/** Opt-in isolated live QA; ordinary test runs never contact a server. */
import { afterEach, expect, it, vi } from 'vitest'
import { writeFileSync } from 'node:fs'
import { api, setAccessToken } from '../api'
import { bpmnDraftStates, readBpmnDraft, validateBpmnDraft } from '../bpmnDrafts'
import type { BpmnNormativeMutationRequest, CanvasEdge } from '../types'
import { makeBpmnNode } from './bpmn'
import { boardFromSnapshot } from './engine/store'
import { diffBoards } from './engine/diff'
import { buildBpmnRouteMutationRequest, partitionGovernedBpmnOperations } from './bpmnRouteSync'
import { createBpmnCreationRecovery, rebaseRecoveredBpmnCreation } from './bpmnCreationRecovery'
import { restoreUnsavedCanvasChanges, clearUnsavedCanvasChanges } from './unsavedCanvasChanges'

const enabled = Boolean(process.env.BPMN_QA_BASE && process.env.BPMN_QA_TOKEN && process.env.BPMN_QA_CREATOR_TOKEN && process.env.BPMN_QA_FIXTURES)
const fixtures = enabled ? JSON.parse(process.env.BPMN_QA_FIXTURES!) : []
const rows: Array<Record<string, unknown>> = []
afterEach(() => { vi.restoreAllMocks(); setAccessToken(''); bpmnDraftStates.set({}); localStorage.clear() })
for (const count of [10, 100, 500]) for (const mode of ['offline-before-send', 'lost-reply-with-collaborator', 'lost-reply-undo']) {
  it.skipIf(!enabled)(`recovers ${mode} creation on the ${count}-task agent board`, async () => {
    const scope = fixtures.find((value: { count: number }) => value.count === count)
    const base = process.env.BPMN_QA_BASE!
    const nativeFetch = globalThis.fetch.bind(globalThis)
    let offline = false, loseReply = false
    const samples: Array<Record<string, unknown>> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      if (offline) throw new TypeError('Simulated offline before creation reached the server')
      const url = String(input).startsWith('/api/v1') ? base + String(input).slice('/api/v1'.length) : String(input)
      const started = performance.now()
      const response = await nativeFetch(url, init)
      await response.clone().arrayBuffer()
      if (url.endsWith('/operations')) samples.push({ status: response.status, seconds: (performance.now() - started) / 1000, actor: 'human' })
      if (loseReply && url.endsWith('/drafts/operations')) { loseReply = false; throw new TypeError('Simulated lost reply after creation committed') }
      return response
    })
    setAccessToken(process.env.BPMN_QA_TOKEN!)
    expect((await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)).requires_validation).toBe(false)
    const snapshot = await api.snapshot(scope.board)
    const baseline = boardFromSnapshot(snapshot)
    const original = Object.values(baseline.nodes).find(node => node.payload.bpmn_semantic_key === (count === 500 ? 'Extra_0' : 'Task_0'))!
    const id = crypto.randomUUID(), edgeId = crypto.randomUUID()
    const current = structuredClone(baseline)
    current.nodes[id] = makeBpmnNode({ id, boardId: scope.board, kind: 'bpmnTask', label: 'Recovery QA task', x: original.x + 40, y: original.y + 200, parentId: original.parent_node_id || scope.process, processId: scope.process, layerIndex: original.layer_index, sortOrder: Math.max(...Object.values(current.nodes).map(node => node.sort_order)) + 1 })
    current.edges[edgeId] = { id: edgeId, board_id: scope.board, source_node_id: original.id, target_node_id: id,
      source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'smoothstep',
      style: { bpmnFlow: true, bpmnFlowKind: 'sequence' }, label: 'Recovery QA flow', directed: true, rewirable: true, sort_order: current.nodes[id].sort_order + 1, revision: 0 } as CanvasEdge
    current.order.push(id, edgeId)
    const partition = partitionGovernedBpmnOperations(baseline, current, snapshot, diffBoards(baseline, current))
    expect(partition.genericOperations).toEqual([])
    expect(partition.mutationGroups).toHaveLength(1)
    const group = partition.mutationGroups[0]
    expect(group.mode).toBe('create')
    expect(group.operations.map(op => op.kind)).toEqual(['create_node', 'create_flow'])
    const key = `qa-v96:${process.env.BPMN_QA_APP}:${process.env.BPMN_QA_HUMAN}:${scope.board}:unsaved`
    const recovery = createBpmnCreationRecovery(key, scope.project, scope.board)
    const started = performance.now()
    recovery.prepare({ projectId: scope.project, definitionId: scope.definition,
      request: buildBpmnRouteMutationRequest(group, crypto.randomUUID()), nodes: [structuredClone(current.nodes[id])], edges: [structuredClone(current.edges[edgeId])] }, baseline, current)
    const prepareMs = performance.now() - started
    const request = recovery.pending()!.request
    const send = (payload: BpmnNormativeMutationRequest) => api.applyBpmnNormativeOperations(scope.project, scope.definition, payload, { draft: true })
    let cleaned = false
    try {
      offline = mode === 'offline-before-send'; loseReply = mode !== 'offline-before-send'
      await expect(send(request)).rejects.toBeInstanceOf(TypeError)
      offline = false
      if (mode === 'lost-reply-undo') { delete current.nodes[id]; delete current.edges[edgeId] }
      else current.nodes[id].label.fontSize = 27 // A later local edit while the request was uncertain.
      recovery.preserve(baseline, current)
      let collaboratorX: number | undefined
      if (mode === 'lost-reply-with-collaborator') {
        const saved = await api.snapshot(scope.board)
        const created = saved.nodes.find(node => node.id === id)!
        const definition = saved.bpmnDefinitions!.find(value => value.id === scope.definition)!
        collaboratorX = created.x + 90
        const ownerRequest: BpmnNormativeMutationRequest = { ...request, client_request_id: crypto.randomUUID(), expected_board_revision: saved.board.revision,
          expected_definition_revision: definition.revision, expected_graph_sha256: definition.normativeAuthority!.graphSha256!, operations: [{ kind: 'move_di_shape', semantic_node_key: String(created.payload.bpmn_semantic_key), x: collaboratorX, y: created.y + 40, width: created.width, height: created.height, target_lane_key: null }] }
        const status = await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
        const began = performance.now()
        const response = await nativeFetch(`${base}/projects/${scope.project}/bpmn/definitions/${scope.definition}/drafts/operations`, {
          method: 'POST', headers: { Authorization: `Bearer ${process.env.BPMN_QA_CREATOR_TOKEN!}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ base_id: status.base_id, board_id: scope.board, process_id: scope.process, client_request_id: ownerRequest.client_request_id, expected_board_revision: saved.board.revision, operations: ownerRequest.operations }),
        })
        const ownerResult = await response.json()
        samples.push({ status: response.status, seconds: (performance.now() - began) / 1000, actor: 'creator-collaborator' })
        expect(response.status, JSON.stringify(ownerResult)).toBe(200)
      }
      // Reopen like the Workspace, restore visible edits, then replay before
      // repartitioning any creations or newer edits into another request.
      const reopenSnapshot = await api.snapshot(scope.board)
      const reopenBaseline = boardFromSnapshot(reopenSnapshot)
      const reopened = createBpmnCreationRecovery(key, scope.project, scope.board)
      const restored = restoreUnsavedCanvasChanges(key, reopenBaseline)!
      expect(reopened.pending()!.request).toEqual(request)
      const receipt = await send(reopened.pending()!.request)
      const fresh = boardFromSnapshot(await api.snapshot(scope.board))
      const recovered = rebaseRecoveredBpmnCreation(fresh, reopenBaseline, restored, reopened.pending()!, receipt)
      if (mode === 'lost-reply-undo') {
        expect(recovered.nodes[id]).toBeUndefined()
        expect(recovered.edges[edgeId]).toBeUndefined()
      } else {
        expect(recovered.nodes[id].label.fontSize).toBe(27)
        expect(recovered.nodes[id].model_object_id).toBe(fresh.nodes[id].model_object_id)
        expect(recovered.nodes[id].payload.bpmn_semantic_key).toBe(fresh.nodes[id].payload.bpmn_semantic_key)
        expect(recovered.edges[edgeId].model_object_id).toBe(fresh.edges[edgeId].model_object_id)
        if (collaboratorX !== undefined) expect(recovered.nodes[id].x).toBe(collaboratorX)
      }
      expect(Object.keys(fresh.nodes)).toHaveLength(Object.keys(baseline.nodes).length + 1)
      expect(Object.keys(fresh.edges)).toHaveLength(Object.keys(baseline.edges).length + 1)
      const draft = await readBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
      expect(draft.pending_edit_count).toBe(mode === 'lost-reply-with-collaborator' ? 2 : 1)
      reopened.complete(fresh, recovered)
      expect(createBpmnCreationRecovery(key, scope.project, scope.board).hasPending()).toBe(false)
      if (mode === 'lost-reply-undo') {
        const afterReplay = await api.snapshot(scope.board)
        const removal = partitionGovernedBpmnOperations(fresh, recovered, afterReplay, diffBoards(fresh, recovered))
        expect(removal.genericOperations).toEqual([])
        expect(removal.mutationGroups).toHaveLength(1)
        await send(buildBpmnRouteMutationRequest(removal.mutationGroups[0], crypto.randomUUID()))
        expect((await api.snapshot(scope.board)).nodes.find(node => node.id === id)).toBeUndefined()
      } else {
        // Persist the later formatting through the ordinary canvas save path.
        await api.boardOperations(scope.board, { baseRevision: fresh.revision, clientRequestId: crypto.randomUUID(), operations: diffBoards(fresh, recovered) })
        expect((await api.snapshot(scope.board)).nodes.find(node => node.id === id)!.label.fontSize).toBe(27)
      }
      rows.push({ count, mode, app: process.env.BPMN_QA_APP, board: scope.board, creation_prepare_ms: prepareMs, operations: samples,
        exact_request_replayed: true, no_duplicate_node_or_flow: true, later_formatting_saved: mode !== 'lost-reply-undo', local_undo_survives_reopen: mode === 'lost-reply-undo', collaborator_move_preserved: collaboratorX !== undefined,
        physical_chrome_verified: false, method: 'Actual creation partition and recovery helpers with public HTTP on MCP-created isolated board, distinct human, and creator collaborator. jsdom; no physical Chrome proof.' })
    } finally {
      offline = false; loseReply = false
      const latest = await api.snapshot(scope.board)
      const board = boardFromSnapshot(latest)
      if (board.nodes[id]) {
        const removal = structuredClone(board); delete removal.nodes[id]; delete removal.edges[edgeId]
        const groups = partitionGovernedBpmnOperations(board, removal, latest, diffBoards(board, removal)).mutationGroups
        expect(groups).toHaveLength(1)
        await send(buildBpmnRouteMutationRequest(groups[0], crypto.randomUUID()))
      }
      const began = performance.now()
      const validated = await validateBpmnDraft(scope.project, scope.definition, scope.board, scope.process)
      const validationSeconds = (performance.now() - began) / 1000
      expect(validated?.validated).toBe(true)
      const final = boardFromSnapshot(await api.snapshot(scope.board))
      expect(Object.keys(final.nodes).sort()).toEqual(Object.keys(baseline.nodes).sort())
      expect(Object.keys(final.edges).sort()).toEqual(Object.keys(baseline.edges).sort())
      for (const node of Object.values(baseline.nodes)) {
        // Container bounds can be derived again during materialization; user
        // node positions, names and object identities must remain unchanged.
        expect(final.nodes[node.id]).toMatchObject({ model_object_id: node.model_object_id, x: node.x, y: node.y, label: node.label })
      }
      for (const edge of Object.values(baseline.edges)) expect(final.edges[edge.id]).toMatchObject({
        model_object_id: edge.model_object_id, source_node_id: edge.source_node_id, target_node_id: edge.target_node_id, label: edge.label, waypoints: edge.waypoints,
      })
      clearUnsavedCanvasChanges(key)
      cleaned = true
      const row = rows.find(value => value.count === count && value.mode === mode)
      if (row) { row.original_fixture_restored = true; row.optional_validate_seconds = validationSeconds }
      writeFileSync(process.env.BPMN_QA_OUTPUT!, JSON.stringify(rows, null, 2))
    }
    expect(cleaned).toBe(true)
  }, 60_000)
}
