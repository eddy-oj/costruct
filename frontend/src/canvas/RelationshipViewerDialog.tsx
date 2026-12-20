import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { CanvasNode, CanvasRelationship, RelationshipNeighborhood } from '../types'
import './RelationshipViewerDialog.css'

interface Props {
  projectId: string
  boardId: string
  node: CanvasNode
  onClose: () => void
  onNavigate: (boardId: string, nodeId: string) => void
}

const edgeArrow = (relationship: CanvasRelationship) => relationship.direction === 'undirected' ? '—' : relationship.direction === 'bidirectional' ? '↔' : '→'

const relationshipLabels: Record<string, string> = {
  'catalogue-containment': 'Catalogue containment',
  hierarchy: 'Hierarchy',
  'business-flow': 'Business flow',
  enablement: 'Enablement',
  connection: 'Connection',
  'bpmn-flow': 'BPMN flow',
  'organisation-chart-reporting': 'Organisation reporting',
  attachment: 'Attachment',
}

function RelationshipDiagram({ data, relationships, onNavigate }: {
  data: RelationshipNeighborhood
  relationships: CanvasRelationship[]
  onNavigate: (boardId: string, nodeId: string) => void
}) {
  const includedIds = new Set(data.startingNodeIds)
  for (const relationship of relationships) {
    if (relationship.source) includedIds.add(relationship.source)
    if (relationship.target) includedIds.add(relationship.target)
  }
  const nodes = data.nodes
    .filter((item) => includedIds.has(item.id))
    .sort((left, right) => left.hop - right.hop || left.label.localeCompare(right.label) || left.id.localeCompare(right.id))
    .slice(0, 80)
  const visibleIds = new Set(nodes.map((item) => item.id))
  const rings = new Map<number, typeof nodes>()
  for (const item of nodes) rings.set(item.hop, [...(rings.get(item.hop) || []), item])
  const centre = { x: 460, y: 360 }
  const positions = new Map<string, { x: number; y: number }>()
  for (const [hop, ringNodes] of rings) {
    const radius = hop === 0 ? (ringNodes.length > 1 ? 62 : 0) : 125 + (hop - 1) * 112
    ringNodes.forEach((item, index) => {
      const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(ringNodes.length, 1)
      positions.set(item.id, {
        x: centre.x + Math.cos(angle) * radius,
        y: centre.y + Math.sin(angle) * radius,
      })
    })
  }
  return <div className="relationship-viewer__diagram-wrap">
    {includedIds.size > nodes.length ? <p role="status">The diagram shows the first 80 placements. Use search, filters, a lower depth, or List to inspect the rest.</p> : null}
    <svg className="relationship-viewer__diagram" viewBox="0 0 920 720" role="group" aria-label={`Relationship diagram with ${nodes.length} placements`}>
      <defs><marker id="relationship-arrow" markerHeight="8" markerWidth="8" orient="auto-start-reverse" refX="7" refY="4"><path d="M0,0 L8,4 L0,8 z" /></marker></defs>
      {[1, 2, 3].map((hop) => rings.has(hop) ? <circle className="relationship-viewer__ring" cx={centre.x} cy={centre.y} key={hop} r={125 + (hop - 1) * 112} /> : null)}
      {relationships.filter((item) => item.source && item.target && visibleIds.has(item.source) && visibleIds.has(item.target)).map((item) => {
        const source = positions.get(item.source!)!
        const target = positions.get(item.target!)!
        return <line className={`relationship-viewer__diagram-edge relationship-viewer__diagram-edge--${item.semanticType}`} key={item.id} x1={source.x} y1={source.y} x2={target.x} y2={target.y} markerEnd={item.direction === 'undirected' ? undefined : 'url(#relationship-arrow)'} />
      })}
      {nodes.map((item) => {
        const position = positions.get(item.id)!
        const selected = data.startingNodeIds.includes(item.id)
        const label = item.label.length > 26 ? `${item.label.slice(0, 25)}…` : item.label
        const open = () => onNavigate(item.boardId, item.id)
        return <g className="relationship-viewer__diagram-node" data-selected={selected} key={item.id} onClick={open} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open() } }} role="button" tabIndex={0} aria-label={`Open ${item.label} on ${item.boardName}; hop ${item.hop}`} transform={`translate(${position.x} ${position.y})`}>
          <rect x="-61" y="-23" width="122" height="46" rx="8" />
          <text textAnchor="middle" dominantBaseline="middle"><title>{item.label}</title>{label}</text>
        </g>
      })}
    </svg>
  </div>
}

