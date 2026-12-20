import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS } from './xlsx'
import type { TimelineXlsxExportSettings } from './xlsx'

interface Props {
  timelineName: string
  onClose: () => void
  onExport: (settings: TimelineXlsxExportSettings) => void
}

export function TimelineExportModal({ timelineName, onClose, onExport }: Props) {
  const [settings, setSettings] = useState<TimelineXlsxExportSettings>({ ...DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS })
  const exportButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    exportButtonRef.current?.focus()
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return createPortal(<div className="timeline-export-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget) onClose()
  }}>
    <section className="timeline-export-modal" role="dialog" aria-modal="true" aria-labelledby="timeline-export-title">
      <header>
        <span className="timeline-export-modal__mark" aria-hidden="true">⇩</span>
        <div>
          <span>Excel export</span>
          <h2 id="timeline-export-title">Export {timelineName}</h2>
          <p>Choose how the timeline will be formatted in the workbook.</p>
        </div>
        <button type="button" aria-label="Close export settings" onClick={onClose}>×</button>
      </header>

      <div className="timeline-export-settings">
        <fieldset>
          <legend>Header style</legend>
          <p>Applied to every heading cell in the first row.</p>
          <div className="timeline-export-colours">
            <label><span>Background</span><span className="timeline-export-colour-input"><input aria-label="Header background colour" type="color" value={settings.headerBackgroundColor} onChange={(event) => setSettings((current) => ({ ...current, headerBackgroundColor: event.target.value }))} /><code>{settings.headerBackgroundColor.toUpperCase()}</code></span></label>
            <label><span>Text</span><span className="timeline-export-colour-input"><input aria-label="Header text colour" type="color" value={settings.headerTextColor} onChange={(event) => setSettings((current) => ({ ...current, headerTextColor: event.target.value }))} /><code>{settings.headerTextColor.toUpperCase()}</code></span></label>
          </div>
          <div className="timeline-export-preview" style={{ backgroundColor: settings.headerBackgroundColor, color: settings.headerTextColor }}><span>Activity</span><span>Start</span><span>Finish</span></div>
        </fieldset>

        <fieldset>
          <legend>Assignments</legend>
          <p>Choose whether responsibilities share one column or are exported as RACI columns.</p>
          <label className="timeline-export-choice"><input type="radio" name="assignment-layout" value="combined" checked={settings.assignmentLayout === 'combined'} onChange={() => setSettings((current) => ({ ...current, assignmentLayout: 'combined' }))} /><span><strong>Combined column</strong><small>One Assignments column with each person and responsibility.</small></span></label>
          <label className="timeline-export-choice"><input type="radio" name="assignment-layout" value="separate" checked={settings.assignmentLayout === 'separate'} onChange={() => setSettings((current) => ({ ...current, assignmentLayout: 'separate' }))} /><span><strong>Separate RACI columns</strong><small>Responsible, Accountable, Consulted, and Informed.</small></span></label>
        </fieldset>

        <fieldset>
          <legend>Dependencies</legend>
          <p>Predecessors are exported as comma-separated Outline IDs. The relationship and lag follow each ID, for example <code>1 FS+2d, 2.1 SS-1d</code>. Import resolves these IDs and rebuilds the dependency links automatically.</p>
        </fieldset>
      </div>

      <footer>
        <span>The first row will remain frozen and filterable.</span>
        <div><button type="button" onClick={onClose}>Cancel</button><button ref={exportButtonRef} type="button" className="timeline-export-confirm" onClick={() => onExport(settings)}>Export XLSX</button></div>
      </footer>
    </section>
  </div>, document.body)
}
