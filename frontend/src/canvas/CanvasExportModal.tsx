import { canvasExportBoard } from './canvasExportCapture'
import { useEffect, useRef, useState } from 'react'
import type { BoardDocument, BoardSnapshot, Camera } from '../types'
import { canvasDocumentJson, canvasDocumentVsdx, canvasViewportCapturePdf, canvasCaptureSvg, canvasExportFilename, downloadCanvasBlob, type CanvasExportMetadata } from './exportDocument'
import { CANVAS_EXPORT_THEME_BACKGROUNDS, normalizeCanvasExportSettings, type CanvasExportFormat, type CanvasExportSettings } from './exportSettings'
import './CanvasExportModal.css'

interface Props {
  board: BoardDocument
  snapshot: BoardSnapshot
  camera: Camera
  dbmlRelationshipsVisible?: boolean
  viewport?: { width: number; height: number }
  selection: { nodes: Set<string>; edges: Set<string> }
  projectName: string
  author: string
  initialSettings: unknown
  canCreateVersion: boolean
  onCreateVersion: () => Promise<string>
  onSaveSettings: (settings: CanvasExportSettings) => Promise<void> | void
  onCaptureViewport: (settings: CanvasExportSettings) => Promise<Blob>
  onRevealNode?: (nodeId: string) => void
  onClose: () => void
}

const FORMATS: Array<{ id: CanvasExportFormat; label: string; detail: string }> = [
  { id: 'png', label: 'PNG', detail: 'Raster image' },
  { id: 'pdf', label: 'PDF', detail: 'Print-ready document' },
  { id: 'svg', label: 'SVG', detail: 'Canvas snapshot' },
  { id: 'vsdx', label: 'VSDX', detail: 'Editable in Visio' },
  { id: 'json', label: 'JSON', detail: 'Costruct data archive' },
]

