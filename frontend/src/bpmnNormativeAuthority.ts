import { request } from './api'

export interface BpmnNormativeAuthorityRevision {
  definition_revision: number
  board_revision: number
  graph_sha256: string
}

export function readBpmnNormativeAuthority(
  projectId: string,
  definitionId: string,
  boardId: string,
  processId: string,
) {
  const search = new URLSearchParams({
    board_id: boardId,
    process_id: processId,
    limit: '1',
  })
  return request<BpmnNormativeAuthorityRevision>(
    `/projects/${projectId}/bpmn/definitions/${definitionId}/normative/authority?${search}`,
  )
}

const transientNormativeConflicts = new Set([
  'stale_board_revision', 'stale_revision', 'bpmn_definition_revision_conflict',
  'bpmn_normative_graph_conflict', 'bpmn_authority_cursor_stale',
  'bpmn_normative_authority_snapshot_conflict',
])

export function isTransientNormativeConflict(error: unknown): boolean {
  const value = error as { status?: number; body?: { detail?: { code?: string } } }
  return value?.status === 409 && transientNormativeConflicts.has(String(value.body?.detail?.code || ''))
}
