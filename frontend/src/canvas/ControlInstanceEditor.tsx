import { useMemo, useState } from 'react'
import type { BpmnControlInstance, ControlInstanceParameterOverride, ControlParameterRule, GenericControlDefinitionRelease } from '../types'
import {
  controlInstanceErrors,
  incompatibleInstanceOverrides,
  rebaseControlInstance,
  validateControlInstance,
} from './controlInstances'
import { ControlParameterEditor } from './ControlParameterEditor'

type Mode = 'create' | 'edit' | 'review'

function displayValue(parameter: Pick<ControlParameterRule, 'value' | 'unitCode' | 'currencyCode'>) {
  const value = Array.isArray(parameter.value) ? parameter.value.join(', ') : typeof parameter.value === 'boolean' ? (parameter.value ? 'Yes' : 'No') : String(parameter.value)
  return `${value}${parameter.currencyCode ? ` ${parameter.currencyCode}` : parameter.unitCode ? ` ${parameter.unitCode}` : ''}`
}

function overrideRow(parameter: ControlParameterRule, override: ControlInstanceParameterOverride | undefined): ControlParameterRule {
  return override ? {
    ...structuredClone(parameter),
    value: structuredClone(override.value),
    unitCode: override.unitCode,
    currencyCode: override.currencyCode,
  } : structuredClone(parameter)
}

