import { api } from '../api'
import type { BpmnNormativeMutationRequest, BpmnNormativeMutationResult } from '../types'
import type { CanvasStore } from './engine/store'
import type { SaveBpmnElementOptions } from './bpmnElementEdit'
import { planPoolCreation } from './bpmnPoolCreation'

const pendingPools = new WeakMap<CanvasStore, { signature: string; finish: () => Promise<void> }>()

export async function saveBpmnPool(options: SaveBpmnElementOptions, processId: string, name: string, laneIds: string[]) {
  const { store, projectId, boardId } = options
  if (!options.canEdit) throw new Error('This board is read-only.')
  const signature = JSON.stringify([boardId, processId, name, [...laneIds].sort()])
  const pending = pendingPools.get(store)
  if (pending) {
    if (pending.signature !== signature) throw new Error('Retry the previous pool name and lane choices to finish its interrupted save.')
    return pending.finish()
  }
  const readOnly = () => new Set(Object.values(store.doc.board.nodes).filter(n => store.data.snapshot.access?.modelObjects?.[n.model_object_id || ''] === 'view').map(n => n.id))
  const process = store.doc.board.nodes[processId]
  if (!process) throw new Error('The process no longer exists.')
  const definition = store.data.snapshot.bpmnDefinitions?.find(d => d.processModelObjectId === process.model_object_id)
  if (!definition?.normativeAuthority?.graphSha256) {
    store.actions.createPoolFromLanes(planPoolCreation(store.doc.board, processId, name, laneIds, readOnly()))
    return
  }
  await options.flushCurrentBoard()
  const plan = planPoolCreation(store.doc.board, processId, name, laneIds, readOnly(), `Pool_${crypto.randomUUID().replaceAll('-', '')}`, true)
  const latest = store.data.snapshot.bpmnDefinitions?.find(d => d.id === definition.id) || definition
  const key = (id: string) => String(store.doc.board.nodes[id]?.payload.bpmn_semantic_key || id)
  const request: BpmnNormativeMutationRequest = {
    format: 'costruct.bpmn.normative-mutation-request.v1', board_id: boardId, process_id: processId,
    client_request_id: crypto.randomUUID(), expected_board_revision: options.getBoardRevision(),
    expected_definition_revision: latest.revision, expected_graph_sha256: latest.normativeAuthority!.graphSha256!,
    version_label: 'Create pool from lanes',
    operations: [{ kind: 'create_pool_from_lanes', name, pool_key: plan.pool.id, semantic_lane_keys: plan.laneIds.map(key),
      shapes: [plan.pool, ...Object.values(plan.nodes)].map(n => ({ semantic_node_key: key(n.id!), x: n.x!, y: n.y!, width: n.width!, height: n.height! })),
    }],
  }
  let result: BpmnNormativeMutationResult | undefined
  let historyRecorded = false
  const finish = async () => {
    try { result ||= await api.applyBpmnNormativeOperations(projectId, definition.id, request) }
    catch (error) {
      const status = (error as { status?: number }).status
      if (status && status >= 400 && status < 500) pendingPools.delete(store)
      throw error
    }
    await store.actions.preserveHistoryDuring(options.reloadCurrentBoard)
    if (latest.validatedVersionId && !historyRecorded) {
      let expectedHistoryGraph = result.result_graph_sha256
      let restoreAttempt: { versionId: string; request: BpmnNormativeMutationRequest; result?: BpmnNormativeMutationResult } | undefined
      const restore = async (versionId: string) => {
        if (!restoreAttempt) {
          await options.flushCurrentBoard()
          const current = store.data.snapshot.bpmnDefinitions?.find(d => d.id === definition.id)
          if (!current?.normativeAuthority?.graphSha256 || current.normativeAuthority.graphSha256 !== expectedHistoryGraph) {
            throw new Error('The process changed since this pool operation. Reload and review those changes before restoring it.')
          }
          restoreAttempt = { versionId, request: {
            format: 'costruct.bpmn.normative-mutation-request.v1', board_id: boardId, process_id: processId,
            client_request_id: crypto.randomUUID(), expected_board_revision: options.getBoardRevision(),
            expected_definition_revision: current.revision, expected_graph_sha256: current.normativeAuthority.graphSha256,
            version_label: 'Pool history', operations: [{ kind: 'restore_definition_version', version_id: versionId }],
          } }
        }
        if (restoreAttempt.versionId !== versionId) throw new Error('Finish the interrupted history operation first.')
        try { restoreAttempt.result ||= await api.applyBpmnNormativeOperations(projectId, definition.id, restoreAttempt.request) }
        catch (error) {
          const status = (error as { status?: number }).status
          if (status && status >= 400 && status < 500) restoreAttempt = undefined
          throw error
        }
        await options.reloadCurrentBoard()
        await options.afterCanonicalSave()
        expectedHistoryGraph = restoreAttempt.result.result_graph_sha256
        restoreAttempt = undefined
      }
      store.actions.recordCanonicalHistory(() => restore(latest.validatedVersionId!), () => restore(result!.current_version_id))
      historyRecorded = true
    }
    await options.afterCanonicalSave()
    const pool = Object.values(store.doc.board.nodes).find(n => n.payload.bpmn_semantic_key === plan.pool.id)
    if (pool) store.actions.setSelection([pool.id])
    pendingPools.delete(store)
  }
  // Keep the exact request identity through uncertain network responses and
  // reload failures so retrying cannot create a duplicate participant.
  pendingPools.set(store, { signature, finish })
  await finish()
}
