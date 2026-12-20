import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { modelExplorerApi } from './modelExplorerApi'
import type {
  BoardSummary,
  ModelExplorerNeighborhood,
  ModelExplorerObject,
  ModelExplorerRelationship,
  ModelExplorerRelationshipType,
  ModelObject,
} from '../types'
import './ModelExplorerDialog.css'

interface Props {
  projectId: string
  boards: BoardSummary[]
  currentBoardId: string
  knownObjects: ModelObject[]
  modelObjectCount: number
  initialObjectId?: string | null
  initialBoardId?: string | null
  initialView?: ViewMode
  initialLineageBoardId?: string | null
  initialDepth?: number
  initialRelationshipType?: ModelExplorerRelationshipType | 'all'
  initialDirection?: 'all' | 'incoming' | 'outgoing' | 'undirected'
  initialObjectType?: string | null
  onClose: () => void
  onOpenPlacement: (boardId: string, nodeId: string) => void
}

type ViewMode = 'relationships' | 'lineage'
type Presentation = 'diagram' | 'list'

const relationshipLabels: Record<ModelExplorerRelationshipType, string> = {
  lineage: 'Lineage',
  'business-flow': 'Business flow',
  enablement: 'Enablement',
  connection: 'Connection',
  'bpmn-flow': 'Process flow',
}

const readableType = (value: string) => value
  .replace(/^bpmn/, 'BPMN ')
  .replaceAll('_', ' ')
  .replace(/([a-z])([A-Z])/g, '$1 $2')
  .trim()

const rankSearchResults = (items: ModelObject[], query: string) => {
  const normalized = query.trim().toLocaleLowerCase()
  const rank = (name: string) => {
    const candidate = name.toLocaleLowerCase()
    if (candidate === normalized) return 0
    if (candidate.startsWith(normalized)) return 1
    return 2
  }
  return [...items].sort((left, right) => rank(left.name) - rank(right.name) || left.name.localeCompare(right.name))
}

const arrow = (relationship: ModelExplorerRelationship) => relationship.direction === 'undirected' ? '—' : relationship.direction === 'bidirectional' ? '↔' : '→'

function relationSide(relationship: ModelExplorerRelationship, focusId: string) {
  if (relationship.targetObjectId === focusId && relationship.sourceObjectId !== focusId) return 'incoming'
  if (relationship.sourceObjectId === focusId && relationship.targetObjectId !== focusId) return 'outgoing'
  return 'extended'
}