export function RelationshipViewerDialog({ projectId, boardId, node, onClose, onNavigate }: Props) {
  const [scope, setScope] = useState<'board' | 'project'>('board')
  const [depth, setDepth] = useState(1)
  const [semanticType, setSemanticType] = useState<'all' | CanvasRelationship['semanticType']>('all')
  const [direction, setDirection] = useState<'all' | 'incoming' | 'outgoing' | 'undirected'>('all')
  const [query, setQuery] = useState('')
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [view, setView] = useState<'diagram' | 'list'>(() => typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 720px)').matches ? 'list' : 'diagram')
  const [data, setData] = useState<RelationshipNeighborhood | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const titleId = useId()
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    void api.projectRelationships(projectId, {
      nodeId: node.id,
      modelObjectId: node.model_object_id,
      boardId,
      scope,
      depth,
      semanticType: semanticType === 'all' ? undefined : semanticType,
      direction: direction === 'all' ? undefined : direction,
      query,
    }).then((result) => {
      if (active) setData(result)
    }).catch((requestError: Error) => {
      if (active) setError(requestError.message)
    }).finally(() => {
      if (active) setLoading(false)
    })
    return () => { active = false }
  }, [boardId, depth, direction, node.id, node.model_object_id, projectId, query, scope, semanticType])

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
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
    return () => { document.removeEventListener('keydown', onKeyDown); previous?.focus() }
  }, [onClose])

  const nodesById = useMemo(() => new Map((data?.nodes || []).map((item) => [item.id, item])), [data])
  const startingIds = useMemo(() => new Set(data?.startingNodeIds || [node.id]), [data, node.id])
  const relationships = useMemo(() => (data?.relationships || []).sort((left, right) => `${left.boardName}:${left.label}:${left.id}`.localeCompare(`${right.boardName}:${right.label}:${right.id}`)), [data])

  const directIncoming = relationships.filter((item) => item.target && startingIds.has(item.target) && !(item.source && startingIds.has(item.source)))
  const directOutgoing = relationships.filter((item) => item.source && startingIds.has(item.source) && !(item.target && startingIds.has(item.target)))
  const extended = relationships.filter((item) => !directIncoming.includes(item) && !directOutgoing.includes(item))
  const nodeButton = (nodeId: string | null) => {
    const related = nodeId ? nodesById.get(nodeId) : null
    return related ? <button type="button" aria-label={`Open ${related.label} on ${related.boardName}`} onClick={() => onNavigate(related.boardId, related.id)}><strong>{related.label}</strong><small>{related.boardName}</small></button> : <span>Canvas point</span>
  }
  const relationshipRow = (relationship: CanvasRelationship) => <li key={relationship.id}>
    {nodeButton(relationship.source)}
    <span className="relationship-viewer__edge"><b>{relationship.label || (relationship.hierarchical ? 'Contains' : 'Relationship')}</b><i aria-label={relationship.direction}>{edgeArrow(relationship)}</i><small>{relationshipLabels[relationship.semanticType] || relationship.semanticType}</small></span>
    {nodeButton(relationship.target)}
  </li>

  return <div className="dialog-backdrop relationship-viewer-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section ref={dialogRef} className="relationship-viewer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <header>
        <div><span>Relationship explorer</span><h2 id={titleId}>{node.label.text || 'Selected item'}</h2><p>Read-only view of catalogue containment, business flow, enablement, visual attachments, and other labelled connections.</p></div>
        <button ref={closeRef} type="button" aria-label="Close relationship explorer" onClick={onClose}>×</button>
      </header>
      <div className="relationship-viewer__controls">
        <label className="relationship-viewer__search">Search<input value={query} placeholder="Item or relationship" onChange={(event) => setQuery(event.target.value)} /></label>
        <fieldset className="relationship-viewer__view-switch"><legend>View</legend><button type="button" aria-pressed={view === 'diagram'} className={view === 'diagram' ? 'active' : ''} onClick={() => setView('diagram')}>Diagram</button><button type="button" aria-pressed={view === 'list'} className={view === 'list' ? 'active' : ''} onClick={() => setView('list')}>List</button></fieldset>
        <button type="button" aria-controls="relationship-viewer-filters" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>Filters{scope === 'project' || depth !== 1 || semanticType !== 'all' || direction !== 'all' ? ' (active)' : ''}</button>
      </div>
      {filtersOpen ? <div className="relationship-viewer__filters" id="relationship-viewer-filters">
        <fieldset><legend>Scope</legend><button type="button" aria-pressed={scope === 'board'} className={scope === 'board' ? 'active' : ''} onClick={() => setScope('board')}>Current board</button><button type="button" aria-pressed={scope === 'project'} className={scope === 'project' ? 'active' : ''} onClick={() => setScope('project')}>Whole project</button></fieldset>
        <label>Neighbourhood<select value={depth} onChange={(event) => setDepth(Number(event.target.value))}><option value="1">1 hop</option><option value="2">2 hops</option><option value="3">3 hops</option></select></label>
        <label>Relationship<select value={semanticType} onChange={(event) => setSemanticType(event.target.value as typeof semanticType)}><option value="all">All types</option><option value="catalogue-containment">Catalogue containment</option><option value="hierarchy">Other hierarchy</option><option value="business-flow">Business flow</option><option value="enablement">Enablement</option><option value="connection">Connections</option><option value="bpmn-flow">BPMN flow</option><option value="attachment">Attachments</option></select></label>
        <label>Direction<select value={direction} onChange={(event) => setDirection(event.target.value as typeof direction)}><option value="all">All directions</option><option value="incoming">Incoming</option><option value="outgoing">Outgoing</option><option value="undirected">Undirected</option></select></label>
        <button type="button" onClick={() => { setScope('board'); setDepth(1); setSemanticType('all'); setDirection('all') }}>Clear filters</button>
      </div> : null}
      <div className="relationship-viewer__body">
        {loading && <p role="status">Loading relationships…</p>}
        {error && <p className="relationship-viewer__error" role="alert">{error}</p>}
        {!loading && !error && <>
          <div className="relationship-viewer__summary">{relationships.length} matching relationship{relationships.length === 1 ? '' : 's'} · {data?.nodes.length || 0} placement{data?.nodes.length === 1 ? '' : 's'}</div>
          {data?.truncated ? <p className="relationship-viewer__warning" role="status">This filtered neighbourhood has {data.counts.totalNodes} placements and {data.counts.totalRelationships} relationships. The response shows {data.counts.returnedNodes} placements and {data.counts.returnedRelationships} relationships. Choose a lower depth, a relationship type, a direction, or a search term.</p> : null}
          {!relationships.length && <p>No relationships match these filters.</p>}
          {view === 'diagram' && data ? <RelationshipDiagram data={data} relationships={relationships} onNavigate={onNavigate} /> : null}
          {view === 'list' ? <>
            {!!directIncoming.length && <section><h3>Incoming</h3><ol>{directIncoming.map(relationshipRow)}</ol></section>}
            <section className="relationship-viewer__focus"><h3>Selected item</h3><button type="button" onClick={() => onNavigate(boardId, node.id)}>{node.label.text || node.node_type}</button></section>
            {!!directOutgoing.length && <section><h3>Outgoing</h3><ol>{directOutgoing.map(relationshipRow)}</ol></section>}
            {!!extended.length && <section><h3>Extended neighbourhood</h3><ol>{extended.map(relationshipRow)}</ol></section>}
          </> : null}
        </>}
      </div>
    </section>
  </div>
}
