import type { ModelObject } from './types'

export const MODEL_OBJECT_PRELOAD_THRESHOLD = 500
export const MODEL_OBJECT_SUBSET_LIMIT = 100
export const MODEL_OBJECT_SEARCH_LIMIT = 20

export const shouldPreloadAllModelObjects = (count: number | undefined) => (
  count !== undefined && count <= MODEL_OBJECT_PRELOAD_THRESHOLD
)

export function filterModelObjects(items: ModelObject[], query: string): ModelObject[] {
  const normalized = query.trim().toLocaleLowerCase()
  if (!normalized) return []
  return items.filter((item) => (
    item.name.toLocaleLowerCase().includes(normalized)
    || item.object_type.toLocaleLowerCase().includes(normalized)
  ))
}
