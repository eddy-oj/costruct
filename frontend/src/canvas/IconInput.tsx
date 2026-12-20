import { useId, useState } from 'react'

const ICON_PRESETS = ['◆', '●', '■', '▲', '★', '✓', '⚙', '☁', '▤', '◎']

export function IconInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [open, setOpen] = useState(false)
  const inputId = useId()
  const listId = useId()

  return <div className="edit-item-icon-field" onBlur={(event) => {
    if (!event.relatedTarget || !event.currentTarget.contains(event.relatedTarget as Node)) setOpen(false)
  }}>
    <label htmlFor={inputId}>Icon</label>
    <input
      id={inputId}
      role="combobox"
      aria-autocomplete="list"
      aria-controls={listId}
      aria-expanded={open}
      required
      maxLength={12}
      value={value}
      onFocus={() => setOpen(true)}
      onClick={() => setOpen(true)}
      onChange={(event) => onChange(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && open) {
          event.preventDefault()
          event.stopPropagation()
          setOpen(false)
        }
      }}
    />
    {open && <div className="edit-item-icon-options" id={listId} role="listbox" aria-label="Icon choices">
      {ICON_PRESETS.map((preset) => <button
        type="button"
        role="option"
        key={preset}
        aria-label={`Use ${preset} icon`}
        aria-selected={value === preset}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => { onChange(preset); setOpen(false) }}
      >{preset}</button>)}
    </div>}
  </div>
}