function Diagram({ data, onFocus }: { data: ModelExplorerNeighborhood; onFocus: (objectId: string) => void }) {
  const focus = data.objects.find((item) => item.id === data.focusObjectId)
  const direct = data.relationships.filter((item) => item.sourceObjectId === data.focusObjectId || item.targetObjectId === data.focusObjectId)
  const incoming = direct.filter((item) => relationSide(item, data.focusObjectId) === 'incoming')
  const outgoing = direct.filter((item) => relationSide(item, data.focusObjectId) === 'outgoing')
  const connectedIds = new Set(direct.flatMap((item) => [item.sourceObjectId, item.targetObjectId]))
  const incomingObjects = incoming.map((item) => data.objects.find((object) => object.id === item.sourceObjectId)).filter((item): item is ModelExplorerObject => Boolean(item))
  const outgoingObjects = outgoing.map((item) => data.objects.find((object) => object.id === item.targetObjectId)).filter((item): item is ModelExplorerObject => Boolean(item))
  const extendedObjects = data.objects.filter((item) => item.id !== data.focusObjectId && !connectedIds.has(item.id))
  const maxRows = Math.max(incomingObjects.length, outgoingObjects.length, 1)
  const height = Math.max(430, 124 + maxRows * 88 + (extendedObjects.length ? 118 : 0))
  const focusY = 74 + ((maxRows - 1) * 88) / 2
  const positions = new Map<string, { x: number; y: number }>()
  positions.set(data.focusObjectId, { x: 390, y: focusY })
  incomingObjects.forEach((item, index) => positions.set(item.id, { x: 38, y: 74 + index * 88 }))
  outgoingObjects.forEach((item, index) => positions.set(item.id, { x: 742, y: 74 + index * 88 }))
  extendedObjects.forEach((item, index) => positions.set(item.id, { x: 214 + index * 190, y: height - 80 }))
  const visibleObjects = data.objects.filter((item) => positions.has(item.id))
  const visibleIds = new Set(visibleObjects.map((item) => item.id))

  return <div className="model-explorer__diagram" style={{ minHeight: height }} role="group" aria-label={`Relationship diagram for ${focus?.name || 'selected object'}`}>
    <svg viewBox={`0 0 980 ${height}`} aria-hidden="true" preserveAspectRatio="none">
      <defs><marker id="model-explorer-arrow" markerHeight="8" markerWidth="8" orient="auto-start-reverse" refX="7" refY="4"><path d="M0,0 L8,4 L0,8 z" /></marker></defs>
      {data.relationships.filter((item) => visibleIds.has(item.sourceObjectId) && visibleIds.has(item.targetObjectId)).map((item) => {
        const source = positions.get(item.sourceObjectId)!
        const target = positions.get(item.targetObjectId)!
        return <g key={item.id}>
          <line className={`model-explorer__diagram-edge is-${item.relationshipType}`} x1={source.x + 90} y1={source.y + 27} x2={target.x + 90} y2={target.y + 27} markerEnd={item.direction === 'undirected' ? undefined : 'url(#model-explorer-arrow)'} />
          <text className="model-explorer__diagram-edge-label" x={(source.x + target.x) / 2 + 90} y={(source.y + target.y) / 2 + 19} textAnchor="middle">{item.label}</text>
        </g>
      })}
    </svg>
    {visibleObjects.map((item) => {
      const position = positions.get(item.id)!
      return <button
        key={item.id}
        type="button"
        className={`model-explorer__diagram-node${item.id === data.focusObjectId ? ' is-focus' : ''}`}
        style={{ left: position.x, top: position.y }}
        tabIndex={item.id === data.focusObjectId ? 0 : -1}
        aria-label={`${item.name}, ${readableType(item.objectType)}${item.id === data.focusObjectId ? ', focused object' : ', focus this object'}`}
        onClick={() => item.id !== data.focusObjectId && onFocus(item.id)}
      ><strong>{item.name}</strong><small>{readableType(item.objectType)}</small></button>
    })}
    <div className="model-explorer__diagram-label is-incoming">Incoming</div>
    <div className="model-explorer__diagram-label is-outgoing">Outgoing</div>
    {extendedObjects.length > 0 && <div className="model-explorer__diagram-label is-extended">Extended neighbourhood</div>}
  </div>
}

function RelationshipList({ data, onFocus, onOpenPlacement }: { data: ModelExplorerNeighborhood; onFocus: (objectId: string) => void; onOpenPlacement: (boardId: string, nodeId: string) => void }) {
  const objects = new Map(data.objects.map((item) => [item.id, item]))
  const row = (relationship: ModelExplorerRelationship) => {
    const source = objects.get(relationship.sourceObjectId)
    const target = objects.get(relationship.targetObjectId)
    if (!source || !target) return null
    return <li key={relationship.id}>
      <button type="button" className={source.id === data.focusObjectId ? 'is-focus' : ''} onClick={() => onFocus(source.id)} disabled={source.id === data.focusObjectId}><strong>{source.name}</strong><small>{readableType(source.objectType)}</small></button>
      <span><b>{relationship.label}</b><i aria-label={relationship.direction}>{arrow(relationship)}</i><small>{relationshipLabels[relationship.relationshipType] || readableType(relationship.relationshipType)}</small><details><summary>{relationship.occurrences.length} {relationship.occurrences.length === 1 ? 'board occurrence' : 'board occurrences'}</summary><ul>{relationship.occurrences.map((occurrence) => {
        const nodeId = source.id === data.focusObjectId ? occurrence.sourceNodeId : occurrence.targetNodeId
        return <li key={`${occurrence.boardId}:${occurrence.id}`}><span><strong>{occurrence.boardName}</strong><small>Revision {occurrence.boardRevision}</small></span><button type="button" onClick={() => onOpenPlacement(occurrence.boardId, nodeId)}>Open board</button></li>
      })}</ul></details></span>
      <button type="button" className={target.id === data.focusObjectId ? 'is-focus' : ''} onClick={() => onFocus(target.id)} disabled={target.id === data.focusObjectId}><strong>{target.name}</strong><small>{readableType(target.objectType)}</small></button>
    </li>
  }
  const sections = [
    ['Incoming', data.relationships.filter((item) => relationSide(item, data.focusObjectId) === 'incoming')],
    ['Outgoing', data.relationships.filter((item) => relationSide(item, data.focusObjectId) === 'outgoing')],
    ['Extended neighbourhood', data.relationships.filter((item) => relationSide(item, data.focusObjectId) === 'extended')],
  ] as const
  return <div className="model-explorer__relationship-list">
    {sections.filter(([, relationships]) => relationships.length).map(([label, relationships]) => <section key={label}><h3>{label}</h3><ol>{relationships.map(row)}</ol></section>)}
  </div>
}

