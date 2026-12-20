import { useState } from 'react'
import type { CanvasNode, ModelObject } from '../types'
import type { CanvasThemeColors } from '../theme/costructTheme'
import type { ProjectColourPreset } from './exportSettings'
import { NodeColorPicker } from './NodeColorPicker'
import { IconInput } from './IconInput'
import { TextAlignmentMenu } from './TextAlignmentMenu'
import { clampNodeFontSize, defaultNodeCornerRadius, MAX_NODE_FONT_SIZE, MIN_NODE_FONT_SIZE, nodeSupportsCornerRadius, normalizeNodeCornerRadius, resolveNodeFontFamily } from './nodeAppearance'
import { changedItemFields, nodeItemAppearance, projectItemAppearance, type ItemAppearance, type ItemEdit, type ItemPatch } from './itemAppearance'
import './EditItemDialog.css'

const shapeOptions = ['rounded_rectangle', 'rectangle', 'circle', 'pill', 'diamond'] as const
const rgba = (hex: string, opacity: number) => `${hex}${Math.round(opacity * 255).toString(16).padStart(2, '0')}`

export function EditItemDialog({ item, node, theme, projectPresets = [], onAddProjectPreset, onClose, onSave }: {
  item: ModelObject; node?: CanvasNode; theme: CanvasThemeColors
  projectPresets?: ProjectColourPreset[]; onAddProjectPreset?: (color: string) => void
  onClose: () => void; onSave: (edit: ItemEdit) => void | Promise<void>
}) {
  const [initial] = useState(() => ({ project: projectItemAppearance(item), instance: node ? nodeItemAppearance(item, node, theme) : projectItemAppearance(item) }))
  const [drafts, setDrafts] = useState(initial)
  const [scope, setScope] = useState<'instance' | 'project'>(node ? 'instance' : 'project')
  const [originalLabel] = useState(node?.label.text === item.name ? '' : node?.label.text || '')
  const [canvasLabel, setCanvasLabel] = useState(originalLabel)
  const [propagation, setPropagation] = useState<ItemPatch['appearance_propagation']>()
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const draft = drafts[scope]
  const implicitRadius = (scope === 'instance' ? node?.style.cornerRadius : item.metadata_values.node_corner_radius) == null
    && draft.corner_radius === initial[scope].corner_radius
  const value = implicitRadius ? { ...draft, corner_radius: defaultNodeCornerRadius({ node_type: 'icon', payload: { nodeShape: draft.node_shape } }) } : draft
  const patch = changedItemFields(initial[scope], { ...draft, name: draft.name.trim(), icon: draft.icon.trim() })
  const appearanceChanged = Object.keys(patch).some((key) => key !== 'name')
  const needsPropagation = scope === 'project' && appearanceChanged
  const dirty = (tab: 'instance' | 'project') => Object.keys(changedItemFields(initial[tab], drafts[tab])).length > 0 || (tab === 'instance' && canvasLabel !== originalLabel)
  const other = scope === 'instance' ? 'project' : 'instance'
  const set = <K extends keyof ItemAppearance>(key: K, next: ItemAppearance[K]) => setDrafts((current) => ({ ...current, [scope]: { ...current[scope], [key]: next } }))
  const canRound = nodeSupportsCornerRadius({ node_type: 'icon', payload: { nodeShape: value.node_shape } })
  const switchScope = (next: 'instance' | 'project') => { setScope(next); setError('') }
  const save = async () => {
    if (working || !value.name.trim() || !value.icon.trim() || (needsPropagation && !propagation)) return
    setWorking(true)
    setError('')
    try {
      await onSave(scope === 'instance'
        ? { scope, patch, ...(canvasLabel.trim() !== originalLabel.trim() ? { canvasLabel: canvasLabel.trim() } : {}) }
        : { scope, patch: { ...patch, ...(needsPropagation ? { appearance_propagation: propagation } : {}) } })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The item could not be saved.')
      setWorking(false)
    }
  }
  return <div className="dialog-backdrop create-item-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !working && onClose()}>
    <form className="create-item-dialog edit-item-dialog" role="dialog" aria-modal="true" aria-labelledby="edit-item-title" onSubmit={(event) => { event.preventDefault(); void save() }}>
      <header><div><span>Item library</span><h2 id="edit-item-title">Edit item</h2><p>{scope === 'instance' ? 'Change this placement on the canvas.' : 'Change the item name and its default appearance across the project.'}</p></div><button type="button" aria-label="Close edit item" disabled={working} onClick={onClose}>×</button></header>
      <div className="edit-item-tabs" role="tablist" aria-label="Editing scope">
        {(['instance', 'project'] as const).map((tab) => <button key={tab} id={`item-${tab}-tab`} type="button" role="tab" aria-controls="item-edit-panel" aria-selected={scope === tab} tabIndex={scope === tab ? 0 : -1} disabled={working || (tab === 'instance' && !node)} onClick={() => switchScope(tab)} onKeyDown={(event) => {
          if (node && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
            event.preventDefault()
            const next = event.key === 'Home' ? 'instance' : event.key === 'End' ? 'project' : other
            switchScope(next)
            document.getElementById(`item-${next}-tab`)?.focus()
          }
        }}>{tab === 'instance' ? 'This canvas instance' : 'Project-wide'}{dirty(tab) && <span aria-label="Unsaved edits"> •</span>}</button>)}
      </div>
      <div className="create-item-dialog__body" id="item-edit-panel" role="tabpanel" aria-labelledby={`item-${scope}-tab`}>
        <section className="create-item-dialog__preview" aria-label="Item preview">
          <div className="create-item-preview__node" data-shape={value.node_shape} style={{ backgroundColor: rgba(value.fill_color, value.fill_opacity), borderColor: rgba(value.border_color, value.border_opacity), color: rgba(value.text_color, value.text_opacity), ...(canRound ? { borderRadius: value.corner_radius === 'pill' ? 999 : value.corner_radius } : {}), alignItems: value.text_align === 'left' ? 'flex-start' : value.text_align === 'right' ? 'flex-end' : 'center', justifyContent: value.vertical_align === 'top' ? 'flex-start' : value.vertical_align === 'bottom' ? 'flex-end' : 'center' }}>
            <strong aria-hidden="true">{value.icon}</strong><small style={{ fontFamily: resolveNodeFontFamily(value.font_family), fontSize: value.font_size, textAlign: value.text_align }}>{scope === 'instance' ? canvasLabel.trim() || item.name : value.name}</small>
          </div>
        </section>
        <fieldset disabled={working} className="create-item-dialog__fields" key={scope}>
          {scope === 'instance' ? <><p>Project item: <strong>{item.name}</strong></p><label>Canvas label (this placement)<textarea aria-label="Canvas label (this placement)" maxLength={1000} rows={3} placeholder={item.name} value={canvasLabel} onChange={(event) => setCanvasLabel(event.target.value)} /><span className="create-item-dialog__field-help">Leave blank to use the project item name. Custom labels stay unchanged when the item is renamed.</span></label></> : <label>Item name<input aria-label="Item name" required maxLength={300} value={value.name} onChange={(event) => set('name', event.target.value)} /><span className="create-item-dialog__field-help">Renaming updates labels that follow the item name. Custom labels are preserved.</span></label>}
          <IconInput value={value.icon} onChange={(icon) => set('icon', icon)} />
          <label>Node shape<select value={value.node_shape} onChange={(event) => set('node_shape', event.target.value as ItemAppearance['node_shape'])}>{shapeOptions.map((shape) => <option key={shape} value={shape}>{shape.replaceAll('_', ' ')}</option>)}</select></label>
          <div className="edit-item-appearance" aria-label="Item appearance controls">
            <NodeColorPicker label="Fill" color={value.fill_color} colorFallback="#ffffff" opacity={value.fill_opacity} onColorChange={(color) => set('fill_color', color)} onOpacityChange={(opacity) => set('fill_opacity', opacity)} projectPresets={projectPresets} onAddProjectPreset={onAddProjectPreset} />
            <NodeColorPicker label="Border" color={value.border_color} colorFallback="#64748b" opacity={value.border_opacity} onColorChange={(color) => set('border_color', color)} onOpacityChange={(opacity) => set('border_opacity', opacity)} projectPresets={projectPresets} onAddProjectPreset={onAddProjectPreset} />
            <NodeColorPicker label="Text" color={value.text_color} colorFallback="#e2e8f0" opacity={value.text_opacity} onColorChange={(color) => set('text_color', color)} onOpacityChange={(opacity) => set('text_opacity', opacity)} projectPresets={projectPresets} onAddProjectPreset={onAddProjectPreset} fontFamily={value.font_family} fontSize={value.font_size} onFontFamilyChange={(family) => set('font_family', family)} onFontSizeChange={(size) => set('font_size', clampNodeFontSize(size, value.font_size))} onFontSizeStep={(delta) => set('font_size', clampNodeFontSize(value.font_size + delta))} canDecreaseFontSize={value.font_size > MIN_NODE_FONT_SIZE} canIncreaseFontSize={value.font_size < MAX_NODE_FONT_SIZE} />
            <TextAlignmentMenu horizontal={value.text_align} vertical={value.vertical_align} onHorizontalChange={(alignment) => set('text_align', alignment)} onVerticalChange={(alignment) => set('vertical_align', alignment)} />
          </div>
          <p className="edit-item-font-summary">{value.font_family} · {value.font_size} px</p>
          {canRound && <label>Corner radius<div className="edit-item-radius"><button type="button" aria-pressed={value.corner_radius === 0} onClick={() => set('corner_radius', 0)}>Square</button><button type="button" aria-pressed={value.corner_radius === 12} onClick={() => set('corner_radius', 12)}>Curved</button><button type="button" aria-pressed={value.corner_radius === 'pill'} onClick={() => set('corner_radius', 'pill')}>Pill</button><input aria-label="Custom corner radius in pixels" type="number" min={0} max={999} value={typeof value.corner_radius === 'number' ? value.corner_radius : ''} placeholder="Pill" onChange={(event) => set('corner_radius', normalizeNodeCornerRadius(event.target.value, value.corner_radius))} /></div></label>}
          {needsPropagation && <fieldset className="edit-item-propagation"><legend>Apply appearance changes</legend><label><input type="radio" name="propagation" checked={propagation === 'preserve_custom'} onChange={() => setPropagation('preserve_custom')} />Preserve custom styling<span>Update defaults and placements still using the previous defaults.</span></label><label><input type="radio" name="propagation" checked={propagation === 'all'} onChange={() => setPropagation('all')} />Update every placement<span>Replace changed fields on all linked placements.</span></label></fieldset>}
        </fieldset>
        {error && <p role="alert" className="create-item-dialog__error">{error}</p>}
      </div>
      <footer><span>{dirty(other) ? 'The other tab has unsaved edits. Save applies only to this tab.' : scope === 'instance' ? 'Changes apply only to this placement.' : 'Changes apply across the project.'}</span><div><button type="button" disabled={working} onClick={onClose}>Cancel</button><button className="primary-button" disabled={working || !value.name.trim() || !value.icon.trim() || (needsPropagation && !propagation)}>{working ? 'Saving…' : 'Save changes'}</button></div></footer>
    </form>
  </div>
}
