import { useEffect, useRef, useState, type DragEvent } from 'react'
import type { BpmnImportErrorPolicy, BpmnImportPreview, BpmnImportView, BpmnImportViewSelection, BpmnOfflineImport } from '../api'
import { readSafeBpmnDependencyXml, readSafeBpmnXml, readSafeDrawioXml } from '../fileSafety'
import type { BoardDocument, BpmnValidationFinding, BpmnValidationReport, ID } from '../types'
import { parseDrawioVisualXml, type BpmnImportReport as LegacyBpmnImportReport } from './bpmnImport'
import { buildBpmnImportCatalog } from './bpmnImportCatalog'

export type BpmnImportDestination = 'canvas' | 'existing' | 'new'
export type BpmnImportKind = 'canonical' | 'legacy_drawio_visual'

export interface BpmnImportRequest {
  kind: BpmnImportKind
  xml: string
  fileName: string
  preview?: BpmnImportPreview
  errorPolicy?: BpmnImportErrorPolicy
  selection?: BpmnImportViewSelection
  imports?: BpmnOfflineImport[]
  legacyReport?: LegacyBpmnImportReport
  destination: BpmnImportDestination
  targetBoardId?: ID
  newPageName?: string
}

export interface BpmnImportCompletion {
  kind: BpmnImportKind
  boardId: ID
  pageName: string
  preview?: BpmnImportPreview
  legacyReport?: LegacyBpmnImportReport
  definitionId?: ID
}

type ImportPreview =
  | { kind: 'canonical'; xml: string; fileName: string; imports: BpmnOfflineImport[]; preview: BpmnImportPreview }
  | { kind: 'legacy_drawio_visual'; xml: string; fileName: string; legacyReport: LegacyBpmnImportReport }

function viewLabel(view: BpmnImportView, index: number) {
  const process = view.projection_scope === 'collaboration'
    ? (view.collaboration_name || view.collaboration_xml_id || `Collaboration ${index + 1}`)
    : (view.process_name || view.primary_participant_name || view.process_xml_id || `Process ${index + 1}`)
  const diagram = view.diagram_name || view.diagram_xml_id || `Diagram ${index + 1}`
  return `${process} · ${diagram}`
}

function canonicalFindings(preview: BpmnImportPreview) {
  const reports = [
    preview.validation_report.source_xml,
    preview.validation_report.semantic,
    preview.validation_report.projected_canvas,
    preview.validation_report.canonical_xml,
  ]
    .filter((report): report is BpmnValidationReport => Boolean(report))
  const acceptedCodes = new Set(preview.accepted_error_codes)
  const findings = [...new Map(reports.flatMap((report) => report.findings).map((finding) => {
    const effectiveFinding: BpmnValidationFinding = finding.severity === 'error' && acceptedCodes.has(finding.code)
      ? { ...finding, severity: 'warning' }
      : finding
    return [
      `${effectiveFinding.severity}:${effectiveFinding.code}:${effectiveFinding.message}:${effectiveFinding.element_refs.join(',')}`,
      effectiveFinding,
    ] as const
  })).values()]
  if (preview.validation_report.parse_error && !findings.some((finding) => finding.message === preview.validation_report.parse_error)) {
    findings.push({
      code: 'bpmn_import_not_lossless', severity: 'error', message: preview.validation_report.parse_error,
      element_refs: [], suggested_fix: 'Check that every imported element can be represented without losing its BPMN meaning.', data: {},
    })
  }
  return findings
}

function CanonicalWarningRollup({ preview }: { preview: BpmnImportPreview }) {
  const findings = canonicalFindings(preview)
  if (!findings.length) return null
  const errors = findings.filter((finding) => finding.severity === 'error').length
  const label = errors
    ? `${errors} error${errors === 1 ? '' : 's'}`
    : `${findings.length} warning${findings.length === 1 ? '' : 's'}`
  return <details className="bpmn-import-warning-line">
    <summary>{label}</summary>
    <div className="bpmn-import-warning-line__details">{findings.map((finding, index) => <article key={`${finding.severity}:${finding.code}:${index}`}>
      <strong>{finding.message}</strong>
      {finding.suggested_fix && <p>{finding.suggested_fix}</p>}
      {finding.element_refs.length > 0 && <small>Affected: {finding.element_refs.join(', ')}</small>}
    </article>)}</div>
  </details>
}

