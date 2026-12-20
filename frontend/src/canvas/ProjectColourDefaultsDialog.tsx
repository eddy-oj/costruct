import { useState, type FormEvent } from 'react'
import { useTheme } from '../theme/ThemeProvider'
import {
  DEFAULT_BPMN_GROUP_FILL,
  DEFAULT_BPMN_GROUP_FILL_OPACITY,
  NODE_COLOUR_KINDS,
  normalizeNodeColourDefaults,
  type NodeColourAttribute,
  type NodeColourDefault,
  type NodeColourDefaults,
  type NodeColourKind,
} from './nodeColourDefaults'

interface Props {
  defaults: NodeColourDefaults
  canEdit: boolean
  onSave: (defaults: NodeColourDefaults) => Promise<void> | void
  onClose: () => void
}

/** What each kind shows when no project default is set. */
const AUTOMATIC: Record<NodeColourKind, Required<NodeColourDefault>> = {
  bpmnGroup: { fill: DEFAULT_BPMN_GROUP_FILL, fillOpacity: DEFAULT_BPMN_GROUP_FILL_OPACITY, stroke: '#6366f1', textColor: '#3730a3' },
  bpmnLane: { fill: '#25395b', fillOpacity: 1, stroke: '#2647ff', textColor: '#e9e3d6' },
  bpmnProcess: { fill: '#09111f', fillOpacity: 0.28, stroke: '#2647ff', textColor: '#e9e3d6' },
  bpmnTask: { fill: '#ffffff', fillOpacity: 1, stroke: '#2647ff', textColor: '#15130e' },
  bpmnEvent: { fill: '#ffffff', fillOpacity: 1, stroke: '#28c76f', textColor: '#15130e' },
  bpmnGateway: { fill: '#ffffff', fillOpacity: 1, stroke: '#f59e0b', textColor: '#15130e' },
  bpmnData: { fill: '#ffffff', fillOpacity: 1, stroke: '#2647ff', textColor: '#15130e' },
  canvasShape: { fill: '#0f2740', fillOpacity: 1, stroke: '#64748b', textColor: '#e2e8f0' },
  canvasText: { fill: '#111827', fillOpacity: 0, stroke: '#64748b', textColor: '#e2e8f0' },
}

const COLOUR_LABELS: Record<NodeColourAttribute, { label: string; name: string }> = {
  fill: { label: 'Fill', name: 'fill' },
  stroke: { label: 'Border', name: 'border' },
  textColor: { label: 'Text', name: 'text' },
}

export function ProjectColourDefaultsDialog({ defaults, canEdit, onSave, onClose }: Props) {
  const [draft, setDraft] = useState<NodeColourDefaults>(() => normalizeNodeColourDefaults(defaults))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  // Automatic lanes follow the current theme.
  const laneFill = `#${useTheme().theme.canvas.bpmnLane.toString(16).padStart(6, '0')}`

  const setValue = (kind: NodeColourKind, key: keyof NodeColourDefault, value: string | number) => {
    setDraft((current) => ({ ...current, [kind]: { ...current[kind], [key]: value } }))
  }
  const resetKind = (kind: NodeColourKind) => setDraft((current) => {
    const next = { ...current }
    delete next[kind]
    return next
  })

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!canEdit) return
    setSaving(true)
    setError('')
    try {
      await onSave(normalizeNodeColourDefaults(draft))
      onClose()
    } catch (reason) {
      setError((reason as Error).message || 'The colour defaults could not be saved. Try again.')
    } finally {
      setSaving(false)
    }
  }

  const disabled = !canEdit || saving
  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <form className="insert-dialog project-colour-defaults" role="dialog" aria-modal="true" aria-labelledby="project-colour-defaults-title" onSubmit={submit}>
      <header className="bpmn-dialog__header"><div><span>Appearance</span><h2 id="project-colour-defaults-title">Project colour defaults</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></header>
      <p>Shared with everyone in this project. BPMN defaults restyle existing shapes that use automatic colours; shape and text defaults apply to new shapes. A colour picked on a shape always wins.</p>
      {!canEdit && <p className="project-colour-defaults__note">Only project editors can change these defaults.</p>}
      <div className="project-colour-defaults__list">
        {NODE_COLOUR_KINDS.map((info) => {
          const current = draft[info.kind] || {}
          const automatic = info.kind === 'bpmnLane' ? { ...AUTOMATIC.bpmnLane, fill: laneFill } : AUTOMATIC[info.kind]
          return <fieldset key={info.kind} disabled={disabled}>
            <legend>{info.label}</legend>
            <small>{info.description}{info.live ? '' : ' New shapes only.'}</small>
            <div className="project-colour-defaults__controls">
              {info.attributes.map((attribute) => {
                if (attribute === 'fillOpacity') {
                  const value = current.fillOpacity ?? automatic.fillOpacity
                  return <label key={attribute}>
                    <span>Opacity{current.fillOpacity === undefined ? ' (auto)' : ''} {Math.round(value * 100)}%</span>
                    <input type="range" min="0" max="100" aria-label={`${info.label} fill opacity`} value={Math.round(value * 100)} onChange={(event) => setValue(info.kind, 'fillOpacity', Number(event.target.value) / 100)} />
                  </label>
                }
                const { label, name } = COLOUR_LABELS[attribute]
                const value = current[attribute]
                return <label key={attribute}>
                  <span>{label}{value ? '' : ' (auto)'}</span>
                  <input type="color" aria-label={`${info.label} ${name} colour`} value={value || automatic[attribute]} onChange={(event) => setValue(info.kind, attribute, event.target.value.toLowerCase())} />
                </label>
              })}
              <button type="button" className="project-colour-defaults__reset" disabled={disabled || !draft[info.kind]} onClick={() => resetKind(info.kind)}>Reset</button>
            </div>
          </fieldset>
        })}
      </div>
      {error && <p className="project-colour-defaults__error" role="alert">{error}</p>}
      <footer>
        <button type="button" disabled={disabled || !Object.keys(draft).length} onClick={() => setDraft({})}>Reset all</button>
        <button type="button" onClick={onClose}>Cancel</button>
        <button className="primary-button" disabled={disabled}>{saving ? 'Saving…' : 'Save defaults'}</button>
      </footer>
    </form>
  </div>
}
