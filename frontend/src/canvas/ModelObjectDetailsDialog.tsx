import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import type { ModelObject } from '../types'
import './ModelObjectDetailsDialog.css'

const typeLabel = (value: string) => ({
  architectureboundary: 'Architecture boundary',
  architecturecomponent: 'Architecture component',
  architectureexternalsystem: 'External architecture system',
}[value] || value.replace(/([a-z])([A-Z])/g, '$1 $2').replaceAll('_', ' '))

const textValue = (value: unknown) => typeof value === 'string' && value.trim() ? value.trim() : ''
const listValue = (value: unknown) => Array.isArray(value)
  ? value.filter((item): item is string => typeof item === 'string' && Boolean(item.trim())).map((item) => item.trim())
  : textValue(value) ? [textValue(value)] : []

const boundaryLabel = (value: unknown) => ({
  platform: 'Platform',
  msp: 'MSP Provider',
  cell: 'Client Cell',
  external: 'External design system',
}[textValue(value)] || textValue(value) || 'Not recorded')

export function ModelObjectDetailsDialog({ item, requestedName, unavailableMessage, onClose, onOpenBoard }: {
  item: ModelObject | null
  requestedName: string
  unavailableMessage?: string
  onClose: () => void
  onOpenBoard: (boardId: string) => boolean
}) {
  const backdropRef = useRef<HTMLDivElement>(null)
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)
  const [navigationMessage, setNavigationMessage] = useState('')
  useEffect(() => {
    previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const backdrop = backdropRef.current
    const siblings = backdrop?.parentElement
      ? [...backdrop.parentElement.children].filter((element) => element !== backdrop) as HTMLElement[]
      : []
    const previousInert = siblings.map((element) => element.hasAttribute('inert'))
    siblings.forEach((element) => element.setAttribute('inert', ''))
    closeRef.current?.focus()
    const closeOnEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      window.removeEventListener('keydown', closeOnEscape)
      siblings.forEach((element, index) => {
        if (!previousInert[index]) element.removeAttribute('inert')
      })
      previousFocusRef.current?.focus()
    }
  }, [onClose])

  const containFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return
    const focusable = [...(dialogRef.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], summary, [tabindex]:not([tabindex="-1"])',
    ) || [])].filter((element) => !element.hasAttribute('inert'))
    if (!focusable.length) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  const metadata = item?.metadata_values || {}
  const summary = textValue(metadata.summary) || textValue(metadata.what_this_is)
  const why = textValue(metadata.why_it_matters)
  const responsibilities = listValue(metadata.responsibilities)
  const retained = listValue(metadata.information_retained)
  const movement = listValue(metadata.allowed_information_flow)
  const prohibited = listValue(metadata.prohibited_behaviour)
  const landscapeBoard = textValue(metadata.service_process_landscape_board_id)
  const dataBoard = textValue(metadata.data_model_board_id)
  const principlesBoard = textValue(metadata.architecture_principles_board_id)
  const overviewBoard = textValue(metadata.project_overview_board_id)
  const designStatus = textValue(metadata.design_status_label) || textValue(metadata.status).replaceAll('_', ' ') || 'Not recorded'
  const verificationStatus = textValue(metadata.verification_status_label) || 'Not recorded'
  const open = (boardId: string) => {
    if (!boardId) return
    if (onOpenBoard(boardId)) {
      onClose()
      return
    }
    setNavigationMessage('That related board is no longer available. Ask the project owner to repair this link.')
  }
  const detailSections = [
    ['Responsibilities', responsibilities],
    ['Information retained here', retained],
    ['Information allowed to enter or leave', movement],
    ['What this must not do', prohibited],
  ] as const

  return <div ref={backdropRef} className="model-object-details-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section ref={dialogRef} className="model-object-details" role="dialog" aria-modal="true" aria-labelledby="model-object-details-title" onKeyDown={containFocus}>
      <header>
        <div><span>{item ? typeLabel(item.object_type) : 'Project item'}</span><h2 id="model-object-details-title">{item?.name || requestedName || 'Item details'}</h2></div>
        <button ref={closeRef} type="button" aria-label="Close item details" onClick={onClose}>×</button>
      </header>
      <div className="model-object-details__body">
        {unavailableMessage ? <div className="model-object-details__notice" role="status"><h3>Details are not available</h3><p>{unavailableMessage}</p></div> : <>
          <section><h3>What this is</h3><p>{summary || 'No further detail is recorded yet.'}</p></section>
          {why && <section><h3>Why it matters</h3><p>{why}</p></section>}
          <dl className="model-object-details__facts">
            <div><dt>Owning boundary</dt><dd>{boundaryLabel(metadata.boundary)}</dd></div>
            <div><dt>Design status</dt><dd>{designStatus}</dd></div>
            <div><dt>Verification status</dt><dd>{verificationStatus}</dd></div>
          </dl>
          {detailSections.map(([heading, values]) => values.length > 0 && <section key={heading}><h3>{heading}</h3><ul>{values.map((value) => <li key={value}>{value}</li>)}</ul></section>)}
          {!summary && !why && detailSections.every(([, values]) => values.length === 0) && <p className="model-object-details__empty">No further detail is recorded yet.</p>}
          <details className="model-object-details__technical">
            <summary>Show technical identifiers and metadata</summary>
            <dl><div><dt>Object type</dt><dd>{item ? typeLabel(item.object_type) : 'Unavailable'}</dd></div><div><dt>Object ID</dt><dd>{item?.id || 'Unavailable'}</dd></div>{item && <div><dt>Last updated</dt><dd>{new Date(item.updated_at).toLocaleString()}</dd></div>}</dl>
          </details>
        </>}
      </div>
      <footer>
        {navigationMessage && <p className="model-object-details__navigation-notice" role="status">{navigationMessage}</p>}
        <div className="model-object-details__related">
          {landscapeBoard && <button className="primary-button" type="button" onClick={() => open(landscapeBoard)}>Explore related services and processes</button>}
          {dataBoard && <button type="button" onClick={() => open(dataBoard)}>Open related data model</button>}
          {principlesBoard && <button type="button" onClick={() => open(principlesBoard)}>Read architecture principles</button>}
          {overviewBoard && <button type="button" onClick={() => open(overviewBoard)}>Back to Project overview</button>}
        </div>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </div>
}
