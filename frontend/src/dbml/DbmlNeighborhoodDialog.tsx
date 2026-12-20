import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import type { DbmlColumn, DbmlTableGovernance } from './domain'
import {
  dbmlNeighborhoodRelationshipLabel,
  dbmlRelationshipFieldPairs,
  deriveDbmlNeighborhood,
  type DbmlNeighborhoodTable,
} from './neighborhood'
import './DbmlNeighborhoodDialog.css'

export interface DbmlNeighborhoodDialogProps {
  board: BoardDocument
  tableId: string
  onClose: () => void
}

const qualifiedName = (node: CanvasNode) => String(node.payload.dbmlQualifiedName || node.label.text || 'Unnamed table')
const metadataLabel = (value: unknown) => String(value || 'Unclassified').replace(/_/g, ' ').replace(/^./, (letter) => letter.toUpperCase())

const columnsForTable = (node: CanvasNode): DbmlColumn[] => Array.isArray(node.payload.dbmlColumns)
  ? node.payload.dbmlColumns as DbmlColumn[]
  : []

const validHeaderColor = (node: CanvasNode) => {
  const value = String(node.payload.dbmlHeaderColor || '')
  return /^#[\da-f]{3,8}$/i.test(value) ? value : undefined
}

function ColumnDetails({ column }: { column: DbmlColumn }) {
  const constraints = [
    column.primaryKey && 'PK',
    column.notNull && 'NN',
    column.unique && 'UQ',
    column.increment && 'AI',
  ].filter(Boolean) as string[]
  return <>
    <div className="dbml-neighborhood-table__column-name">
      <span aria-hidden="true" className={column.primaryKey ? 'is-primary' : ''}>{column.primaryKey ? '◆' : column.unique ? '◇' : '·'}</span>
      <strong>{column.name}</strong>
      {constraints.map((constraint) => <small key={constraint}>{constraint}</small>)}
    </div>
    {(column.defaultValue || column.note || column.checks?.length || column.sourcePartialName) && <div className="dbml-neighborhood-table__column-details">
      {column.defaultValue && <span><b>Default:</b> {column.defaultValue}</span>}
      {column.note && <span>{column.note}</span>}
      {Boolean(column.checks?.length) && <span>{column.checks.length} check{column.checks.length === 1 ? '' : 's'}</span>}
      {column.sourcePartialName && <span>From {column.sourcePartialName}</span>}
    </div>}
  </>
}

