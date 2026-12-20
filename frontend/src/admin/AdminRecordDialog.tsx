import { useEffect, useRef } from 'react'
export function AdminRecordDialog({ record, onClose }: { record: Record<string, unknown>; onClose: () => void }) {
  const ref = useRef<HTMLElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    ref.current?.focus()
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeRef.current()
      if (event.key === 'Tab') { event.preventDefault(); ref.current?.querySelector('button')?.focus() }
    }
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('keydown', key); opener?.focus() }
  }, [])
  return <div className="admin-record-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}><section ref={ref} tabIndex={-1} className="admin-record-dialog" role="dialog" aria-modal="true" aria-labelledby="admin-record-title"><header><h2 id="admin-record-title">Record details</h2><button onClick={onClose}>Close</button></header><dl>{Object.entries(record).map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{value == null ? '—' : typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)}</dd></div>)}</dl></section></div>
}
