import { request } from '../api'
import type { SharedStructureAudit, SharedStructureReview, SharedStructureSetupReview } from './sharedStructure'

export const sharedStructureApi = {
  audit: (projectId: string) => request<SharedStructureAudit>(`/projects/${projectId}/table-contracts`),
  backgroundAudit: (projectId: string, signal?: AbortSignal) => request<SharedStructureAudit>(`/projects/${projectId}/table-contracts/background-audit`, { signal }),
  setupPreview: (projectId: string, payload: unknown) => request<SharedStructureSetupReview>(`/projects/${projectId}/table-contracts/setup-preview`, { method: 'POST', body: JSON.stringify(payload) }),
  setupApply: (projectId: string, payload: unknown) => request<SharedStructureSetupReview>(`/projects/${projectId}/table-contracts/setup-apply`, { method: 'POST', body: JSON.stringify(payload) }),
  create: (projectId: string, sourceTableId: string, sourceDataRole: string) => request<{ contractId: string; revision: number }>(`/projects/${projectId}/table-contracts`, { method: 'POST', body: JSON.stringify({ source_table_id: sourceTableId, source_data_role: sourceDataRole }) }),
  setMember: (projectId: string, contractId: string, tableId: string, mode: string, dataRole: string) => request<unknown>(`/projects/${projectId}/table-contracts/${contractId}/members/${tableId}`, { method: 'PUT', body: JSON.stringify({ mode, data_role: dataRole }) }),
  setSourceRole: (projectId: string, contractId: string, dataRole: string) => request<unknown>(`/projects/${projectId}/table-contracts/${contractId}`, { method: 'PATCH', body: JSON.stringify({ data_role: dataRole }) }),
  copyTarget: (projectId: string, contractId: string, payload: unknown) => request<{ tableId: string; contractId: string; revision: number }>(`/projects/${projectId}/table-contracts/${contractId}/copy`, { method: 'POST', body: JSON.stringify(payload) }),
  detachMember: (projectId: string, contractId: string, tableId: string) => request<unknown>(`/projects/${projectId}/table-contracts/${contractId}/members/${tableId}`, { method: 'DELETE' }),
  detach: (projectId: string, contractId: string) => request<unknown>(`/projects/${projectId}/table-contracts/${contractId}`, { method: 'DELETE' }),
  preview: (projectId: string, contractId: string, payload: unknown) => request<SharedStructureReview>(`/projects/${projectId}/table-contracts/${contractId}/preview`, { method: 'POST', body: JSON.stringify(payload) }),
  apply: (projectId: string, contractId: string, payload: unknown) => request<SharedStructureReview>(`/projects/${projectId}/table-contracts/${contractId}/apply`, { method: 'POST', body: JSON.stringify(payload) }),
}