function TableCard({ node, central = false, linkedFields, activeRelationships, onHoverRelationships }: { node: CanvasNode; central?: boolean; linkedFields?: Map<string, Set<string>>; activeRelationships?: ReadonlySet<string>; onHoverRelationships?: (relationshipIds: ReadonlySet<string> | null) => void }) {
  const columns = columnsForTable(node)
  const linkedColumns = columns.filter((column) => linkedFields?.has(column.name))
  const canFocusLinkedColumns = linkedColumns.length > 0 && linkedColumns.length < columns.length
  const [showAllColumns, setShowAllColumns] = useState(false)
  const visibleColumns = canFocusLinkedColumns && !showAllColumns ? linkedColumns : columns
  const hiddenColumnCount = columns.length - linkedColumns.length
  const note = String(node.payload.dbmlNote || '')
  const exampleCount = Array.isArray(node.payload.dbmlExampleRows) ? node.payload.dbmlExampleRows.length : 0
  const governance = node.payload.dbmlGovernance && typeof node.payload.dbmlGovernance === 'object'
    ? node.payload.dbmlGovernance as unknown as DbmlTableGovernance
    : null
  const style = validHeaderColor(node) ? ({ '--dbml-neighborhood-header-color': validHeaderColor(node) } as CSSProperties) : undefined

  return <article
    className={`dbml-neighborhood-table${central ? ' dbml-neighborhood-table--central' : ''}`}
    aria-label={`Table ${qualifiedName(node)}`}
    style={style}
  >
    <header>
      <span>{String(node.payload.dbmlSchemaName || 'public')}</span>
      <h3>{qualifiedName(node)}</h3>
      {note && <details className="dbml-neighborhood-table__docs">
        <summary>Table docs</summary>
        <p>{note}</p>
      </details>}
    </header>
    <details className="dbml-neighborhood-table__metadata">
      <summary>Metadata</summary>
      {governance ? <dl>
        <div><dt>Data category</dt><dd>{metadataLabel(governance.data_category)}</dd></div>
        <div><dt>System of record</dt><dd>{metadataLabel(governance.system_of_record)}</dd></div>
        <div><dt>Cell placement</dt><dd>{metadataLabel(governance.cell_placement)}</dd></div>
        <div><dt>Synchronization</dt><dd>{metadataLabel(governance.synchronization_to_others)}</dd></div>
        <div><dt>Method</dt><dd>{metadataLabel(governance.synchronization_method)}</dd></div>
        <div><dt>Write policy</dt><dd>{metadataLabel(governance.cell_write_policy)}</dd></div>
        <div><dt>Upward policy</dt><dd>{metadataLabel(governance.upward_policy)}</dd></div>
        <div><dt>Classification</dt><dd>{metadataLabel(node.payload.dbmlEffectiveClassification || governance.classification)}</dd></div>
        <div><dt>Retention</dt><dd>{governance.retention_policy_key}</dd></div>
      </dl> : <p>Unclassified — review required.</p>}
    </details>
    {canFocusLinkedColumns && <div className="dbml-neighborhood-table__column-focus">
      <span>{showAllColumns ? 'All columns' : 'Linked columns'}</span>
      <button
        type="button"
        aria-expanded={showAllColumns}
        aria-label={showAllColumns ? `Hide unrelated columns in ${qualifiedName(node)}` : `Show ${hiddenColumnCount} more column${hiddenColumnCount === 1 ? '' : 's'} in ${qualifiedName(node)}`}
        onClick={() => setShowAllColumns((visible) => !visible)}
      >
        <span aria-hidden="true">{showAllColumns ? '−' : '+'}</span>
        {showAllColumns ? 'Linked only' : `${hiddenColumnCount} more`}
      </button>
    </div>}
    <table>
      <thead><tr><th>Column</th><th>Type</th></tr></thead>
      <tbody>
        {visibleColumns.map((column, index) => {
          const relationshipIds = linkedFields?.get(column.name)
          const isLinked = Boolean(relationshipIds?.size)
          const isActive = Boolean(relationshipIds && activeRelationships && [...relationshipIds].some((id) => activeRelationships.has(id)))
          return <tr
            key={`${column.name}-${index}`}
            data-dbml-table-id={node.id}
            data-dbml-column-name={column.name}
            className={isLinked ? `is-linked${isActive ? ' is-active-link' : ''}` : ''}
            tabIndex={isLinked ? 0 : undefined}
            aria-label={isLinked ? `Highlight relationships for ${qualifiedName(node)}.${column.name}` : undefined}
            onMouseEnter={isLinked ? () => onHoverRelationships?.(relationshipIds!) : undefined}
            onMouseLeave={isLinked ? () => onHoverRelationships?.(null) : undefined}
            onFocus={isLinked ? () => onHoverRelationships?.(relationshipIds!) : undefined}
            onBlur={isLinked ? () => onHoverRelationships?.(null) : undefined}
          >
            <th scope="row"><ColumnDetails column={column} /></th>
            <td><code>{column.dataType || '—'}</code></td>
          </tr>
        })}
      </tbody>
    </table>
    {!columns.length && <p className="dbml-neighborhood-table__empty">No columns</p>}
    <footer>{exampleCount ? `${exampleCount} example instance${exampleCount === 1 ? '' : 's'}` : 'No example instances'}</footer>
  </article>
}

function RelatedTable({ table, linkedFields, activeRelationships, onHoverRelationships }: { table: DbmlNeighborhoodTable; linkedFields?: Map<string, Set<string>>; activeRelationships: ReadonlySet<string>; onHoverRelationships: (relationshipIds: ReadonlySet<string> | null) => void }) {
  return <div className={`dbml-neighborhood-related dbml-neighborhood-related--${table.side}`}>
    <TableCard node={table.node} linkedFields={linkedFields} activeRelationships={activeRelationships} onHoverRelationships={onHoverRelationships} />
  </div>
}

