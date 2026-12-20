import { request } from './api'
import type { DefinitionSource } from './types'

export interface DefinitionSourceConnection {
  endpoint_url: string
  bearer_token: string
  trusted_key_id: string
  trusted_public_key: string
  auto_sync: boolean
  role_binding_policy?: 'catalogue_optional' | 'catalogue_required'
}

export const definitionSourceApi = {
  create: (projectId: string, payload: DefinitionSourceConnection & { name: string }) => request<DefinitionSource>(`/projects/${projectId}/definition-sources`, { method: 'POST', body: JSON.stringify(payload) }),
  activate: (projectId: string, sourceId: string, payload: DefinitionSourceConnection) => request<DefinitionSource>(`/projects/${projectId}/definition-sources/${sourceId}/activate`, { method: 'POST', body: JSON.stringify(payload) }),
  retire: (projectId: string, sourceId: string) => request<DefinitionSource>(`/projects/${projectId}/definition-sources/${sourceId}/retire`, { method: 'POST' }),
}
