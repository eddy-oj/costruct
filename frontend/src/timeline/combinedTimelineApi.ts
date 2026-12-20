import { request } from '../api'
import type { BoardSnapshot, CombinedTimelineActivityLink, CombinedTimelineEditScope, CombinedTimelinePreference, CombinedTimelinePreferenceSetting, CombinedTimelineSource, CombinedTimelineViewMode, CombinedTimelineViewRecord } from '../types'

export const combinedTimelineApi = {
  create: (boardId: string, payload: { name: string; sourceTimelineIds: string[]; mode: CombinedTimelineViewMode; grouping: 'source' | 'none'; x: number; y: number; width: number; height: number; layerIndex: number }) => request<{ view: CombinedTimelineViewRecord; sources: CombinedTimelineSource[]; node: BoardSnapshot['nodes'][number]; revision: number }>(`/boards/${boardId}/combined-timeline-views`, { method: 'POST', body: JSON.stringify(payload) }),
  patch: (viewId: string, payload: { name?: string; sourceTimelineIds?: string[]; mode?: CombinedTimelineViewMode; baseRevision: number }) => request<{ view: CombinedTimelineViewRecord; sources: CombinedTimelineSource[]; node: BoardSnapshot['nodes'][number]; revision: number }>(`/combined-timeline-views/${viewId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  patchActivity: (viewId: string, activityId: string, payload: { scope: CombinedTimelineEditScope; baseRevision: number; sourceRevision?: number; title?: string; description?: string; status?: string; progress?: number; isMilestone?: boolean; startDate?: string; finishDate?: string; laneId?: string }) => request<{ view: CombinedTimelineViewRecord; link: CombinedTimelineActivityLink | null; affectedTimelineNames: string[] }>(`/combined-timeline-views/${viewId}/activities/${activityId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  preferences: (viewId: string) => request<CombinedTimelinePreference>(`/combined-timeline-views/${viewId}/preferences`),
  updatePreference: async (viewId: string, payload: { scope: 'personal' | 'project'; setting: CombinedTimelinePreferenceSetting; value?: string; start?: string; finish?: string; reset?: boolean; baseRevision?: number }) => {
    const result = await request<CombinedTimelinePreference | { preference: CombinedTimelinePreference; view: CombinedTimelineViewRecord }>(`/combined-timeline-views/${viewId}/preferences`, { method: 'PUT', body: JSON.stringify(payload) })
    return 'preference' in result ? result.preference : result
  },
}