export function CanvasExportModal({ board, snapshot, camera, dbmlRelationshipsVisible = false, viewport, onCaptureViewport, selection, projectName, author, initialSettings, canCreateVersion, onCreateVersion, onSaveSettings, onRevealNode, onClose }: Props) {
  const [settings, setSettings] = useState(() => normalizeCanvasExportSettings(initialSettings))
  const [createVersion, setCreateVersion] = useState(canCreateVersion)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const saveSettingsRef = useRef(onSaveSettings)
  const readyToAutosaveRef = useRef(false)
  const patch = (next: Partial<CanvasExportSettings>) => setSettings((current) => ({ ...current, ...next }))
  const patchTheme = (theme: CanvasExportSettings['theme']) => patch({ theme, png: { ...settings.png, background: CANVAS_EXPORT_THEME_BACKGROUNDS[theme] } })
  const persistAndClose = () => {
    void Promise.resolve(saveSettingsRef.current(settings)).catch(() => undefined)
    onClose()
  }
  useEffect(() => { saveSettingsRef.current = onSaveSettings }, [onSaveSettings])
  useEffect(() => {
    if (!readyToAutosaveRef.current) { readyToAutosaveRef.current = true; return }
    const timeout = window.setTimeout(() => { void Promise.resolve(saveSettingsRef.current(settings)).catch(() => undefined) }, 500)
    return () => window.clearTimeout(timeout)
  }, [settings])
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape' && !busy) persistAndClose() }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [busy, settings, onClose])

  const inventory = settings.scope === 'selection' && !selection.nodes.size && !selection.edges.size
    ? [] : Object.values(canvasExportBoard(board, selection, settings.scope).nodes)

  const exportDocument = async () => {
    setBusy(true); setError('')
    try {
      const createdAt = new Date()
      const version = createVersion && canCreateVersion ? await onCreateVersion() : undefined
      const metadata: CanvasExportMetadata = { projectName, boardName: board.name, author, version, createdAt }
      const input = { board, snapshot, camera, dbmlRelationshipsVisible, viewport, selection, settings, metadata }
      const capture = ['png', 'pdf', 'svg'].includes(settings.format) ? await onCaptureViewport(settings) : null
      const blob = settings.format === 'png' ? capture!
        : settings.format === 'pdf' ? await canvasViewportCapturePdf(capture!, input)
          : settings.format === 'svg' ? await canvasCaptureSvg(capture!, input)
            : settings.format === 'vsdx' ? canvasDocumentVsdx(input) : canvasDocumentJson(input)
      await onSaveSettings(settings)
      downloadCanvasBlob(blob, canvasExportFilename(settings, metadata))
      onClose()
    } catch (caught) { setError((caught as Error).message || 'The export could not be created.') }
    finally { setBusy(false) }
  }

  return <div className="canvas-export-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) persistAndClose() }}>
    <section className="canvas-export-modal" role="dialog" aria-modal="true" aria-labelledby="canvas-export-title">
      <header><div className="canvas-export-modal__mark">⇩</div><div><small>Canvas document</small><h2 id="canvas-export-title">Export {board.name}</h2><p>Choose a document format, canvas scope, and reusable project output settings.</p></div><button type="button" aria-label="Close export dialog" disabled={busy} onClick={persistAndClose}>×</button></header>
      <div className="canvas-export-modal__body">
        <fieldset className="canvas-export-formats"><legend>Format</legend>{FORMATS.map((format) => <button key={format.id} type="button" className={settings.format === format.id ? 'active' : ''} aria-pressed={settings.format === format.id} onClick={() => patch({ format: format.id })}><strong>{format.label}</strong><small>{format.detail}</small></button>)}</fieldset>
        <div className="canvas-export-grid">
          <section><h3>Canvas</h3><label>Scope<select value={settings.scope} onChange={(event) => patch({ scope: event.target.value as CanvasExportSettings['scope'] })}><option value="full">Full canvas (includes offscreen objects)</option><option value="viewport">Current view</option><option value="selection">Selection</option></select></label><label>Export theme<select value={settings.theme} onChange={(event) => patchTheme(event.target.value as CanvasExportSettings['theme'])}><option value="light">Light</option><option value="dark">Dark</option></select></label><label className="canvas-export-check"><input type="checkbox" checked={settings.showGrid} onChange={(event) => patch({ showGrid: event.target.checked })}/> Show grid in export</label><p className="canvas-export-help">Hidden objects and hidden layers are excluded. Full canvas includes objects outside your current view.</p>{settings.scope === 'selection' && selection.nodes.size + selection.edges.size === 0 && <p className="canvas-export-warning">Select at least one canvas object, or the export will be empty.</p>}</section>
          {settings.format === 'png' && <section><h3>PNG</h3><label>Resolution<select value={settings.png.resolution} onChange={(event) => patch({ png: { ...settings.png, resolution: Number(event.target.value) as CanvasExportSettings['png']['resolution'] } })}><option value="1">1×</option><option value="2">2×</option><option value="3">3×</option><option value="4">4×</option><option value="8">8×</option><option value="10">10×</option></select></label><label className="canvas-export-check"><input type="checkbox" checked={settings.png.transparent} onChange={(event) => patch({ png: { ...settings.png, transparent: event.target.checked } })}/> Transparent background</label><label>Background<input type="color" disabled={settings.png.transparent} value={settings.png.background} onChange={(event) => patch({ png: { ...settings.png, background: event.target.value } })}/></label>{settings.png.resolution >= 8 && <p className="canvas-export-warning">Very high resolutions can take longer and use substantial browser memory.</p>}</section>}
          {settings.format === 'pdf' && <section><h3>PDF</h3><label>PDF quality<select value={settings.pdf.resolution} onChange={(event) => patch({ pdf: { ...settings.pdf, resolution: Number(event.target.value) as CanvasExportSettings['pdf']['resolution'] } })}><option value="2">Standard (2×)</option><option value="4">Print quality (4×)</option><option value="8">High detail (8×)</option></select></label><label>Page size<select value={settings.pdf.pageSize} onChange={(event) => patch({ pdf: { ...settings.pdf, pageSize: event.target.value as CanvasExportSettings['pdf']['pageSize'] } })}><option value="a4">A4</option><option value="a3">A3</option><option value="letter">Letter</option><option value="full">Full document size</option></select></label><label>Orientation<select value={settings.pdf.orientation} disabled={settings.pdf.pageSize === 'full'} onChange={(event) => patch({ pdf: { ...settings.pdf, orientation: event.target.value as CanvasExportSettings['pdf']['orientation'] } })}><option value="landscape">Landscape</option><option value="portrait">Portrait</option></select></label><label>Layout<select value={settings.pdf.layout} disabled={settings.pdf.pageSize === 'full'} onChange={(event) => patch({ pdf: { ...settings.pdf, layout: event.target.value as CanvasExportSettings['pdf']['layout'] } })}><option value="fit">Fit to page</option><option value="tiled">Tile across pages</option></select></label><p className="canvas-export-help">Uses the same rendering as the canvas. Choose a higher quality for sharper printed images.</p></section>}
          {settings.format !== 'png' && settings.format !== 'pdf' && <section><h3>{settings.format.toUpperCase()}</h3><p className="canvas-export-help">{settings.format === 'vsdx' ? 'Editable shapes for Microsoft Visio. Fonts and layout may differ; choose PNG, PDF or SVG to preserve the canvas appearance.' : settings.format === 'json' ? 'Includes board geometry, styles, timeline data, and export metadata.' : 'Embeds the canvas image in an SVG document, preserving its exact appearance.'}</p></section>}
        </div>
        {onRevealNode && <details className="canvas-export-inventory"><summary>Review canvas objects ({inventory.length})</summary><p>Full canvas includes objects outside the current view. Choose an object to show and select it on the canvas, where you can edit or delete it.</p><ul>{inventory.map((node) => <li key={node.id}><button type="button" data-export-node-id={node.id} aria-label={`Show ${node.node_type === 'rect' ? 'rectangle' : node.node_type}: ${node.label.text || 'Untitled'} on canvas`} onClick={() => {
          void Promise.resolve(saveSettingsRef.current(settings)).catch(() => undefined)
          onRevealNode(node.id)
        }}><span>{node.label.text || 'Untitled'}</span><small>{node.node_type === 'rect' ? 'Rectangle' : node.node_type}</small></button></li>)}</ul></details>}
        <section className="canvas-export-document"><h3>Document details</h3><div><label>Date format<select value={settings.document.dateFormat} onChange={(event) => patch({ document: { ...settings.document, dateFormat: event.target.value as CanvasExportSettings['document']['dateFormat'] } })}><option value="DD-MMM-YYYY">DD-MMM-YYYY</option><option value="YYYY-MM-DD">YYYY-MM-DD</option><option value="locale">System locale</option></select></label><label className="canvas-export-filename">Filename pattern<input aria-label="Filename pattern" value={settings.document.filename} onChange={(event) => patch({ document: { ...settings.document, filename: event.target.value } })}/><small>Tokens: {'{project}'} {'{board}'} {'{date}'} {'{time}'} {'{version}'} {'{author}'}</small></label></div><div className="canvas-export-options">{canCreateVersion && <label><input type="checkbox" checked={createVersion} onChange={(event) => setCreateVersion(event.target.checked)}/> Create a project version first</label>}</div></section>
        <details className="canvas-export-advanced"><summary>Advanced</summary><div><label className="canvas-export-check"><input type="checkbox" checked={settings.disableEdgeAnimation} onChange={(event) => patch({ disableEdgeAnimation: event.target.checked })}/> Disable edge animation in exported output</label><p>Exports edges as static without changing their animation on the live canvas.</p></div></details>
        {error && <p className="canvas-export-error" role="alert">{error}</p>}
      </div>
      <footer><span>Settings are saved for this project.</span><div><button type="button" disabled={busy} onClick={persistAndClose}>Cancel</button><button type="button" className="canvas-export-confirm" disabled={busy} onClick={() => void exportDocument()}>{busy ? 'Preparing…' : `Export ${settings.format.toUpperCase()}`}</button></div></footer>
    </section>
  </div>
}
