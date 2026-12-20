import { request, type ProjectVersionSearchResponse, type ProjectVersionSubject, type SignoffMatrixDetail, type SignoffMatrixSummary } from './api'

export const versionGovernanceApi = {
  searchVersions: (projectId: string, filters: { type?: string; query?: string; subjectId?: string; cursor?: string; limit?: number } = {}) => {
    const params = new URLSearchParams()
    if (filters.type && filters.type !== 'all') params.set('type', filters.type)
    if (filters.query) params.set('query', filters.query)
    if (filters.subjectId) params.set('subject_id', filters.subjectId)
    if (filters.cursor) params.set('cursor', filters.cursor)
    params.set('limit', String(filters.limit || 200))
    return request<ProjectVersionSearchResponse>(`/projects/${projectId}/versions/search?${params}`)
  },
  subjects: (projectId: string, type = '', query = '') => request<{ items: Array<{ type: ProjectVersionSubject['type']; id: string; name: string }>; total: number; next_cursor: string | null }>(`/projects/${projectId}/version-subjects?type=${encodeURIComponent(type)}&query=${encodeURIComponent(query)}`),
  matrix: (projectId: string, type = '') => request<SignoffMatrixSummary>(`/projects/${projectId}/governance/signoff-matrix${type ? `?type=${encodeURIComponent(type)}` : ''}`),
  matrixDetail: (projectId: string, type: string, subjectId: string, cursor = '') => request<SignoffMatrixDetail>(`/projects/${projectId}/governance/signoff-matrix/${encodeURIComponent(type)}/${encodeURIComponent(subjectId)}${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`),
  updatePolicy: (projectId: string, type: string, subjectId: string, signerIds: string[], scope: 'current_pending_and_future' | 'all_pending_and_future') => request<{ signer_ids: string[]; scope: string; affected_version_count: number }>(`/projects/${projectId}/governance/signoff-policies/${encodeURIComponent(type)}/${encodeURIComponent(subjectId)}`, { method: 'PUT', body: JSON.stringify({ signer_ids: signerIds, scope }) }),
  decide: (projectId: string, versionSubjectId: string, signoffId: string, status: 'approved' | 'changes_requested', comment = '') => request(`/projects/${projectId}/governance/version-subjects/${versionSubjectId}/signoffs/${signoffId}`, { method: 'PATCH', body: JSON.stringify({ status, comment }) }),
}