function LegacyImportReport({ report, completed = false }: { report: LegacyBpmnImportReport; completed?: boolean }) {
  const notes = report.issues.reduce((total, issue) => total + issue.count, 0)
  return <details className="bpmn-import-warning-line" aria-label={completed ? 'Draw.io visual import completion report' : 'Draw.io visual import preview report'}>
    <summary>{report.elementCount} shapes · {report.flowCount} connectors{notes ? ` · ${notes} notes` : ''}</summary>
    <div className="bpmn-import-warning-line__details">
      {report.issues.map((issue) => <article key={`${issue.severity}:${issue.code}`}>
        <strong>{issue.title}{issue.count > 1 ? ` (${issue.count})` : ''}</strong>
        <p>{issue.message}</p>
        {issue.examples.length > 0 && <small>Examples: {issue.examples.join(', ')}</small>}
      </article>)}
      <article><small>Draw.io content is imported as visual shapes, not as a canonical BPMN definition.</small></article>
    </div>
  </details>
}

function ErrorDisclosure({ message, report }: { message: string; report: BpmnValidationReport | null }) {
  const findings = report?.findings || []
  const count = Math.max(1, findings.length)
  return <details className="bpmn-import-warning-line">
    <summary>{count} error{count === 1 ? '' : 's'}</summary>
    <div className="bpmn-import-warning-line__details">
      {findings.length ? findings.map((finding, index) => <article key={`${finding.code}:${index}`}>
        <strong>{finding.message}</strong>
        {finding.suggested_fix && <p>{finding.suggested_fix}</p>}
      </article>) : <article><strong>{message}</strong></article>}
    </div>
  </details>
}

function importPreviewFromError(error: unknown): BpmnImportPreview | null {
  if (!error || typeof error !== 'object') return null
  const detail = (error as { body?: { detail?: unknown } }).body?.detail
  if (!detail || typeof detail !== 'object') return null
  const candidate = (detail as { preview?: unknown }).preview || detail
  if (!candidate || typeof candidate !== 'object') return null
  const typed = candidate as Partial<BpmnImportPreview>
  if (typeof typed.valid !== 'boolean' || typeof typed.supported_for_commit !== 'boolean'
    || !typed.validation_report || !Array.isArray(typed.blocker_codes)) return null
  return typed as BpmnImportPreview
}

function validationReportFromError(error: unknown): BpmnValidationReport | null {
  if (!error || typeof error !== 'object') return null
  const detail = (error as { body?: { detail?: unknown } }).body?.detail
  if (!detail || typeof detail !== 'object') return null
  const preview = importPreviewFromError(error)
  const reportContainer = preview?.validation_report || detail
  const candidate = (reportContainer as { validation_report?: unknown; report?: unknown }).validation_report
    || (detail as { report?: unknown }).report
    || reportContainer
  if (!candidate || typeof candidate !== 'object') return null
  const direct = Array.isArray((candidate as BpmnValidationReport).findings)
    ? candidate
    : (candidate as { source_xml?: unknown }).source_xml
  if (!direct || typeof direct !== 'object' || !Array.isArray((direct as BpmnValidationReport).findings)) return null
  return direct as BpmnValidationReport
}

function isDrawioXml(xml: string) {
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  return document.documentElement?.localName === 'mxfile'
}