export function ModelExplorerDialog({ projectId, boards, currentBoardId, knownObjects, modelObjectCount, initialObjectId, initialBoardId, initialView = 'relationships', initialLineageBoardId, initialDepth = 1, initialRelationshipType = 'all', initialDirection = 'all', initialObjectType, onClose, onOpenPlacement }: Props) {
  const initialCompact = typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 900px)').matches
  const [compact, setCompact] = useState(initialCompact)
  const [focusObjectId, setFocusObjectId] = useState<string | null>(initialObjectId || null)
  const [history, setHistory] = useState<string[]>(initialObjectId ? [initialObjectId] : [])
  const [view, setView] = useState<ViewMode>(initialView)
  const [presentation, setPresentation] = useState<Presentation>(initialCompact ? 'list' : 'diagram')
  const [relationshipBoardId, setRelationshipBoardId] = useState(initialBoardId || 'all')
  const [lineageBoardId, setLineageBoardId] = useState(initialLineageBoardId || initialBoardId || currentBoardId)
  const [depth, setDepth] = useState(initialDepth)
  const [relationshipType, setRelationshipType] = useState<ModelExplorerRelationshipType | 'all'>(initialRelationshipType)
  const [direction, setDirection] = useState<'all' | 'incoming' | 'outgoing' | 'undirected'>(initialDirection)
  const [objectType, setObjectType] = useState(initialObjectType || 'all')
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [maximised, setMaximised] = useState(false)
  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState<ModelObject[]>([])
  const [activeSuggestion, setActiveSuggestion] = useState(-1)
  const [suggestionsLoading, setSuggestionsLoading] = useState(false)
  const [data, setData] = useState<ModelExplorerNeighborhood | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [copyNotice, setCopyNotice] = useState('')
  const [requestVersion, setRequestVersion] = useState(0)
  const titleId = useId()
  const suggestionsId = useId()
  const filtersId = useId()
  const dialogRef = useRef<HTMLElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const openerRef = useRef<HTMLElement | null>(null)

  const knownById = useMemo(() => new Map(knownObjects.map((item) => [item.id, item])), [knownObjects])
  const focusObject = data?.objects.find((item) => item.id === focusObjectId)
    || (focusObjectId && knownById.get(focusObjectId) ? {
      id: focusObjectId,
      name: knownById.get(focusObjectId)!.name,
      objectType: knownById.get(focusObjectId)!.object_type,
      hop: 0,
      placements: [],
    } : null)
  const filterCount = (view === 'relationships' && relationshipBoardId !== 'all' ? 1 : 0)
    + (objectType !== 'all' ? 1 : 0)
    + (depth !== 1 ? 1 : 0)
    + (view === 'relationships' && relationshipType !== 'all' ? 1 : 0)
    + (direction !== 'all' ? 1 : 0)
  const availableRelationshipTypes = (Object.keys(relationshipLabels) as ModelExplorerRelationshipType[]).filter((type) => type !== 'lineage')
  const availableObjectTypes = useMemo(() => [...new Set([
    'item',
    ...knownObjects.map((item) => item.object_type),
    ...suggestions.map((item) => item.object_type),
    ...(objectType !== 'all' ? [objectType] : []),
  ])].sort((left, right) => readableType(left).localeCompare(readableType(right))), [knownObjects, objectType, suggestions])
  const lineageBoardAvailable = boards.some((board) => board.id === lineageBoardId)
  const relationshipBoard = boards.find((board) => board.id === relationshipBoardId)
  const relationshipBoardAvailable = relationshipBoardId === 'all' || Boolean(relationshipBoard)
  const diagramComplete = Boolean(data && data.objects.length <= 24 && data.objects.every((item) => item.hop <= 1))

  useEffect(() => {
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    window.setTimeout(() => (focusObjectId ? headingRef.current : searchRef.current)?.focus(), 0)
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])')]
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable.at(-1)!
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => { document.removeEventListener('keydown', onKeyDown); openerRef.current?.focus() }
  }, [onClose])

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const media = window.matchMedia('(max-width: 900px)')
    const update = () => {
      setCompact(media.matches)
      if (media.matches) setPresentation('list')
    }
    update()
    media.addEventListener?.('change', update)
    return () => media.removeEventListener?.('change', update)
  }, [])

  useEffect(() => {
    const normalized = query.trim()
    const boardId = view === 'relationships' && relationshipBoardId !== 'all' ? relationshipBoardId : view === 'lineage' ? lineageBoardId : undefined
    const selectedObjectType = objectType === 'all' ? undefined : objectType
    if (focusObjectId && !normalized) {
      setSuggestions([])
      setSuggestionsLoading(false)
      return
    }
    const canUseKnownDirectory = !normalized && !boardId && !selectedObjectType && modelObjectCount <= 100
    if (canUseKnownDirectory) {
      setSuggestions([...knownObjects].sort((a, b) => a.name.localeCompare(b.name)).slice(0, 100))
      setSuggestionsLoading(false)
      return
    }
    if (normalized && normalized.length < 2) { setSuggestions([]); setSuggestionsLoading(false); return }
    if (!normalized && !boardId && !selectedObjectType) { setSuggestions([]); setSuggestionsLoading(false); return }
    let active = true
    setSuggestionsLoading(true)
    const timer = window.setTimeout(() => {
      void modelExplorerApi.objects(projectId, {
        query: normalized || undefined,
        limit: normalized ? 8 : 100,
        boardId,
        objectType: selectedObjectType,
      })
        .then((items) => active && setSuggestions(normalized ? rankSearchResults(items, normalized) : items))
        .catch(() => active && setSuggestions([]))
        .finally(() => active && setSuggestionsLoading(false))
    }, normalized ? 180 : 0)
    return () => { active = false; window.clearTimeout(timer) }
  }, [focusObjectId, knownObjects, lineageBoardId, modelObjectCount, objectType, projectId, query, relationshipBoardId, view])

  useEffect(() => setActiveSuggestion(-1), [query, suggestions.length])

  useEffect(() => {
    const url = new URL(window.location.href)
    if (focusObjectId) {
      url.searchParams.set('explore', focusObjectId)
      url.searchParams.set('exploreView', view)
      if (view === 'lineage') url.searchParams.set('lineageBoard', lineageBoardId)
      else url.searchParams.delete('lineageBoard')
    } else {
      url.searchParams.delete('explore')
      if (view === 'lineage') {
        url.searchParams.set('exploreView', view)
        url.searchParams.set('lineageBoard', lineageBoardId)
      } else {
        url.searchParams.delete('exploreView')
        url.searchParams.delete('lineageBoard')
      }
    }
    if (view === 'relationships' && relationshipBoardId !== 'all') url.searchParams.set('exploreBoard', relationshipBoardId)
    else url.searchParams.delete('exploreBoard')
    if (depth !== 1) url.searchParams.set('exploreDepth', String(depth))
    else url.searchParams.delete('exploreDepth')
    if (view === 'relationships' && relationshipType !== 'all') url.searchParams.set('exploreRelationship', relationshipType)
    else url.searchParams.delete('exploreRelationship')
    if (direction !== 'all') url.searchParams.set('exploreDirection', direction)
    else url.searchParams.delete('exploreDirection')
    if (objectType !== 'all') url.searchParams.set('exploreObjectType', objectType)
    else url.searchParams.delete('exploreObjectType')
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  }, [depth, direction, focusObjectId, lineageBoardId, objectType, relationshipBoardId, relationshipType, view])

  useEffect(() => {
    if (!focusObjectId) { setData(null); setError(''); return }
    let active = true
    setLoading(true)
    setError('')
    void modelExplorerApi.neighborhood(projectId, {
      focusObjectId,
      boardId: view === 'lineage' ? lineageBoardId : relationshipBoardId !== 'all' ? relationshipBoardId : undefined,
      view,
      depth,
      relationshipType: view === 'relationships' && relationshipType !== 'all' ? relationshipType : undefined,
      direction: direction === 'all' ? undefined : direction,
    }).then((result) => {
      if (!active) return
      setData(result)
      setPresentation((current) => result.objects.length > 24 || result.objects.some((item) => item.hop > 1) ? 'list' : current)
    }).catch((failure: Error) => {
      if (active) setError(failure.message)
    }).finally(() => active && setLoading(false))
    return () => { active = false }
  }, [depth, direction, focusObjectId, lineageBoardId, projectId, relationshipBoardId, relationshipType, requestVersion, view])

  const focus = (objectId: string) => {
    if (objectId === focusObjectId) return
    setFocusObjectId(objectId)
    setHistory((current) => [...current.filter((item) => item !== objectId), objectId].slice(-8))
    setQuery('')
    setCopyNotice('')
    window.setTimeout(() => headingRef.current?.focus(), 0)
  }
  const clearFocus = () => {
    setFocusObjectId(null)
    setHistory([])
    setData(null)
    setQuery('')
    window.setTimeout(() => searchRef.current?.focus(), 0)
  }
  const copyLink = async () => {
    if (!focusObjectId) return
    const url = new URL(window.location.href)
    url.searchParams.set('explore', focusObjectId)
    url.searchParams.set('exploreView', view)
    if (view === 'lineage') url.searchParams.set('lineageBoard', lineageBoardId)
    else url.searchParams.delete('lineageBoard')
    if (view === 'relationships' && relationshipBoardId !== 'all') url.searchParams.set('exploreBoard', relationshipBoardId)
    else url.searchParams.delete('exploreBoard')
    if (depth !== 1) url.searchParams.set('exploreDepth', String(depth))
    else url.searchParams.delete('exploreDepth')
    if (view === 'relationships' && relationshipType !== 'all') url.searchParams.set('exploreRelationship', relationshipType)
    else url.searchParams.delete('exploreRelationship')
    if (direction !== 'all') url.searchParams.set('exploreDirection', direction)
    else url.searchParams.delete('exploreDirection')
    if (objectType !== 'all') url.searchParams.set('exploreObjectType', objectType)
    else url.searchParams.delete('exploreObjectType')
    try {
      await navigator.clipboard.writeText(url.toString())
      setCopyNotice('Link copied')
    } catch {
      setCopyNotice('Copy unavailable')
    }
  }

  return <div className={`model-explorer-backdrop${maximised ? ' is-maximised' : ''}`} onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section ref={dialogRef} className="model-explorer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <header className="model-explorer__header">
        <div className="model-explorer__heading">
          <span>Project model</span>
          <h2 id={titleId} ref={headingRef} tabIndex={-1}>Explore model</h2>
          <p>Find an object, understand its connections, and open its permitted board locations.</p>
        </div>
        <div className="model-explorer__header-actions">
          <button type="button" className={helpOpen ? 'is-active' : ''} aria-expanded={helpOpen} onClick={() => setHelpOpen((open) => !open)}><b aria-hidden="true">?</b><span>Help</span></button>
          <button type="button" onClick={() => setMaximised((value) => !value)}><span aria-hidden="true">{maximised ? '↙' : '↗'}</span><span>{maximised ? 'Restore' : 'Maximise'}</span></button>
          <button type="button" className="model-explorer__close" aria-label="Close model explorer" onClick={onClose}>×</button>
        </div>
      </header>

      {helpOpen && <section className="model-explorer__help" aria-label="How model exploration works">
        <div><strong>Objects and locations</strong><p>Each object appears once here, even when it is placed on several boards. Board locations are listed in the details panel.</p></div>
        <div><strong>Relationships</strong><p>Arrows show the direction recorded on accessible boards. One, two or three levels control how far exploration travels.</p></div>
        <div><strong>Lineage</strong><p>Lineage uses the explicit parent-child relationships on one selected board. Costruct does not infer hierarchy from position or names.</p></div>
        <div><strong>Keyboard and access</strong><p>Use the List view for a complete keyboard and screen-reader path. Results never include objects or boards you cannot open.</p></div>
      </section>}

      <div className="model-explorer__toolbar">
        <label className="model-explorer__search">Find a model object<input ref={searchRef} value={query} placeholder="Search by object name" role="combobox" aria-autocomplete="list" aria-expanded={Boolean(query.trim())} aria-controls={suggestionsId} aria-activedescendant={activeSuggestion >= 0 ? `${suggestionsId}-${activeSuggestion}` : undefined} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => {
          if (event.key === 'Escape' && query.trim()) { event.preventDefault(); event.stopPropagation(); setQuery(''); setActiveSuggestion(-1); return }
          if (!suggestions.length) return
          if (event.key === 'ArrowDown') { event.preventDefault(); setActiveSuggestion((value) => Math.min(value + 1, suggestions.length - 1)) }
          else if (event.key === 'ArrowUp') { event.preventDefault(); setActiveSuggestion((value) => Math.max(value - 1, 0)) }
          else if (event.key === 'Enter' && activeSuggestion >= 0) { event.preventDefault(); focus(suggestions[activeSuggestion].id) }
        }} /></label>
        {focusObjectId && <>
          <fieldset><legend>Explore</legend><button type="button" className={view === 'relationships' ? 'is-active' : ''} aria-pressed={view === 'relationships'} onClick={() => setView('relationships')}>Relationships</button><button type="button" className={view === 'lineage' ? 'is-active' : ''} aria-pressed={view === 'lineage'} onClick={() => setView('lineage')}>Lineage</button></fieldset>
          <fieldset><legend>Presentation</legend><button type="button" className={presentation === 'diagram' ? 'is-active' : ''} aria-pressed={presentation === 'diagram'} disabled={compact || Boolean(data && !diagramComplete)} title={compact ? 'Diagram is available on wider screens' : data && !diagramComplete ? 'List view shows every result in this multi-level neighbourhood' : undefined} onClick={() => setPresentation('diagram')}>Diagram</button><button type="button" className={presentation === 'list' ? 'is-active' : ''} aria-pressed={presentation === 'list'} onClick={() => setPresentation('list')}>List</button></fieldset>
        </>}
        <button type="button" className="model-explorer__filters-button" aria-controls={filtersId} aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}>Filters{filterCount ? ` (${filterCount})` : ''}</button>
      </div>

      {filtersOpen && <div className="model-explorer__filters" id={filtersId}>
        {view === 'relationships' && <label>Scope<select value={relationshipBoardId} onChange={(event) => setRelationshipBoardId(event.target.value)}>{!relationshipBoardAvailable && <option value={relationshipBoardId}>Unavailable board</option>}<option value="all">Whole project</option>{boards.map((board) => <option value={board.id} key={board.id}>{board.name}</option>)}</select></label>}
        {view === 'lineage' && <label>Lineage board<select value={lineageBoardId} onChange={(event) => setLineageBoardId(event.target.value)}>{!lineageBoardAvailable && <option value={lineageBoardId}>Unavailable board</option>}{boards.map((board) => <option value={board.id} key={board.id}>{board.name}</option>)}</select></label>}
        <label>Starting object type<select value={objectType} onChange={(event) => setObjectType(event.target.value)}><option value="all">All object types</option>{availableObjectTypes.map((type) => <option key={type} value={type}>{readableType(type)}</option>)}</select></label>
        <label>Levels<select value={depth} onChange={(event) => setDepth(Number(event.target.value))}><option value="1">1 level</option><option value="2">2 levels</option><option value="3">3 levels</option></select></label>
        {view === 'relationships' && <label>Relationship type<select value={relationshipType} onChange={(event) => setRelationshipType(event.target.value as typeof relationshipType)}><option value="all">All visible types</option>{availableRelationshipTypes.map((type) => <option key={type} value={type}>{relationshipLabels[type] || readableType(type)}</option>)}</select></label>}
        <label>Direction<select value={direction} onChange={(event) => setDirection(event.target.value as typeof direction)}><option value="all">All directions</option><option value="incoming">Incoming</option><option value="outgoing">Outgoing</option><option value="undirected">Undirected</option></select></label>
        <button type="button" disabled={!filterCount} onClick={() => { setRelationshipBoardId('all'); setObjectType('all'); setDepth(1); setRelationshipType('all'); setDirection('all') }}>Clear filters</button>
      </div>}

      {view === 'relationships' && relationshipBoardId !== 'all' && <div className={`model-explorer__scope-bar${relationshipBoardAvailable ? '' : ' is-unavailable'}`} role="status"><span>Board scope: <strong>{relationshipBoard?.name || 'Unavailable board'}</strong></span><button type="button" onClick={() => setRelationshipBoardId('all')}>Use whole project</button></div>}
      {view === 'lineage' && <div className={`model-explorer__scope-bar${lineageBoardAvailable ? '' : ' is-unavailable'}`} role="status"><span>Lineage board: <strong>{boards.find((board) => board.id === lineageBoardId)?.name || 'Unavailable board'}</strong></span><button type="button" onClick={() => setFiltersOpen(true)}>Change board</button></div>}

      {query.trim() && <section id={suggestionsId} className="model-explorer__suggestions" role="listbox" aria-label="Model object search results">
        {query.trim().length < 2 && <p>Enter at least two characters.</p>}
        {suggestionsLoading && <p role="status">Searching model objects…</p>}
        {!suggestionsLoading && query.trim().length >= 2 && !suggestions.length && <p>No permitted model objects match this search.</p>}
        {suggestions.map((item, index) => <button type="button" role="option" aria-selected={index === activeSuggestion} id={`${suggestionsId}-${index}`} key={item.id} onMouseEnter={() => setActiveSuggestion(index)} onClick={() => focus(item.id)}><strong>{item.name}</strong><small>{readableType(item.object_type)}</small></button>)}
      </section>}

      {!focusObjectId && !query.trim() && <section className="model-explorer__start">
        <div className="model-explorer__start-illustration" aria-hidden="true"><i /><i /><i /><span /></div>
        <h3>Choose an object to begin</h3>
        <p>{view === 'relationships' && relationshipBoard ? `Choose an object placed on ${relationshipBoard.name} to explore its board relationships.` : 'Search the project model to see where an object appears and how accessible boards connect it to other objects.'}</p>
        {suggestionsLoading && <small role="status">Loading permitted model objects…</small>}
        {!suggestionsLoading && modelObjectCount > 100 && relationshipBoardId === 'all' && objectType === 'all' && <small>This project has a large model. Search narrows the permitted directory without loading it all at once.</small>}
        {!suggestionsLoading && (modelObjectCount <= 100 || relationshipBoardId !== 'all' || objectType !== 'all' || view === 'lineage') && suggestions.length > 0 && <div className="model-explorer__directory">{suggestions.map((item) => <button type="button" key={item.id} onClick={() => focus(item.id)}><strong>{item.name}</strong><small>{readableType(item.object_type)}</small></button>)}</div>}
        {!suggestionsLoading && (relationshipBoardId !== 'all' || objectType !== 'all' || view === 'lineage') && !suggestions.length && <small>No permitted model objects match these filters.</small>}
      </section>}

      {focusObjectId && <>
        <div className="model-explorer__context-bar">
          <nav aria-label="Exploration history"><button type="button" onClick={clearFocus}>All objects</button>{history.map((objectId) => {
            const object = data?.objects.find((item) => item.id === objectId) || knownById.get(objectId)
            const name = object && 'name' in object ? object.name : 'Object'
            return <span key={objectId}><i>/</i><button type="button" aria-current={objectId === focusObjectId ? 'page' : undefined} onClick={() => focus(objectId)}>{name}</button></span>
          })}</nav>
          <div><button type="button" onClick={() => void copyLink()}>Copy view link</button>{copyNotice && <span role="status">{copyNotice}</span>}</div>
        </div>

        <div className="model-explorer__body">
          <div className="model-explorer__canvas" role="region" aria-label="Model relationship results">
            {loading && !data && <div className="model-explorer__state" role="status"><i className="model-explorer__spinner" /><h3>Loading connections</h3><p>Checking the boards and objects you can access.</p></div>}
            {error && <div className="model-explorer__state is-error" role="alert"><b>!</b><h3>{view === 'lineage' ? 'This lineage cannot be shown' : 'Connections could not be loaded'}</h3><p>{view === 'lineage' && !lineageBoardAvailable ? 'The saved lineage board is no longer available to you. Choose another permitted board.' : error}</p><div><button type="button" onClick={() => setRequestVersion((value) => value + 1)}>Retry</button>{view === 'lineage' && <button type="button" onClick={() => setFiltersOpen(true)}>Choose another board</button>}{view === 'lineage' && <button type="button" onClick={() => setView('relationships')}>View relationships instead</button>}</div></div>}
            {!error && data && <>
              <div className="model-explorer__result-summary" aria-live="polite"><span><strong>{data.objects.length}</strong> objects</span><span><strong>{data.relationships.length}</strong> relationships</span>{loading && <i>Refreshing…</i>}</div>
              {data.truncated && <div className="model-explorer__notice" role="status">This neighbourhood is too large for one diagram. Reduce the levels or choose a relationship type.</div>}
              {!data.truncated && !diagramComplete && <div className="model-explorer__notice" role="status">List view shows every returned relationship in this multi-level neighbourhood. Use 1 level for a diagram.</div>}
              {!data.relationships.length ? <div className="model-explorer__state"><h3>{view === 'lineage' ? 'No lineage from this object' : 'No visible relationships'}</h3><p>{view === 'lineage' ? `The selected board does not record a parent-child path for ${focusObject?.name || 'this object'}.` : 'Try another object, increase the levels, or clear the filters.'}</p></div>
                : presentation === 'diagram' && diagramComplete ? <Diagram data={data} onFocus={focus} />
                  : <RelationshipList data={data} onFocus={focus} onOpenPlacement={onOpenPlacement} />}
            </>}
          </div>

          <aside className="model-explorer__details" aria-label="Focused model object details">
            <span>Focused object</span>
            <h3>{focusObject?.name || 'Loading object…'}</h3>
            {focusObject && <p>{readableType(focusObject.objectType)}</p>}
            <section><h4>Visible locations</h4>{focusObject?.placements.length ? <ul>{focusObject.placements.map((placement) => <li key={`${placement.boardId}:${placement.nodeId}`}><div><strong>{placement.boardName}</strong><small>Board location</small></div><button type="button" onClick={() => onOpenPlacement(placement.boardId, placement.nodeId)}>Open on board</button></li>)}</ul> : <p>This object has no visible canvas location in the selected scope.</p>}</section>
            {data && <section><h4>Legend</h4><ul className="model-explorer__legend">{[...new Set(data.relationships.map((item) => item.relationshipType))].map((type) => <li key={type}><i className={`is-${type}`} /><span>{relationshipLabels[type] || readableType(type)}</span></li>)}</ul></section>}
            <details><summary>Technical details</summary><dl><dt>Object type</dt><dd>{focusObject ? readableType(focusObject.objectType) : 'Unknown'}</dd><dt>Visible placements</dt><dd>{focusObject?.placements.length || 0}</dd></dl></details>
          </aside>
        </div>
      </>}
    </section>
  </div>
}