export function ControlInstanceEditor({ instance, siblings, mode, currentDefinition, disabled, onCancel, onSave }: {
  instance: BpmnControlInstance
  siblings: BpmnControlInstance[]
  mode: Mode
  currentDefinition?: GenericControlDefinitionRelease
  disabled: boolean
  onCancel: () => void
  onSave: (instance: BpmnControlInstance) => void
}) {
  const [draft, setDraft] = useState(() => structuredClone(instance))
  const [regionInput, setRegionInput] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const parameters = mode === 'review' && currentDefinition ? currentDefinition.parameters : draft.baseParameters
  const previousParameters = new Map(draft.baseParameters.map((parameter) => [parameter.id, parameter]))
  const incompatible = useMemo(() => mode === 'review' && currentDefinition ? incompatibleInstanceOverrides(draft, currentDefinition) : [], [currentDefinition, draft, mode])
  const errors = showErrors ? controlInstanceErrors(draft, siblings) : {}
  const overrideById = new Map(draft.overrides.map((override) => [override.parameterId, override]))

  const patchScope = (patch: Partial<BpmnControlInstance['scope']>) => setDraft((current) => ({ ...current, scope: { ...current.scope, ...patch } }))
  const addRegion = () => {
    const region = regionInput.trim()
    if (!region) return
    if (!draft.scope.regions.some((candidate) => candidate.toLocaleLowerCase() === region.toLocaleLowerCase())) patchScope({ geographyMode: 'regions', regions: [...draft.scope.regions, region] })
    setRegionInput('')
  }
  const toggleOverride = (parameter: ControlParameterRule, enabled: boolean) => setDraft((current) => ({
    ...current,
    overrides: enabled
      ? [...current.overrides, { parameterId: parameter.id, value: structuredClone(parameter.value), unitCode: parameter.unitCode, currencyCode: parameter.currencyCode }]
      : current.overrides.filter((override) => override.parameterId !== parameter.id),
  }))
  const updateOverride = (row: ControlParameterRule) => setDraft((current) => ({
    ...current,
    overrides: current.overrides.map((override) => override.parameterId === row.id ? {
      parameterId: row.id,
      value: structuredClone(row.value),
      unitCode: row.unitCode,
      currencyCode: row.currencyCode,
    } : override),
  }))
  const removeIncompatible = () => {
    const ids = new Set(incompatible.map((override) => override.parameterId))
    setDraft((current) => ({ ...current, overrides: current.overrides.filter((override) => !ids.has(override.parameterId)) }))
  }
  const save = () => {
    setShowErrors(true)
    const normalized: BpmnControlInstance = {
      ...structuredClone(draft),
      scope: {
        ...draft.scope,
        regions: draft.scope.geographyMode === 'regions' ? draft.scope.regions.map((region) => region.trim()).filter(Boolean) : [],
        client: draft.scope.client?.trim() || null,
        engagement: draft.scope.engagement?.trim() || null,
      },
    }
    try {
      const now = new Date().toISOString()
      const next = mode === 'review' && currentDefinition
        ? rebaseControlInstance(normalized, currentDefinition, now)
        : { ...normalized, revision: mode === 'edit' ? normalized.revision + 1 : normalized.revision, updatedAt: now }
      validateControlInstance(next, siblings)
      onSave(next)
    } catch {
      // Field-level messages are rendered from the same validation rules.
    }
  }

  return <div className="control-instance-editor" id="control-instance-editor">
    <header><div><span>{mode === 'review' ? 'Review update' : mode === 'edit' ? 'Edit instance' : 'New instance'}</span><h5>{mode === 'review' ? `Move to default v${currentDefinition?.version}` : 'Scope and overrides'}</h5></div></header>
    {mode === 'review' && <div className="control-instance-review" role="status">
      <strong>Review the newer default before updating.</strong>
      <span>The instance remains pinned to v{instance.controlVersion} until you save this review.</span>
      {!!incompatible.length && <div><p>{incompatible.length} override{incompatible.length === 1 ? '' : 's'} no longer match the current parameter structure: {incompatible.map((override) => previousParameters.get(override.parameterId)?.name || override.parameterId).join(', ')}.</p><button type="button" disabled={disabled} onClick={removeIncompatible}>Remove incompatible overrides</button></div>}
    </div>}
    <fieldset disabled={disabled} className="control-instance-scope">
      <legend>Scope</legend>
      <label>Geographic scope<select value={draft.scope.geographyMode} onChange={(event) => {
        const geographyMode = event.target.value as BpmnControlInstance['scope']['geographyMode']
        patchScope({ geographyMode, regions: geographyMode === 'regions' ? draft.scope.regions : [] })
      }}><option value="none">Not specified</option><option value="regions">Selected regions</option><option value="global">Global</option></select></label>
      {draft.scope.geographyMode === 'regions' && <div className="control-instance-regions"><label>Region<input value={regionInput} placeholder="For example, UK or EMEA" onChange={(event) => setRegionInput(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); addRegion() } }} /></label><button type="button" onClick={addRegion}>Add region</button>{!!draft.scope.regions.length && <div className="control-instance-chips" aria-label="Selected regions">{draft.scope.regions.map((region) => <span key={region.toLocaleLowerCase()}>{region}<button type="button" aria-label={`Remove ${region}`} onClick={() => patchScope({ regions: draft.scope.regions.filter((candidate) => candidate !== region) })}>×</button></span>)}</div>}</div>}
      {draft.scope.geographyMode === 'global' && <p className="control-instance-help">Global covers every geography and cannot be combined with named regions.</p>}
      <label>Client <span>Optional</span><input value={draft.scope.client || ''} placeholder="Client name or code" onChange={(event) => patchScope({ client: event.target.value || null })} /></label>
      <label>Engagement <span>Optional</span><input value={draft.scope.engagement || ''} placeholder="Engagement name or code" onChange={(event) => patchScope({ engagement: event.target.value || null })} /></label>
      {errors.scope && <p className="control-field-error" role="alert">{errors.scope}</p>}
      {errors.regions && <p className="control-field-error" role="alert">{errors.regions}</p>}
    </fieldset>
    <fieldset disabled={disabled} className="control-instance-overrides">
      <legend>Parameter overrides</legend>
      <p>Defaults stay in effect unless you explicitly override them.</p>
      {parameters.map((parameter, index) => {
        const override = overrideById.get(parameter.id)
        const row = overrideRow(parameter, override)
        const previous = previousParameters.get(parameter.id)
        const defaultChanged = mode === 'review' && previous && JSON.stringify([previous.value, previous.unitCode, previous.currencyCode]) !== JSON.stringify([parameter.value, parameter.unitCode, parameter.currencyCode])
        return <div className="control-instance-override" key={parameter.id}>
          <label className="control-instance-override-toggle"><input type="checkbox" checked={!!override} onChange={(event) => toggleOverride(parameter, event.target.checked)} />Override default for {parameter.name}</label>
          <p>Default: <strong>{displayValue(parameter)}</strong></p>
          {defaultChanged && <p className="control-instance-previous-default">Previous default: <strong>{displayValue(previous)}</strong></p>}
          {override && <ControlParameterEditor row={row} index={index} disabled={disabled} structureLocked valueLabel="Override value" errors={errors} onChange={updateOverride} />}
        </div>
      })}
      {errors.overrides && <p className="control-field-error" role="alert">{errors.overrides}</p>}
      {errors.parameters && <p className="control-field-error" role="alert">{errors.parameters}</p>}
    </fieldset>
    <fieldset disabled={disabled} className="control-instance-dates">
      <legend>Effective dates <span>Optional</span></legend>
      <label>Effective from<input type="date" value={draft.effectiveFrom || ''} onChange={(event) => setDraft((current) => ({ ...current, effectiveFrom: event.target.value || null }))} />{errors.effectiveFrom && <span className="control-field-error">{errors.effectiveFrom}</span>}</label>
      <label>Effective to<input type="date" value={draft.effectiveTo || ''} onChange={(event) => setDraft((current) => ({ ...current, effectiveTo: event.target.value || null }))} />{errors.effectiveTo && <span className="control-field-error">{errors.effectiveTo}</span>}</label>
    </fieldset>
    <div className="control-instance-actions"><button type="button" disabled={disabled} onClick={onCancel}>Cancel</button><button type="button" className="primary-button" disabled={disabled || incompatible.length > 0} onClick={save}>Save instance</button></div>
  </div>
}
