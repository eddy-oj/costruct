import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { DbmlTable, DbmlTableGroup, DbmlTableGroupInput } from './domain'

interface Props {
  group?: DbmlTableGroup | null
  tables: DbmlTable[]
  initialTableNames?: string[]
  unavailableTableNames?: ReadonlySet<string>
  onClose: () => void
  onSave: (input: DbmlTableGroupInput) => void | Promise<void>
}

export function DbmlTableGroupDialog({ group, tables, initialTableNames = [], unavailableTableNames = new Set(), onClose, onSave }: Props) {
  const dialogRef = useRef<HTMLFormElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const [name, setName] = useState(group?.name || '')
  const [color, setColor] = useState(group?.color || '#6366f1')
  const [note, setNote] = useState(group?.note || '')
  const [members, setMembers] = useState<Set<string>>(() => new Set(group?.tableNames || initialTableNames))
  const [filter, setFilter] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const visibleTables = useMemo(() => {
    const query = filter.trim().toLocaleLowerCase()
    return tables.filter((table) => !query || table.qualifiedName.toLocaleLowerCase().includes(query))
  }, [filter, tables])

  useEffect(() => {
    const dialog = dialogRef.current
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !dialog) return
      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'))
        .filter((element) => !element.hidden && element.getAttribute('aria-hidden') !== 'true')
      const first = focusable[0]
      const last = focusable.at(-1)
      if (!first || !last) {
        event.preventDefault()
        dialog.focus()
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      previouslyFocused?.focus()
    }
  }, [])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim()) return
    setSaving(true)
    setError('')
    try {
      await onSave({ name: name.trim(), color, note: note.trim(), tableNames: [...members] })
    } catch (reason) {
      setError((reason as Error).message)
      setSaving(false)
    }
  }

  return <div className="dialog-backdrop dbml-commit-backdrop">
    <form ref={dialogRef} className="dbml-commit-dialog dbml-group-dialog" role="dialog" aria-modal="true" aria-labelledby="dbml-group-dialog-title" onSubmit={submit} tabIndex={-1}>
      <header><div><span>Table grouping</span><h2 id="dbml-group-dialog-title">{group ? `Edit ${group.name}` : 'New table group'}</h2></div><button type="button" aria-label="Close table group dialog" onClick={onClose}>×</button></header>
      <div className="dbml-group-dialog__fields">
        <label>Name<input autoFocus={shouldAutoFocusModalInput()} value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Identity" required /></label>
        <label>Colour<span className="dbml-color-field"><input type="color" value={/^#[0-9a-f]{6}$/i.test(color) ? color : '#6366f1'} onChange={(event) => setColor(event.target.value)} /><input aria-label="Table group colour" value={color} onChange={(event) => setColor(event.target.value)} pattern="#[0-9A-Fa-f]{3}([0-9A-Fa-f]{3})?" /></span></label>
      </div>
      <label>Note<textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="What belongs in this part of the schema?" rows={3} /></label>
      <fieldset className="dbml-group-dialog__members">
        <legend>Member tables <small>{members.size} selected</small></legend>
        <input aria-label="Filter tables" value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="Filter tables…" />
        <div>{visibleTables.map((table) => {
          const unavailable = unavailableTableNames.has(table.qualifiedName) && !members.has(table.qualifiedName)
          return <label key={table.qualifiedName} title={unavailable ? 'This table already belongs to another group.' : ''}><input type="checkbox" disabled={unavailable} checked={members.has(table.qualifiedName)} onChange={(event) => setMembers((current) => {
          const next = new Set(current)
          if (event.target.checked) next.add(table.qualifiedName)
          else next.delete(table.qualifiedName)
          return next
        })} /><span>{table.qualifiedName}</span>{unavailable && <small>Already grouped</small>}</label>
        })}</div>
      </fieldset>
      {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
      <footer><button type="button" onClick={onClose} disabled={saving}>Cancel</button><button type="submit" className="primary-button" disabled={!name.trim() || saving}>{saving ? 'Saving…' : group ? 'Update group' : 'Create group'}</button></footer>
    </form>
  </div>
}
