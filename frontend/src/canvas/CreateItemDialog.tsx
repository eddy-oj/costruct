import { FormEvent, useState } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'

export type ItemNodeShape = 'rounded_rectangle' | 'rectangle' | 'circle' | 'pill' | 'diamond'

export interface CreateItemValue {
  name: string
  icon: string
  node_shape: ItemNodeShape
  fill_color: string
  border_color: string
  text_color: string
}

const ICON_PRESETS = ['◆', '●', '■', '▲', '★', '✓', '⚙', '☁', '▤', '◎']
const SHAPES: Array<{ value: ItemNodeShape; label: string }> = [
  { value: 'rounded_rectangle', label: 'Rounded rectangle' },
  { value: 'rectangle', label: 'Rectangle' },
  { value: 'circle', label: 'Circle' },
  { value: 'pill', label: 'Pill' },
  { value: 'diamond', label: 'Diamond' },
]

export function CreateItemDialog({ onClose, onCreate, initialValue, initialCanvasLabel }: {
  onClose: () => void
  onCreate: (value: CreateItemValue, canvasLabel?: string) => void | Promise<void>
  initialValue?: CreateItemValue
  initialCanvasLabel?: string
}) {
  const editing = Boolean(initialValue)
  const [name, setName] = useState(initialValue?.name || 'New item')
  const [icon, setIcon] = useState(initialValue?.icon || '◆')
  const [nodeShape, setNodeShape] = useState<ItemNodeShape>(initialValue?.node_shape || 'rounded_rectangle')
  const [fillColor, setFillColor] = useState(initialValue?.fill_color || '#101c2d')
  const [borderColor, setBorderColor] = useState(initialValue?.border_color || '#67e8f9')
  const [textColor, setTextColor] = useState(initialValue?.text_color || '#e2e8f0')
  const [canvasLabel, setCanvasLabel] = useState(initialCanvasLabel || '')
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const nameWillChange = editing && name.trim() !== initialValue?.name
  const renameWarning = 'Changing this item name updates linked labels that still match the current item name. Custom canvas labels are preserved.'

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const cleanName = name.trim()
    const cleanIcon = icon.trim()
    if (!cleanName || !cleanIcon || working) return
    setWorking(true)
    setError('')
    try {
      const value = {
        name: cleanName,
        icon: cleanIcon,
        node_shape: nodeShape,
        fill_color: fillColor,
        border_color: borderColor,
        text_color: textColor,
      }
      if (initialCanvasLabel === undefined) await onCreate(value)
      else await onCreate(value, canvasLabel.trim())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `The item could not be ${editing ? 'updated' : 'created'}.`)
      setWorking(false)
    }
  }

  return <div className="dialog-backdrop create-item-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !working && onClose()}>
    <form className="create-item-dialog" role="dialog" aria-modal="true" aria-labelledby="create-item-title" onSubmit={(event) => void submit(event)}>
      <header>
        <div><span>Item library</span><h2 id="create-item-title">{editing ? 'Edit item' : 'Create item'}</h2><p>{editing ? 'Update the default appearance across every project use of this item.' : 'Set the default appearance used whenever this item is placed on a canvas.'}</p></div>
        <button type="button" aria-label={`Close ${editing ? 'edit' : 'create'} item`} disabled={working} onClick={onClose}>×</button>
      </header>
      <div className="create-item-dialog__body">
        <section className="create-item-dialog__preview" aria-label="Item preview">
          <div
            className="create-item-preview__node"
            data-shape={nodeShape}
            style={{ backgroundColor: fillColor, borderColor, color: textColor }}
          >
            <strong aria-hidden="true">{icon || '◆'}</strong>
            <small>{(initialCanvasLabel === undefined ? name : canvasLabel).trim() || 'New item'}</small>
          </div>
        </section>
        <section className="create-item-dialog__fields">
          <label>Item name<input autoFocus={shouldAutoFocusModalInput()} required maxLength={300} value={name} onChange={(event) => setName(event.target.value)} /></label>
          {initialCanvasLabel !== undefined && <label>Canvas label (this placement)<textarea aria-label="Canvas label (this placement)" maxLength={1000} rows={4} value={canvasLabel} onChange={(event) => setCanvasLabel(event.target.value)} /><span className="create-item-dialog__field-help">This is the complete text shown on this board, including prefixes such as DATA or OUT.</span></label>}
          <label>Icon<input required maxLength={12} value={icon} onChange={(event) => setIcon(event.target.value)} /></label>
          <div className="create-item-icon-presets" aria-label="Icon presets">
            {ICON_PRESETS.map((preset) => <button type="button" key={preset} className={icon === preset ? 'active' : ''} aria-label={`Use ${preset} icon`} aria-pressed={icon === preset} onClick={() => setIcon(preset)}>{preset}</button>)}
          </div>
          <label>Node shape<select value={nodeShape} onChange={(event) => setNodeShape(event.target.value as ItemNodeShape)}>
            {SHAPES.map((shape) => <option key={shape.value} value={shape.value}>{shape.label}</option>)}
          </select></label>
          <div className="create-item-colours">
            <label>Node fill color<span><input type="color" aria-label="Node fill color" value={fillColor} onChange={(event) => setFillColor(event.target.value)} /><code>{fillColor}</code></span></label>
            <label>Node border color<span><input type="color" aria-label="Node border color" value={borderColor} onChange={(event) => setBorderColor(event.target.value)} /><code>{borderColor}</code></span></label>
            <label>Icon and label color<span><input type="color" aria-label="Icon and label color" value={textColor} onChange={(event) => setTextColor(event.target.value)} /><code>{textColor}</code></span></label>
          </div>
        </section>
        {error && <p className="create-item-dialog__error" role="alert">{error}</p>}
      </div>
      <footer><span>{editing ? (initialCanvasLabel !== undefined ? 'Item settings are project-wide; the canvas label applies only to this placement.' : (nameWillChange ? 'This name change applies across all boards.' : 'All linked canvas references will be updated.')) : 'The item will be added to Explorer → Items.'}</span><div>{nameWillChange && <i className="create-item-dialog__rename-warning" role="img" aria-label={renameWarning} title={renameWarning}>⚠</i>}<button type="button" disabled={working} onClick={onClose}>Cancel</button><button className="primary-button" disabled={!name.trim() || !icon.trim() || working}>{working ? (editing ? 'Saving…' : 'Creating…') : (editing ? 'Save changes' : 'Create item')}</button></div></footer>
    </form>
  </div>
}
