import { api } from '../api'
import type { QueryClient } from '@tanstack/react-query'
import type { BpmnNormativeMutationRequest, BpmnNormativeMutationResult, ID } from '../types'
import type { BpmnCanvasMutationGroup } from './bpmnRouteSync'
import type { CanvasStore } from './engine/store'

export function registerLaneDeleteHistory(
  store: CanvasStore,
  group: BpmnCanvasMutationGroup,
  deletion: BpmnNormativeMutationResult,
  deletedVersionId: ID,
  queryClient: QueryClient,
  getBoardRevision: () => number,
  flushCurrentBoard: () => Promise<void>,
  reloadCurrentBoard: () => Promise<void>,
) {
  if (!group.historyDeletion) throw new Error('The BPMN lane deletion has no matching canvas history.')
  let expectedHistoryGraph = deletion.result_graph_sha256
  let restoreAttempt: { versionId: ID; request: BpmnNormativeMutationRequest; result?: BpmnNormativeMutationResult } | undefined
  const restore = async (versionId: ID) => {
    if (!restoreAttempt) {
      await flushCurrentBoard()
      const current = store.data.snapshot.bpmnDefinitions?.find((definition) => definition.id === group.definitionId)
      if (!current?.normativeAuthority?.graphSha256 || current.normativeAuthority.graphSha256 !== expectedHistoryGraph) {
        throw new Error('This BPMN process changed after the lane deletion. Reload it before using Undo or Redo.')
      }
      restoreAttempt = { versionId, request: {
        format: 'costruct.bpmn.normative-mutation-request.v1',
        board_id: group.boardId,
        process_id: group.processId,
        client_request_id: crypto.randomUUID(),
        expected_board_revision: getBoardRevision(),
        expected_definition_revision: current.revision,
        expected_graph_sha256: current.normativeAuthority.graphSha256,
        version_label: 'BPMN lane history',
        operations: [{ kind: 'restore_definition_version', version_id: versionId }],
      } }
    }
    if (restoreAttempt.versionId !== versionId) throw new Error('Finish the interrupted BPMN history operation first.')
    try {
      restoreAttempt.result ||= await api.applyBpmnNormativeOperations(group.projectId, group.definitionId, restoreAttempt.request)
    } catch (error) {
      const status = (error as { status?: number }).status
      if (status && status >= 400 && status < 500) restoreAttempt = undefined
      throw error
    }
    const result = restoreAttempt.result
    await reloadCurrentBoard()
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['model-objects', group.projectId] }),
      queryClient.invalidateQueries({ queryKey: ['project-versions', group.projectId] }),
    ])
    expectedHistoryGraph = result.result_graph_sha256
    restoreAttempt = undefined
  }
  const replaced = store.actions.replaceDeletionHistory(
    group.historyDeletion.nodeIds[0],
    () => restore(deletedVersionId),
    () => restore(deletion.current_version_id),
  )
  if (!replaced) throw new Error('The BPMN lane deletion was saved, but its Undo history could not be registered. Reload the board before making another change.')
}