function SelfRelationships({ edges, table, activeRelationships, onHover, onSelect }: { edges: CanvasEdge[]; table: CanvasNode; activeRelationships: ReadonlySet<string>; onHover: (relationshipIds: ReadonlySet<string> | null) => void; onSelect: (id: string) => void }) {
  if (!edges.length) return null
  return <section className="dbml-neighborhood-self" aria-label="Self relationships">
    <h4>Self references</h4>
    <ol>
      {edges.map((edge) => <li key={edge.id}>
        <button type="button" aria-pressed={activeRelationships.has(edge.id)} onMouseEnter={() => onHover(new Set([edge.id]))} onMouseLeave={() => onHover(null)} onFocus={() => onHover(new Set([edge.id]))} onBlur={() => onHover(null)} onClick={() => onSelect(edge.id)}>
          <strong>{dbmlNeighborhoodRelationshipLabel(edge)}</strong>
          <small>{dbmlRelationshipFieldPairs(edge).map(({ from, to }) => `${qualifiedName(table)}.${from} → ${qualifiedName(table)}.${to}`).join(' · ') || `${qualifiedName(table)} ↻ ${qualifiedName(table)} · field mapping unavailable`}</small>
        </button>
      </li>)}
    </ol>
  </section>
}

export function DbmlNeighborhoodDialog({ board, tableId, onClose }: DbmlNeighborhoodDialogProps) {
  // Canvas boards are intentionally mutated in place between store revisions,
  // so deriving on every dialog render keeps remote edits and undo/redo fresh.
  const neighborhood = deriveDbmlNeighborhood(board, tableId)
  const titleId = useId()
  const descriptionId = useId()
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const panRef = useRef<{ pointerId: number; x: number; y: number; scrollLeft: number; scrollTop: number } | null>(null)
  const layoutRef = useRef<HTMLDivElement>(null)
  const viewportRef = useRef<HTMLDivElement>(null)
  const [hoveredRelationships, setHoveredRelationships] = useState<ReadonlySet<string>>(new Set())
  const [selectedRelationship, setSelectedRelationship] = useState<string | null>(null)
  const [tableFilter, setTableFilter] = useState('')
  const normalizedFilter = tableFilter.trim().toLocaleLowerCase()
  const [routes, setRoutes] = useState<Array<{ key: string; edgeId: string; d: string }>>([])
  const [routeSize, setRouteSize] = useState({ width: 0, height: 0 })
  const activeRelationships = hoveredRelationships.size
    ? hoveredRelationships
    : selectedRelationship
      ? new Set([selectedRelationship])
      : new Set<string>()
  const handleHoverRelationships = (relationshipIds: ReadonlySet<string> | null) => {
    setHoveredRelationships(relationshipIds ? new Set(relationshipIds) : new Set())
  }
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  const linkedFields = new Map<string, Map<string, Set<string>>>()
  const markField = (nodeId: string | null, name: string, edgeId: string) => {
    if (!nodeId || !name || name === '?') return
    const byName = linkedFields.get(nodeId) || new Map<string, Set<string>>()
    const ids = byName.get(name) || new Set<string>()
    ids.add(edgeId)
    byName.set(name, ids)
    linkedFields.set(nodeId, byName)
  }
  for (const edge of neighborhood?.edges || []) for (const pair of dbmlRelationshipFieldPairs(edge)) {
    markField(edge.source_node_id, pair.from, edge.id)
    markField(edge.target_node_id, pair.to, edge.id)
  }
  const routeSignature = [
    ...(neighborhood?.edges || []).map((edge) => `${edge.id}:${edge.source_node_id}:${edge.target_node_id}:${dbmlRelationshipFieldPairs(edge).map(({ from, to }) => `${from}>${to}`).join(',')}`),
    ...(neighborhood?.tables || []).map((node) => `${node.id}:${columnsForTable(node).map((column) => column.name).join(',')}`),
  ].join('|')
  useLayoutEffect(() => {
    const layout = layoutRef.current
    const viewport = viewportRef.current
    if (!layout || !viewport) return
    const update = () => {
      const layoutRect = layout.getBoundingClientRect()
      const rows = [...layout.querySelectorAll<HTMLTableRowElement>('tr[data-dbml-table-id][data-dbml-column-name]')]
      const rowFor = (id: string | null, name: string) => rows.find((row) => row.dataset.dbmlTableId === id && row.dataset.dbmlColumnName === name)
      const next: Array<{ key: string; edgeId: string; d: string }> = []
      for (const edge of neighborhood?.edges || []) {
        dbmlRelationshipFieldPairs(edge).forEach(({ from, to }, index) => {
          const source = rowFor(edge.source_node_id, from)?.getBoundingClientRect()
          const target = rowFor(edge.target_node_id, to)?.getBoundingClientRect()
          if (!source || !target) return
          const self = edge.source_node_id === edge.target_node_id
          const goesRight = source.left < target.left
          const sx = (self ? source.right : goesRight ? source.right : source.left) - layoutRect.left
          const tx = (self ? target.right : goesRight ? target.left : target.right) - layoutRect.left
          const sy = source.top + source.height / 2 - layoutRect.top
          const ty = target.top + target.height / 2 - layoutRect.top
          const bend = self ? Math.max(sx, tx) + 24 : (sx + tx) / 2
          const d = `M ${sx} ${sy} H ${bend} V ${ty} H ${tx}`
          next.push({ key: `${edge.id}:${index}`, edgeId: edge.id, d })
        })
      }
      setRoutes(next)
      setRouteSize({ width: layout.scrollWidth, height: layout.scrollHeight })
    }
    update()
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    if (observer) { observer.observe(layout); layout.querySelectorAll('.dbml-neighborhood-table').forEach((table) => observer.observe(table)) }
    viewport.addEventListener('scroll', update)
    window.addEventListener('resize', update)
    layout.addEventListener('toggle', update, true)
    return () => { observer?.disconnect(); viewport.removeEventListener('scroll', update); window.removeEventListener('resize', update); layout.removeEventListener('toggle', update, true) }
  }, [routeSignature, tableId, normalizedFilter])

  useEffect(() => {
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )]
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable.at(-1)!
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      previouslyFocused?.focus()
    }
  }, [])

  const closeFromBackdrop = (event: React.MouseEvent<HTMLDivElement>) => {
    if (event.target === event.currentTarget) onClose()
  }

  if (!neighborhood) return <div className="dialog-backdrop dbml-neighborhood-backdrop" onMouseDown={closeFromBackdrop}>
    <section ref={dialogRef} className="dbml-neighborhood-dialog dbml-neighborhood-dialog--unavailable" role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descriptionId}>
      <header className="dbml-neighborhood-dialog__header">
        <div><span>DBML neighborhood</span><h2 id={titleId}>Table unavailable</h2><p id={descriptionId}>This table is no longer available on the current board.</p></div>
        <button ref={closeRef} type="button" aria-label="Close table neighborhood" onClick={onClose}>×</button>
      </header>
    </section>
  </div>

  const relatedCount = neighborhood.tables.length - 1
  const tableMatches = (table: DbmlNeighborhoodTable) => !normalizedFilter || qualifiedName(table.node).toLocaleLowerCase().includes(normalizedFilter)
  const incoming = neighborhood.incoming.filter(tableMatches)
  const outgoing = neighborhood.outgoing.filter(tableMatches)
  const other = neighborhood.other.filter(tableMatches)
  const visibleRelatedCount = incoming.length + outgoing.length + other.length
  const description = `${relatedCount} directly related table${relatedCount === 1 ? '' : 's'} · ${neighborhood.edges.length} relationship${neighborhood.edges.length === 1 ? '' : 's'} · Read-only view`
  return <div className="dialog-backdrop dbml-neighborhood-backdrop" data-testid="dbml-neighborhood-backdrop" onMouseDown={closeFromBackdrop}>
    <section ref={dialogRef} className="dbml-neighborhood-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descriptionId}>
      <header className="dbml-neighborhood-dialog__header">
        <div>
          <span>DBML neighborhood</span>
          <h2 id={titleId}>{qualifiedName(neighborhood.selectedTable)}</h2>
          <p id={descriptionId}>{description}</p>
          <p>A foreign key is a field that points to a field in another table. Hover a linked column to highlight its relationship.</p>
          <label className="dbml-neighborhood-dialog__filter">
            <span>Filter related tables</span>
            <input type="search" value={tableFilter} placeholder="Table name" onChange={(event) => setTableFilter(event.target.value)} />
            {normalizedFilter && <small>{visibleRelatedCount} of {relatedCount} tables shown</small>}
          </label>
        </div>
        <button ref={closeRef} type="button" aria-label="Close table neighborhood" onClick={onClose}>×</button>
      </header>
      <div
        ref={viewportRef}
        className="dbml-neighborhood-dialog__viewport"
        role="region"
        tabIndex={0}
        aria-label="Scrollable table neighborhood"
        onPointerDown={(event) => {
          const middleButton = event.button === 1
          if (!middleButton && (event.button !== 0 || event.target !== event.currentTarget)) return
          event.preventDefault()
          panRef.current = {
            pointerId: event.pointerId,
            x: event.clientX,
            y: event.clientY,
            scrollLeft: event.currentTarget.scrollLeft,
            scrollTop: event.currentTarget.scrollTop,
          }
          event.currentTarget.dataset.panning = 'true'
          event.currentTarget.setPointerCapture?.(event.pointerId)
        }}
        onPointerMove={(event) => {
          const pan = panRef.current
          if (!pan || pan.pointerId !== event.pointerId) return
          event.preventDefault()
          event.currentTarget.scrollLeft = pan.scrollLeft - (event.clientX - pan.x)
          event.currentTarget.scrollTop = pan.scrollTop - (event.clientY - pan.y)
        }}
        onPointerUp={(event) => {
          if (panRef.current?.pointerId !== event.pointerId) return
          panRef.current = null
          delete event.currentTarget.dataset.panning
          if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId)
        }}
        onPointerCancel={(event) => {
          if (panRef.current?.pointerId !== event.pointerId) return
          panRef.current = null
          delete event.currentTarget.dataset.panning
        }}
        onAuxClick={(event) => { if (event.button === 1) event.preventDefault() }}
      >
        <div ref={layoutRef} className="dbml-neighborhood-dialog__layout">
          <svg className="dbml-neighborhood-connectors" width={routeSize.width} height={routeSize.height} aria-hidden="true">
            {routes.map((route) => <path key={route.key} data-edge-id={route.edgeId} className={activeRelationships.has(route.edgeId) ? 'is-active' : ''} d={route.d} />)}
          </svg>
          <section className="dbml-neighborhood-dialog__side" aria-labelledby={`${titleId}-incoming`}>
            <h3 id={`${titleId}-incoming`}>References this table <span>{incoming.length}</span></h3>
            {incoming.length
              ? incoming.map((table) => <RelatedTable key={table.node.id} table={table} linkedFields={linkedFields.get(table.node.id)} activeRelationships={activeRelationships} onHoverRelationships={handleHoverRelationships} />)
              : <p className="dbml-neighborhood-dialog__empty">{normalizedFilter ? 'No matching incoming tables' : 'No tables reference this table'}</p>}
          </section>
          <section className="dbml-neighborhood-dialog__center" aria-label="Selected table">
            <span className="dbml-neighborhood-dialog__center-label">Selected table</span>
            <TableCard node={neighborhood.selectedTable} central linkedFields={linkedFields.get(neighborhood.selectedTable.id)} activeRelationships={activeRelationships} onHoverRelationships={handleHoverRelationships} />
            <SelfRelationships edges={neighborhood.selfRelationships} table={neighborhood.selectedTable} activeRelationships={activeRelationships} onHover={handleHoverRelationships} onSelect={setSelectedRelationship} />
          </section>
          <section className="dbml-neighborhood-dialog__side" aria-labelledby={`${titleId}-outgoing`}>
            <h3 id={`${titleId}-outgoing`}>This table references <span>{outgoing.length}</span></h3>
            {outgoing.length
              ? outgoing.map((table) => <RelatedTable key={table.node.id} table={table} linkedFields={linkedFields.get(table.node.id)} activeRelationships={activeRelationships} onHoverRelationships={handleHoverRelationships} />)
              : <p className="dbml-neighborhood-dialog__empty">{normalizedFilter ? 'No matching outgoing tables' : 'This table has no references'}</p>}
          </section>
          {!!other.length && <section className="dbml-neighborhood-dialog__other" aria-label="Other linked tables">
            <h3>Other linked tables <span>{other.length}</span></h3>
            <p>One-to-one, many-to-many, or mixed-direction links do not identify a single referencing side.</p>
            <div>{other.map((table) => <RelatedTable key={table.node.id} table={table} linkedFields={linkedFields.get(table.node.id)} activeRelationships={activeRelationships} onHoverRelationships={handleHoverRelationships} />)}</div>
          </section>}
        </div>
      </div>
    </section>
  </div>
}
