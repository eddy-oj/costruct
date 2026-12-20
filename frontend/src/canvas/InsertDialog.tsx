import { FormEvent, useMemo, useState } from 'react'
import { readSafeImageDataUrl } from '../fileSafety'
import type { NodeKind } from '../types'
import { CUSTOM_SHAPES, type CustomShape } from './customShapes'
import { STOCK_ITEMS, type StockItem } from './stockItems'

export interface InsertValue {
  kind: Extract<NodeKind, 'icon' | 'image' | 'code' | 'container' | 'timeline' | 'bpmnContainer'> | 'orgChart' | 'card'
  text: string
  subtitle?: string
  src?: string
  stockItem?: StockItem
  semanticIntent?: 'model_object_placement' | 'canvas_annotation'
  customShape?: CustomShape
  includeDemoItems?: boolean
  participantName?: string
}

const CUSTOM_TYPES: Array<{ kind: InsertValue['kind']; label: string; description: string; defaultText: string }> = [
  { kind: 'card', label: 'Card', description: 'A titled card with a short description and optional links.', defaultText: 'Card title' },
  { kind: 'timeline', label: 'Timeline', description: 'Plan milestones and scheduled work.', defaultText: 'Project timeline' },
  { kind: 'bpmnContainer', label: 'BPMN process map', description: 'Model tasks, events, gateways, flows, pools, lanes, and controls.', defaultText: 'BPMN Process Map' },
  { kind: 'orgChart', label: 'Organisation chart', description: 'Create reusable roles and reporting lines in a top-down structure.', defaultText: 'Organisation chart' },
  { kind: 'code', label: 'Code block', description: 'Add formatted code or technical notes.', defaultText: 'const plan = { ready: true }' },
  { kind: 'image', label: 'Image', description: 'Place an image from your device.', defaultText: 'Image' },
]

