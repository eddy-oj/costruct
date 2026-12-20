import type { DatabaseInstance, DatabaseTable, ModelObject, ProjectUser } from './types'

export type ExplorerSearchBoard = { id: string; name: string }

export type ExplorerSearchResult =
  | { kind: 'board'; key: string; label: string; detail: string; glyph: string; value: ExplorerSearchBoard }
  | { kind: 'item'; key: string; label: string; detail: string; glyph: string; value: ModelObject }
  | { kind: 'projectUser'; key: string; label: string; detail: string; glyph: string; value: ProjectUser }
  | { kind: 'databaseInstance'; key: string; label: string; detail: string; glyph: string; value: DatabaseInstance }
  | { kind: 'databaseTable'; key: string; label: string; detail: string; glyph: string; value: { instance: DatabaseInstance; table: DatabaseTable } }

type SearchInput = {
  boards: ExplorerSearchBoard[]
  modelObjects: ModelObject[]
  projectUsers: ProjectUser[]
  databaseInstances: DatabaseInstance[]
  instanceTables: Record<string, { tables: DatabaseTable[] } | undefined>
}

const words = (value: string) => value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
const readableType = (value: string) => value.replaceAll('_', ' ').replace(/([a-z])([A-Z])/g, '$1 $2')

export function searchExplorerResources(input: SearchInput, query: string, limit: number): ExplorerSearchResult[] {
  const terms = words(query)
  if (!terms.length) return []
  const entries: Array<ExplorerSearchResult & { searchable: string }> = [
    ...input.boards.map((value) => ({ kind: 'board' as const, key: `board:${value.id}`, label: value.name, detail: 'Board', glyph: '▦', value, searchable: `${value.name} board` })),
    ...input.modelObjects.map((value) => {
      const detail = value.object_type === 'dbmlDatabase' ? 'Database model'
        : value.object_type === 'dbmlTable' ? 'Model table'
          : readableType(value.object_type)
      return {
        kind: 'item' as const,
        key: `item:${value.id}`,
        label: value.name,
        detail,
        glyph: String(value.metadata_values.glyph || (value.object_type.startsWith('dbml') ? 'DB' : value.object_type.slice(0, 1).toUpperCase())),
        value,
        searchable: `${value.name} ${detail} model item`,
      }
    }),
    ...input.projectUsers.map((value) => ({
      kind: 'projectUser' as const,
      key: `user:${value.user_id}`,
      label: value.display_name,
      detail: `${value.role} · ${value.email || 'Email required'}`,
      glyph: value.display_name.split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase(),
      value,
      searchable: `${value.display_name} ${value.email} ${value.role} user person`,
    })),
    ...input.databaseInstances.map((value) => ({
      kind: 'databaseInstance' as const,
      key: `databaseInstance:${value.id}`,
      label: value.name,
      detail: `Database instance · ${value.environment}`,
      glyph: 'DB',
      value,
      searchable: `${value.name} ${value.database_name} ${value.location} ${value.engine} ${value.environment} database instance`,
    })),
    ...input.databaseInstances.flatMap((instance) => (input.instanceTables[instance.id]?.tables || []).map((table) => ({
      kind: 'databaseTable' as const,
      key: `databaseTable:${instance.id}:${table.qualified_name}`,
      label: table.qualified_name,
      detail: `Instance table · ${instance.name}`,
      glyph: '▦',
      value: { instance, table },
      searchable: `${table.qualified_name} ${table.schema_name} ${table.table_name} ${instance.name} database instance table`,
    }))),
  ]
  const uniqueEntries = [...new Map(entries.map((entry) => [entry.key, entry])).values()]
  return uniqueEntries
    .filter((entry) => terms.every((term) => entry.searchable.toLocaleLowerCase().includes(term)))
    .sort((left, right) => {
      const normalizedQuery = terms.join(' ')
      const leftLabel = left.label.toLocaleLowerCase()
      const rightLabel = right.label.toLocaleLowerCase()
      const leftRank = leftLabel === normalizedQuery ? 0 : leftLabel.startsWith(normalizedQuery) ? 1 : 2
      const rightRank = rightLabel === normalizedQuery ? 0 : rightLabel.startsWith(normalizedQuery) ? 1 : 2
      return leftRank - rightRank || leftLabel.localeCompare(rightLabel) || left.detail.localeCompare(right.detail)
    })
    .slice(0, limit)
    .map(({ searchable: _searchable, ...entry }) => entry)
}
