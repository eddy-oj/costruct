import { request } from '../api'
import type { ModelExplorerNeighborhood, ModelExplorerRelationshipType, ModelObject } from '../types'

export const modelExplorerApi = {
  objects: (projectId: string, options: { query?: string; limit?: number; boardId?: string; objectType?: string } = {}) => {
    const search = new URLSearchParams()
    if (options.query) search.set('query', options.query)
    if (options.limit) search.set('limit', String(options.limit))
    if (options.boardId) search.set('board_id', options.boardId)
    if (options.objectType) search.set('object_type', options.objectType)
    const suffix = search.size ? `?${search}` : ''
    return request<ModelObject[]>(`/projects/${projectId}/model-objects${suffix}`)
  },
  neighborhood: (projectId: string, options: {
    focusObjectId: string
    boardId?: string
    view: 'relationships' | 'lineage'
    depth: number
    relationshipType?: ModelExplorerRelationshipType
    direction?: 'incoming' | 'outgoing' | 'undirected'
  }) => {
    const search = new URLSearchParams({
      focus_object_id: options.focusObjectId,
      view: options.view,
      depth: String(options.depth),
    })
    if (options.boardId) search.set('board_id', options.boardId)
    if (options.relationshipType) search.set('relationship_type', options.relationshipType)
    if (options.direction) search.set('direction', options.direction)
    return request<ModelExplorerNeighborhood>(`/projects/${projectId}/model-explorer?${search}`)
  },
}