export function InsertDialog({ onClose, onInsert, onOpenBpmnImport, onOpenDatabase, onOpenCreateItem }: { onClose: () => void; onInsert: (value: InsertValue) => void; onOpenBpmnImport?: () => void; onOpenDatabase?: () => void; onOpenCreateItem?: () => void }) {
  const [kind, setKind] = useState<InsertValue['kind']>('timeline')
  const [configuring, setConfiguring] = useState(false)
  const [text, setText] = useState('Project timeline')
  const [src, setSrc] = useState<string>()
  const [fileError, setFileError] = useState('')
  const [includeDemoItems, setIncludeDemoItems] = useState(true)
  const [participantName, setParticipantName] = useState('')
  const [subtitle, setSubtitle] = useState('Short description of what this card is about.')
  const [query, setQuery] = useState('')
  const [selectedStock, setSelectedStock] = useState<StockItem | null>(null)
  const normalizedQuery = query.trim().toLowerCase()
  const filteredStock = useMemo(() => STOCK_ITEMS.filter((item) => (
    !normalizedQuery || `${item.label} ${item.category}`.toLowerCase().includes(normalizedQuery)
  )), [normalizedQuery])
  const filteredCustomShapes = useMemo(() => CUSTOM_SHAPES.filter((item) => (
    !normalizedQuery || `${item.label} ${item.category} ${item.description}`.toLowerCase().includes(normalizedQuery)
  )), [normalizedQuery])
  const selectedType = CUSTOM_TYPES.find((item) => item.kind === kind)!

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!configuring) {
      setConfiguring(true)
      return
    }
    if (kind === 'bpmnContainer' && text.trim().localeCompare(participantName.trim(), undefined, { sensitivity: 'accent' }) === 0) {
      setFileError('The primary pool must name who participates, not repeat the process title.')
      return
    }
    onInsert({ kind, text, src, ...(kind === 'timeline' ? { includeDemoItems } : {}), ...(kind === 'bpmnContainer' ? { participantName: participantName.trim() } : {}), ...(kind === 'card' && subtitle.trim() ? { subtitle: subtitle.trim() } : {}) })
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <form className={`insert-dialog insert-catalog${configuring ? ' insert-catalog--configure' : ''}`} role="dialog" aria-modal="true" aria-labelledby="insert-title" onSubmit={submit}>
      <header className="insert-catalog__header">
        <div><h2 id="insert-title">{selectedStock ? `Add ${selectedStock.label}` : configuring ? `Configure ${selectedType.label}` : 'Add to canvas'}</h2><p>{selectedStock ? 'Choose whether this icon is architecture data or canvas-only decoration.' : configuring ? 'Set its content and options before placing it on the canvas.' : 'Choose a stock item or another canvas object.'}</p></div>
        <button type="button" className="insert-catalog__close" aria-label="Close" onClick={onClose}>×</button>
      </header>
      {!configuring && !selectedStock && <label className="insert-catalog__search">Search palette<input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search custom shapes, server, database…" /></label>}
      <div className="insert-catalog__body">
        {selectedStock ? <section className="insert-catalog__configuration-step" aria-labelledby="stock-semantics-title">
          <div className="insert-catalog__configuration-heading">
            <span>{selectedStock.category}</span>
            <h3 id="stock-semantics-title">What should this icon mean?</h3>
            <p>A canvas-only icon can look like an architecture item, so Costruct labels it clearly and never includes it in model relationships.</p>
          </div>
          <div className="insert-types">
            <button type="button" data-testid="stock-as-model-object" onClick={() => onInsert({ kind: 'icon', text: selectedStock.label, stockItem: selectedStock, semanticIntent: 'model_object_placement' })}>
              <strong>Create/place reusable item</strong><small>Creates an Explorer item that can be reused and connected semantically.</small>
            </button>
            <button type="button" data-testid="stock-as-annotation" onClick={() => onInsert({ kind: 'icon', text: selectedStock.label, stockItem: selectedStock, semanticIntent: 'canvas_annotation' })}>
              <strong>Add canvas-only icon</strong><small>Keeps this decoration local to the board with no model-object identity.</small>
            </button>
          </div>
        </section> : configuring ? <section className="insert-catalog__configuration-step" aria-labelledby="insert-configuration-title">
          <div className="insert-catalog__configuration-heading">
            <span>Selected object</span>
            <h3 id="insert-configuration-title">{selectedType.label}</h3>
            <p>{selectedType.description}</p>
          </div>
          <div className="insert-catalog__configure">
            {kind === 'code' ? <label>Code<textarea value={text} onChange={(event) => setText(event.target.value)} /></label> : <label>{kind === 'bpmnContainer' ? 'Process title' : 'Label'}<input value={text} required onChange={(event) => setText(event.target.value)} /></label>}
            {kind === 'card' && <label>Subtitle<textarea aria-label="Card subtitle" rows={2} maxLength={400} value={subtitle} onChange={(event) => setSubtitle(event.target.value)} /><span className="create-item-dialog__field-help">Shown smaller under the title. You can change it later from the Text menu or by double-clicking the card.</span></label>}
            {kind === 'bpmnContainer' && <label>Primary pool — who participates?<input aria-label="Primary pool participant" value={participantName} required onChange={(event) => { setParticipantName(event.target.value); setFileError('') }} /><span className="create-item-dialog__field-help">Name the responsible team, organisation, system, or external participant.</span></label>}
            {kind === 'image' && <label>Image file<input type="file" accept=".png,.jpg,.jpeg,.gif,.webp,image/png,image/jpeg,image/gif,image/webp" onChange={async (event) => {
              const input = event.currentTarget
              const file = input.files?.[0]
              if (!file) return
              setSrc(undefined)
              setFileError('')
              try { setSrc(await readSafeImageDataUrl(file)) }
              catch (reason) { setFileError((reason as Error).message) }
            }} /></label>}
            {fileError && <p role="alert">{fileError}</p>}
            {kind === 'timeline' && <label className="insert-catalog__demo-option">
              <input type="checkbox" checked={includeDemoItems} onChange={(event) => setIncludeDemoItems(event.target.checked)} />
              <span><strong>Include demo activities</strong><small>Add sample tasks, hierarchy, dates, and a milestone.</small></span>
            </label>}
            {kind === 'bpmnContainer' && onOpenBpmnImport && <button type="button" className="bpmn-import-button" onClick={onOpenBpmnImport}>Import BPMN 2.0 file…</button>}
          </div>
        </section> : <>
        {!normalizedQuery && <section aria-labelledby="insert-other-objects">
          <div className="insert-catalog__section-heading"><h3 id="insert-other-objects">Canvas objects</h3><span>Select an object</span></div>
          <div className="insert-types">
            {onOpenCreateItem && <button type="button" className="insert-types__create-item" data-testid="create-item-card" onClick={onOpenCreateItem}>
              <strong>＋ Create item</strong><small>Make a reusable item with its own icon, shape, fill, border, and text colours.</small>
            </button>}
            {CUSTOM_TYPES.map((item) => <button type="button" key={item.kind} className={kind === item.kind ? 'active' : ''} onClick={() => { setKind(item.kind); setText(item.defaultText); setSrc(undefined); setFileError('') }}>
              <strong>{item.label}</strong><small>{item.description}</small>
            </button>)}
            {onOpenDatabase && <button type="button" className="insert-types__database" data-testid="add-database" onClick={onOpenDatabase}>
              <strong>＋ Database</strong><small>Design a canonical model or connect a live PostgreSQL, MySQL, SQLite or SQL Server instance.</small>
            </button>}
          </div>
        </section>}
        {!!filteredCustomShapes.length && <section aria-labelledby="insert-custom-shapes">
          <div className="insert-catalog__section-heading"><h3 id="insert-custom-shapes">Custom shapes</h3><span>{filteredCustomShapes.length} available</span></div>
          <div className="custom-shape-grid">
            {filteredCustomShapes.map((item) => <button
              type="button"
              className="custom-shape-card"
              key={item.key}
              data-testid={`custom-shape-${item.key}`}
              aria-label={`${item.label}, ${item.description}`}
              onClick={() => onInsert({ kind: 'image', text: item.label, src: item.src, customShape: item })}
            >
              <img src={item.src} alt="" />
              <span><strong>{item.label}</strong><small>{item.description}</small></span>
            </button>)}
          </div>
        </section>}
        <section aria-labelledby="insert-stock-items">
          <div className="insert-catalog__section-heading"><h3 id="insert-stock-items">Stock items</h3><span>{filteredStock.length} available</span></div>
          <div className="stock-item-grid">
            {filteredStock.map((item) => <button
              type="button"
              className="stock-item-card"
              key={item.key}
              data-testid={`stock-item-${item.key}`}
              onClick={() => setSelectedStock(item)}
            >
              <span className="stock-item-card__glyph" aria-hidden="true">{item.glyph}</span>
              <span><strong>{item.label}</strong><small>{item.category}</small></span>
            </button>)}
          </div>
          {!filteredStock.length && !filteredCustomShapes.length && <p className="insert-catalog__empty">No palette items match “{query}”.</p>}
        </section>
        </>}
      </div>
      <footer>
        {selectedStock ? <>
          <div><button type="button" className="insert-catalog__back" onClick={() => setSelectedStock(null)}>← Back</button><span>Choose one explicit semantic type above.</span></div>
        </> : configuring ? <>
          <div><button type="button" className="insert-catalog__back" onClick={() => setConfiguring(false)}>← Back</button><span>Next, click the canvas to place it.</span></div>
          <button className="primary-button" disabled={kind === 'image' && !src}>Continue to canvas</button>
        </> : <>
          <div>{onOpenCreateItem && <button type="button" className="insert-catalog__create-item" aria-label="Create item" onClick={onOpenCreateItem}>＋ Create item</button>}<span>Select an object, then configure it.</span></div>
          <button className="primary-button">Choose {selectedType.label}</button>
        </>}
      </footer>
    </form>
  </div>
}