export function BpmnImportModal({
  board, boards, currentBoardId, canCreatePage, completion, initialFile, onClose, onPreview, onCommit, onOpenPage,
}: {
  board: BoardDocument
  boards: Array<{ id: ID; name: string }>
  currentBoardId: ID
  canCreatePage: boolean
  completion?: BpmnImportCompletion | null
  initialFile?: File | null
  onClose: () => void
  onPreview: (xml: string, fileName: string, selection?: BpmnImportViewSelection, imports?: BpmnOfflineImport[], errorPolicy?: BpmnImportErrorPolicy) => Promise<BpmnImportPreview>
  onCommit: (request: BpmnImportRequest) => Promise<BpmnImportCompletion | null>
  onOpenPage: (boardId: ID) => void
}) {
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [rejectedReport, setRejectedReport] = useState<BpmnValidationReport | null>(null)
  const [result, setResult] = useState<BpmnImportCompletion | null>(completion || null)
  const [destination, setDestination] = useState<BpmnImportDestination>('canvas')
  const otherBoards = boards.filter((candidate) => candidate.id !== currentBoardId)
  const [targetBoardId, setTargetBoardId] = useState(otherBoards[0]?.id || '')
  const resolvedTargetBoardId = targetBoardId || otherBoards[0]?.id || ''
  const [newPageName, setNewPageName] = useState('Imported BPMN process')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [fileDragDepth, setFileDragDepth] = useState(0)
  const [dependencyFiles, setDependencyFiles] = useState<File[]>([])
  const initialFileHandledRef = useRef<File | null>(null)

  const readCanonicalFile = async (file: File) => {
    setError(''); setPreview(null); setRejectedReport(null); setBusy(true)
    try {
      const xml = await readSafeBpmnXml(file)
      if (isDrawioXml(xml)) throw new Error('This is a Draw.io file. Use the separate legacy visual import below.')
      const sources = await Promise.all(dependencyFiles.map(async (dependency) => ({
        name: dependency.name,
        relativePath: (dependency as File & { webkitRelativePath?: string }).webkitRelativePath || undefined,
        xml: await readSafeBpmnDependencyXml(dependency),
      })))
      const imports = buildBpmnImportCatalog(xml, sources)
      const serverPreview = await onPreview(xml, file.name, undefined, imports.length ? imports : undefined, 'allow_errors')
      setPreview({ kind: 'canonical', xml, fileName: file.name, imports, preview: serverPreview })
      setNewPageName((serverPreview.suggested_name || file.name.replace(/\.(bpmn|xml)$/i, '') || 'Imported BPMN process').slice(0, 200))
    } catch (caught) {
      setRejectedReport(validationReportFromError(caught))
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!initialFile || initialFileHandledRef.current === initialFile) return
    initialFileHandledRef.current = initialFile
    void readCanonicalFile(initialFile)
  }, [initialFile])

  const handleCanonicalFileDrag = (event: DragEvent<HTMLElement>, phase: 'enter' | 'over' | 'leave' | 'drop') => {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault()
    event.stopPropagation()
    if (phase === 'enter') {
      if (!busy) setFileDragDepth((depth) => depth + 1)
      return
    }
    if (phase === 'leave') {
      setFileDragDepth((depth) => Math.max(0, depth - 1))
      return
    }
    if (phase === 'over') {
      event.dataTransfer.dropEffect = 'copy'
      return
    }
    setFileDragDepth(0)
    if (busy) return
    const files = Array.from(event.dataTransfer.files)
    if (files.length !== 1) {
      setPreview(null)
      setRejectedReport(null)
      setError('Drop one BPMN file at a time.')
      return
    }
    void readCanonicalFile(files[0])
  }

  const readDrawioFile = async (file: File) => {
    setError(''); setPreview(null); setRejectedReport(null); setBusy(true)
    try {
      const xml = await readSafeDrawioXml(file)
      if (!isDrawioXml(xml)) throw new Error('Choose a Draw.io `.drawio` file here. Standard BPMN XML belongs in the server-validated import above.')
      const parsed = parseDrawioVisualXml(xml, { board, centerX: 0, centerY: 0 })
      setPreview({ kind: 'legacy_drawio_visual', xml, fileName: file.name, legacyReport: parsed.report })
      setNewPageName((parsed.process.label.text || file.name.replace(/\.drawio$/i, '') || 'Imported visual process').slice(0, 200))
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const chooseCanonicalView = async (viewToken: string) => {
    if (!preview || preview.kind !== 'canonical') return
    setBusy(true); setError(''); setRejectedReport(null)
    try {
      const selection = { view_token: viewToken }
      const selected = preview.preview.error_policy === 'strict'
        ? await onPreview(preview.xml, preview.fileName, selection, preview.imports)
        : await onPreview(preview.xml, preview.fileName, selection, preview.imports, preview.preview.error_policy)
      setPreview({ ...preview, preview: selected })
      setNewPageName((selected.suggested_name || newPageName).slice(0, 200))
    } catch (caught) {
      setRejectedReport(validationReportFromError(caught))
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const canonicalViewMissing = Boolean(
    preview?.kind === 'canonical'
    && preview.preview.supported_for_commit
    && !preview.preview.selected_view,
  )
  const canCommit = Boolean(preview && (
    preview.kind === 'legacy_drawio_visual'
    || (preview.preview.supported_for_commit && preview.preview.selected_view)
  ))

  const resetToChoose = () => {
    setPreview(null)
    setRejectedReport(null)
    setResult(null)
    setError('')
    setFileDragDepth(0)
  }

  const submit = async () => {
    if (!preview || !canCommit) return
    if (destination === 'existing' && !resolvedTargetBoardId) return setError('Choose an existing page for this import.')
    if (destination === 'new' && !newPageName.trim()) return setError('Enter a name for the new page.')
    setBusy(true); setError('')
    try {
      const completed = await onCommit({
        ...preview,
        preview: preview.kind === 'canonical' ? preview.preview : undefined,
        errorPolicy: preview.kind === 'canonical' ? preview.preview.error_policy : undefined,
        selection: preview.kind === 'canonical' && preview.preview.selected_view
          ? { view_token: preview.preview.selected_view.view_token }
          : undefined,
        imports: preview.kind === 'canonical' ? preview.imports : undefined,
        legacyReport: preview.kind === 'legacy_drawio_visual' ? preview.legacyReport : undefined,
        destination,
        targetBoardId: destination === 'existing' ? resolvedTargetBoardId : undefined,
        newPageName: destination === 'new' ? newPageName.trim() : undefined,
      })
      if (completed) setResult(completed)
    } catch (caught) {
      const serverPreview = importPreviewFromError(caught)
      if (serverPreview && preview.kind === 'canonical') {
        setPreview({ ...preview, preview: serverPreview })
        setError('The server rechecked the file and stopped the import. Review the validation findings below; nothing was changed.')
      } else {
        setRejectedReport(validationReportFromError(caught))
        setError((caught as Error).message)
      }
    } finally {
      setBusy(false)
    }
  }

  const hardFailure = !busy && !result && Boolean(
    (!preview && error)
    || (preview?.kind === 'canonical' && !preview.preview.supported_for_commit),
  )
  const ready = !busy && !result && Boolean(preview) && !hardFailure

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section
      className={`bpmn-import-modal${fileDragDepth ? ' bpmn-import-modal--file-drag-over' : ''}`}
      role="dialog"
      aria-modal="true"
      aria-labelledby="bpmn-import-title"
      onDragEnter={(event) => handleCanonicalFileDrag(event, 'enter')}
      onDragOver={(event) => handleCanonicalFileDrag(event, 'over')}
      onDragLeave={(event) => handleCanonicalFileDrag(event, 'leave')}
      onDrop={(event) => handleCanonicalFileDrag(event, 'drop')}
    >
      <header className="bpmn-dialog__header"><div><span>{result?.kind === 'legacy_drawio_visual' ? 'Legacy visual import' : 'BPMN 2.0'}</span><h2 id="bpmn-import-title">Import BPMN process</h2></div><button type="button" aria-label="Close BPMN import" disabled={busy} onClick={onClose}>×</button></header>
      {result ? <>
        <div className="bpmn-import-complete"><strong>Imported into {result.pageName}</strong><p>{result.kind === 'canonical' ? 'The canonical definition and its canvas view were saved together.' : 'The Draw.io shapes were added as a legacy visual diagram.'}</p></div>
        <footer><button type="button" onClick={onClose}>Done</button>{result.boardId !== currentBoardId && <button type="button" className="primary-button" onClick={() => onOpenPage(result.boardId)}>Open page</button>}</footer>
      </> : busy ? <div className="bpmn-import-loading" role="status"><span aria-hidden="true" />Checking the BPMN file…</div> : hardFailure ? <>
        <div className="bpmn-import-body bpmn-import-body--failure">
          <div className="bpmn-import-ready-heading"><button type="button" className="bpmn-import-back" onClick={resetToChoose}>← Back</button><strong>{preview?.fileName || 'BPMN file'}</strong></div>
          {preview?.kind === 'canonical' && <CanonicalWarningRollup preview={preview.preview} />}
          {preview?.kind !== 'canonical' && <ErrorDisclosure message={error || 'The file is malformed, unsafe, or exceeds the import limits.'} report={rejectedReport} />}
        </div>
      </> : ready ? <>
        <div className="bpmn-import-body">
          <div className="bpmn-import-ready-heading"><button type="button" className="bpmn-import-back" onClick={resetToChoose}>← Back</button><strong>{preview?.fileName}</strong></div>
          {preview?.kind === 'canonical' && preview.preview.available_views.length > 1 && <label className="bpmn-import-view-choice">
            BPMN diagram view
            <select
              aria-label="BPMN diagram view"
              value={preview.preview.selected_view?.view_token || ''}
              disabled={busy}
              onChange={(event) => void chooseCanonicalView(event.target.value)}
            >
              {!preview.preview.selected_view && <option value="" disabled>Choose a process and diagram view…</option>}
              {preview.preview.available_views.map((view, index) => <option key={view.view_token} value={view.view_token}>{viewLabel(view, index)}</option>)}
            </select>
          </label>}
          {preview?.kind === 'canonical' && <CanonicalWarningRollup preview={preview.preview} />}
          {preview?.kind === 'legacy_drawio_visual' && <LegacyImportReport report={preview.legacyReport} />}
          {canonicalViewMissing && <p className="bpmn-import-error" role="alert">No drawable BPMN diagram view was found.</p>}
          {canCommit && <fieldset className="bpmn-import-destination"><legend>Where should this process go?</legend>
            <label><input type="radio" name="bpmn-destination" checked={destination === 'canvas'} onChange={() => setDestination('canvas')} /><span><strong>This canvas</strong></span></label>
            <label className={!otherBoards.length ? 'disabled' : ''}><input type="radio" name="bpmn-destination" checked={destination === 'existing'} disabled={!otherBoards.length} onChange={() => setDestination('existing')} /><span><strong>Existing page</strong></span></label>
            {destination === 'existing' && <select aria-label="Existing page" value={resolvedTargetBoardId} onChange={(event) => setTargetBoardId(event.target.value)}>{otherBoards.map((candidate) => <option key={candidate.id} value={candidate.id}>{candidate.name}</option>)}</select>}
            <label className={!canCreatePage ? 'disabled' : ''}><input type="radio" name="bpmn-destination" checked={destination === 'new'} disabled={!canCreatePage} onChange={() => setDestination('new')} /><span><strong>New page</strong></span></label>
            {destination === 'new' && <label className="bpmn-import-new-page">Page name<input aria-label="New page name" value={newPageName} maxLength={200} onChange={(event) => setNewPageName(event.target.value)} /></label>}
          </fieldset>}
          {error && <p className="bpmn-import-error" role="alert">{error}</p>}
        </div>
        <footer><button type="button" className="primary-button" disabled={!canCommit} onClick={() => void submit()}>{destination === 'canvas' ? 'Click to place' : 'Import process'}</button></footer>
      </> : <>
        <div className="bpmn-import-body">
          <label className="bpmn-import-dropzone">Choose or drop a BPMN 2.0 file
            <span>`.bpmn` or `.xml`, up to 2 MB</span>
            <input aria-label="BPMN file" type="file" accept=".bpmn,.xml,application/xml,text/xml,application/bpmn+xml" onChange={(event) => {
              const file = event.target.files?.[0]
              if (file) void readCanonicalFile(file)
              event.target.value = ''
            }} />
          </label>
          <details className="bpmn-import-advanced">
            <summary>Advanced import options</summary>
            <label>Referenced BPMN or schema files
              <span>{dependencyFiles.length ? `${dependencyFiles.length} file${dependencyFiles.length === 1 ? '' : 's'} selected` : 'Optional: .bpmn, .xml, .xsd, or .wsdl'}</span>
              <input aria-label="BPMN dependency files" type="file" accept=".bpmn,.xml,.xsd,.wsdl,application/xml,text/xml,application/bpmn+xml,application/wsdl+xml" multiple onChange={(event) => setDependencyFiles(Array.from(event.target.files || []))} />
            </label>
            <label>Legacy Draw.io visual file
              <span>Visual shapes only; does not create a canonical BPMN definition</span>
              <input aria-label="Draw.io visual file" type="file" accept=".drawio,application/vnd.jgraph.mxfile" onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) void readDrawioFile(file)
                event.target.value = ''
              }} />
            </label>
          </details>
          {error && <p className="bpmn-import-error" role="alert">{error}</p>}
        </div>
        <footer><button type="button" onClick={onClose}>Cancel</button></footer>
      </>}
    </section>
  </div>
}
