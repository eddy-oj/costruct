import { api } from './api'

const BUILD_ENV = (import.meta as ImportMeta & { env?: Record<string, string> }).env
const PAINT_SNAPSHOT_ENABLED = BUILD_ENV?.VITE_PAINT_SNAPSHOT_ENABLED !== 'false'
const PAINT_SNAPSHOT_PROJECT_IDS = new Set(
  (BUILD_ENV?.VITE_PAINT_SNAPSHOT_PROJECT_IDS || '').split(',').map((value) => value.trim()).filter(Boolean),
)

export const paintSnapshotEnabledForProject = (projectId: string) => PAINT_SNAPSHOT_ENABLED
  && (!PAINT_SNAPSHOT_PROJECT_IDS.size || PAINT_SNAPSHOT_PROJECT_IDS.has(projectId))

export const boardSnapshotQueryOptions = (projectId: string, boardId: string) => {
  const paint = paintSnapshotEnabledForProject(projectId)
  return {
    queryKey: ['board', boardId, paint ? 'paint' : 'compact'] as const,
    queryFn: () => paint ? api.paintSnapshot(boardId) : api.snapshot(boardId),
  }
}
