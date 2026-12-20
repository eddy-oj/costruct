import { useEffect, useId, useRef } from 'react'
import type { CanvasNode } from '../types'
import type { DbmlColumn, DbmlExampleRow } from './domain'
import './DbmlTableInstancesDialog.css'

interface Props {
  table: CanvasNode
  onClose: () => void
  onEdit?: () => void
}

export function DbmlTableInstancesDialog({ table, onClose, onEdit }: Props) {
  const titleId = useId()
  const closeRef = useRef<HTMLButtonElement>(null)
  const dialogRef = useRef<HTMLElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const columns = Array.isArray(table.payload.dbmlColumns) ? table.payload.dbmlColumns as DbmlColumn[] : []
  const rows = Array.isArray(table.payload.dbmlExampleRows)
    ? (table.payload.dbmlExampleRows as DbmlExampleRow[]).filter((row) => row && typeof row === 'object' && row.values && typeof row.values === 'object')
    : []

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])')]
      const first = focusable[0]
      const last = focusable.at(-1)
      if (!first || !last) return
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => { document.removeEventListener('keydown', onKeyDown); previous?.focus() }
  }, [])

  return <div className="dbml-instances-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={dialogRef} className="dbml-instances-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <header className="dbml-instances-dialog__header">
        <div><span>DBML example instances</span><h2 id={titleId}>{String(table.payload.dbmlQualifiedName || table.label.text || 'Table')}</h2><p>{rows.length} example {rows.length === 1 ? 'instance' : 'instances'} · Read-only preview</p></div>
        <button ref={closeRef} type="button" aria-label="Close example instances" onClick={onClose}>×</button>
      </header>
      <div className="dbml-instances-dialog__body">
        {rows.length && columns.length ? <table>
          <thead><tr><th scope="col">#</th>{columns.map((column) => <th key={column.name} scope="col">{column.name}</th>)}</tr></thead>
          <tbody>{rows.map((row, index) => <tr key={row.id || index}><th scope="row">{index + 1}</th>{columns.map((column) => <td key={column.name}>{String(row.values[column.name] ?? '') || <span className="dbml-instances-dialog__empty-cell">—</span>}</td>)}</tr>)}</tbody>
        </table> : <p className="dbml-instances-dialog__empty">{columns.length ? 'No example instances have been added for this table.' : 'This table has no columns to display.'}</p>}
      </div>
      <footer>{onEdit && <button type="button" onClick={onEdit}>Edit example instances</button>}</footer>
    </section>
  </div>
}
