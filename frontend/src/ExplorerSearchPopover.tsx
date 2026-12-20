import { useMemo } from 'react'
import { searchExplorerResources, type ExplorerSearchBoard, type ExplorerSearchResult } from './explorerSearch'
import type { DatabaseInstance, DatabaseTable, ModelObject, ProjectUser } from './types'

type Props = {
  query: string
  loading: boolean
  limit: number
  boards: ExplorerSearchBoard[]
  modelObjects: ModelObject[]
  projectUsers: ProjectUser[]
  databaseInstances: DatabaseInstance[]
  instanceTables: Record<string, { tables: DatabaseTable[] } | undefined>
  onQueryChange: (query: string) => void
  onClose: () => void
  onReveal: (result: ExplorerSearchResult) => void
  onAddItem: (item: ModelObject) => void
}

const SearchIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 21-4.35-4.35M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0" /></svg>

export function ExplorerSearchPopover({ query, loading, limit, boards, modelObjects, projectUsers, databaseInstances, instanceTables, onQueryChange, onClose, onReveal, onAddItem }: Props) {
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const results = useMemo(() => searchExplorerResources({ boards, modelObjects, projectUsers, databaseInstances, instanceTables }, normalizedQuery, limit), [boards, databaseInstances, instanceTables, limit, modelObjects, normalizedQuery, projectUsers])
  return <div className="workspace-navigation-search-popover" role="dialog" aria-label="Search Explorer">
    <label className="workspace-navigation-search-field">
      <SearchIcon />
      <input
        autoFocus
        type="search"
        value={query}
        placeholder="Enter at least 2 characters"
        aria-label="Search Explorer"
        onChange={(event) => onQueryChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Escape') return
          event.preventDefault()
          event.stopPropagation()
          onClose()
        }}
      />
    </label>
    <p className="workspace-navigation-search-status">Boards, items, users, database instances, tables and models</p>
    <div id="workspace-navigation-search-results" className="workspace-navigation-search-results" role="list">
      {normalizedQuery.length < 2 && <p>Enter at least 2 characters to search this project.</p>}
      {loading && <p>Searching all project resources…</p>}
      {normalizedQuery.length >= 2 && !loading && results.length === 0 && <p>No matching project resources.</p>}
      {normalizedQuery.length >= 2 && results.map((result) => <div className="workspace-navigation-search-result" role="listitem" key={result.key}>
        <button type="button" onClick={() => onReveal(result)}>
          <span className="workspace-navigation-item-icon" aria-hidden="true">{result.glyph}</span>
          <span><strong>{result.label}</strong><small>{result.detail}</small></span>
        </button>
        {result.kind === 'item' && <button type="button" aria-label={`Add ${result.label} to canvas`} title={`Add ${result.label} to canvas`} onClick={() => onAddItem(result.value)}>＋</button>}
      </div>)}
    </div>
  </div>
}
