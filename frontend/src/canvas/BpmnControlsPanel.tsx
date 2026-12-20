import { useEffect, useMemo, useState } from 'react'
import { useStore } from '@nanostores/react'
import type { BpmnControlInstance, BpmnFinancialControl, GenericControlDefinitionRelease, ProjectUser } from '../types'
import { BPMN_CONTROLS_ACCESS_ATTR, BPMN_CONTROLS_ATTR, bpmnControls, bpmnControlsAccess, isBpmnNode, makeBpmnControl, nodeDescendants } from './bpmn'
import { exportControlDefinition, publishControlDefinition, editableControlDefinition, controlDefinitionErrors, makeControlParameter, verifyControlDefinitionDigest } from './controlDefinitions'
import { controlInstanceScopeSummary, instanceNeedsUpdate, makeControlInstance } from './controlInstances'
import type { CanvasStore } from './engine/store'
import { ControlParameterEditor } from './ControlParameterEditor'
import { ControlInstanceEditor } from './ControlInstanceEditor'
import { useDialogs } from '../dialogs/DialogProvider'
import './BpmnControlsPanel.css'

const labelize = (value: string) => value.replace(/([a-z])([A-Z])/g, '$1 $2').replaceAll('_', ' ').replace(/\b\w/g, (character) => character.toUpperCase())
const elementId = (node: { id: string; payload: Record<string, unknown> }) => String(node.payload.bpmn_semantic_key || `Node_${node.id.replace(/[^A-Za-z0-9_.-]/g, '_')}`)
const instanceOverrideSummary = (instance: BpmnControlInstance, override: BpmnControlInstance['overrides'][number]) => {
  const parameter = instance.baseParameters.find((candidate) => candidate.id === override.parameterId)
  const value = Array.isArray(override.value) ? override.value.join(', ') : typeof override.value === 'boolean' ? (override.value ? 'Yes' : 'No') : String(override.value)
  return `${parameter?.name || override.parameterId}: ${value}${override.currencyCode ? ` ${override.currencyCode}` : override.unitCode ? ` ${override.unitCode}` : ''}`
}

export function BpmnControlsPanel({ store, processId, initialNodeId, initialControlId, users, currentUserId, canEditProcess, canManageAccess, onClose, onAddContent }: {
  store: CanvasStore; processId: string; initialNodeId?: string; initialControlId?: string; users: ProjectUser[]; currentUserId: string
  canEditProcess: boolean; canManageAccess: boolean; onClose: () => void; onAddContent: () => void
}) {
  useStore(store.$revision)
  const dialogs = useDialogs()
  const canvasSelection = useStore(store.$selection)
  const process = store.doc.board.nodes[processId]
  const nodes = useMemo(() => process ? nodeDescendants(store.doc.board, process.id).filter(isBpmnNode).sort((a, b) => a.sort_order - b.sort_order) : [], [process, store, store.$revision.get()])
  const access = bpmnControlsAccess(process)
  const canEditControls = canEditProcess && (!access.enabled || access.authorized_user_ids.includes(currentUserId))
  const [selectedNodeId, setSelectedNodeId] = useState(nodes.some((node) => node.id === initialNodeId) ? initialNodeId! : nodes[0]?.id || '')
  const selectedNode = nodes.find((node) => node.id === selectedNodeId) || nodes[0]
  const [draftControls, setDraftControls] = useState<Record<string, BpmnFinancialControl[]>>(() => Object.fromEntries(nodes.map((node) => [node.id, structuredClone(bpmnControls(node))])))
  const [selectedControlIndex, setSelectedControlIndex] = useState(() => Math.max(0, initialControlId && selectedNodeId ? (draftControls[selectedNodeId] || []).findIndex((control) => control.id === initialControlId || control.control_id === initialControlId) : 0))
  const [filter, setFilter] = useState('')
  const [draftAccess, setDraftAccess] = useState(access)
  const [showErrors, setShowErrors] = useState(false)
  const [actionError, setActionError] = useState('')
  const [publishing, setPublishing] = useState(false)
  const [instanceEditor, setInstanceEditor] = useState<{ mode: 'create' | 'edit' | 'review'; instance: BpmnControlInstance } | null>(null)
  useEffect(() => setInstanceEditor(null), [selectedNodeId, selectedControlIndex])
  useEffect(() => {
    if (!initialNodeId || !nodes.some((node) => node.id === initialNodeId)) return
    setSelectedNodeId(initialNodeId)
    const index = initialControlId ? (draftControls[initialNodeId] || []).findIndex((control) => control.id === initialControlId || control.control_id === initialControlId) : 0
    setSelectedControlIndex(Math.max(0, index)); setShowErrors(false); setActionError('')
  }, [initialNodeId, initialControlId])
  useEffect(() => {
    if (canvasSelection.nodes.size !== 1) return
    const nodeId = [...canvasSelection.nodes][0]
    if (nodeId === selectedNodeId || !nodes.some((node) => node.id === nodeId)) return
    setSelectedNodeId(nodeId); setSelectedControlIndex(0); setShowErrors(false); setActionError('')
  }, [canvasSelection, nodes, selectedNodeId])
  if (!process) return null
  const controls = selectedNode ? draftControls[selectedNode.id] || [] : []
  const selectedControl = controls[selectedControlIndex] || null
  const instances = selectedControl?.control_instances || []
  const originalDefinition = selectedControl?._costruct_control_definition
  const definition = selectedControl && originalDefinition ? editableControlDefinition(selectedControl, { processId: elementId(process), processVersion: String(process.payload.bpmn_process_version || '1.0.0'), elementId: elementId(selectedNode) }) : null
  const locked = !canEditControls || publishing || definition?.publicationState === 'published'
  const errors = definition && showErrors ? controlDefinitionErrors(definition) : {}
  const updateControl = (patch: Partial<BpmnFinancialControl>) => selectedNode && selectedControl && setDraftControls((current) => ({ ...current, [selectedNode.id]: (current[selectedNode.id] || []).map((control, index) => index === selectedControlIndex ? { ...control, ...patch } : control) }))
  const updateDefinition = (updater: (release: GenericControlDefinitionRelease) => GenericControlDefinitionRelease) => {
    if (!definition || !canEditControls || publishing) return
    const next = updater(structuredClone(definition))
    updateControl({ name: next.name, description: next.purpose, status: 'draft', _costruct_control_definition: { ...next, definitionDigest: null, publicationState: 'draft', publishedAt: null } })
    setActionError('')
  }
  const persist = (nextControls = controls, message = 'Saved control definition draft') => {
    if (!selectedNode || !canEditControls) return
    store.actions.updateNode(selectedNode.id, { payload: { ...store.doc.board.nodes[selectedNode.id].payload, [BPMN_CONTROLS_ATTR]: nextControls } })
    setDraftControls((current) => ({ ...current, [selectedNode.id]: nextControls })); store.$status.set(message)
  }
  const addControl = () => {
    if (!selectedNode || !canEditControls || publishing) return
    setShowErrors(false); setActionError('')
    const next = [...controls, makeBpmnControl(controls.length, { processId: elementId(process), processVersion: String(process.payload.bpmn_process_version || '1.0.0'), elementId: elementId(selectedNode) })]
    setDraftControls((current) => ({ ...current, [selectedNode.id]: next })); setSelectedControlIndex(next.length - 1)
  }
  const save = () => {
    if (!definition || locked) return
    persist(controls.map((control, index) => index === selectedControlIndex ? { ...control, name: definition.name, description: definition.purpose, _costruct_control_definition: definition } : control))
  }
  const publish = async () => {
    if (!definition || !selectedNode || locked) return
    setShowErrors(true); setActionError('')
    if (Object.keys(controlDefinitionErrors(definition)).length) return
    setPublishing(true)
    try {
      const released = await publishControlDefinition(definition)
      persist(controls.map((control, index) => index === selectedControlIndex ? { ...control, name: released.name, description: released.purpose, status: 'active' as const, _costruct_control_definition: released } : control), `Published control definition v${released.version}`)
    } catch (error) { setActionError(error instanceof Error ? error.message : 'Unable to publish this control.') }
    finally { setPublishing(false) }
  }
  const download = () => {
    if (!definition) return
    try {
      const exported = originalDefinition?.publicationState === 'published' ? originalDefinition : definition
      const url = URL.createObjectURL(new Blob([exportControlDefinition(exported)], { type: 'application/json' }))
      const link = document.createElement('a'); link.href = url; link.download = `${exported.controlKey}-v${exported.version}.json`; link.click(); URL.revokeObjectURL(url)
    } catch (error) { setActionError(error instanceof Error ? error.message : 'Unable to export this control.') }
  }
  const openNewInstance = async () => {
    if (!definition || definition.publicationState !== 'published' || !canEditControls) return
    setActionError('')
    if (!await verifyControlDefinitionDigest(definition)) { setActionError('The published control could not be verified. Create a new definition version before adding instances.'); return }
    setInstanceEditor({ mode: 'create', instance: makeControlInstance(definition) })
  }
  const saveInstance = (instance: BpmnControlInstance) => {
    if (!selectedControl) return
    const nextInstances = instanceEditor?.mode === 'create' ? [...instances, instance] : instances.map((candidate) => candidate.id === instance.id ? instance : candidate)
    persist(controls.map((control, index) => index === selectedControlIndex ? { ...control, control_instances: nextInstances } : control), instanceEditor?.mode === 'create' ? 'Added control instance' : 'Updated control instance')
    setInstanceEditor(null)
  }
  const deleteInstance = (instance: BpmnControlInstance) => {
    if (!canEditControls || !window.confirm(`Delete the control instance for ${controlInstanceScopeSummary(instance.scope)}?`)) return
    persist(controls.map((control, index) => index === selectedControlIndex ? { ...control, control_instances: instances.filter((candidate) => candidate.id !== instance.id) } : control), 'Deleted control instance')
    if (instanceEditor?.instance.id === instance.id) setInstanceEditor(null)
  }
  const removeControl = async () => {
    if (!selectedControl || !selectedNode || !canEditControls || publishing || instanceEditor) return
    const name = selectedControl.name || selectedControl.control_id || 'Untitled control'
    const instanceImpact = instances.length ? ` It also removes ${instances.length} scoped instance${instances.length === 1 ? '' : 's'}.` : ''
    const confirmed = await dialogs.confirm({
      title: `Remove “${name}” from this step?`,
      message: `The control definition and governance data will no longer be attached to “${selectedNode.label.text || selectedNode.node_type}” or included in future diagram exports.${instanceImpact} You can undo this change from the canvas history.`,
      confirmLabel: 'Remove control',
      cancelLabel: 'Keep control',
      tone: 'danger',
    })
    if (!confirmed) return
    const nextControls = controls.filter((_, index) => index !== selectedControlIndex)
    persist(nextControls, 'Removed control from diagram step')
    setSelectedControlIndex(Math.min(selectedControlIndex, Math.max(0, nextControls.length - 1)))
    setInstanceEditor(null); setShowErrors(false); setActionError('')
  }
  const filteredNodes = nodes.filter((node) => `${node.label.text || ''} ${node.node_type}`.toLowerCase().includes(filter.trim().toLowerCase()))
  const controlCount = Object.values(draftControls).reduce((total, values) => total + values.length, 0)

  return <aside className="bpmn-controls-panel" aria-label="BPMN controls">
    <header><div><span>Controls</span><h2>Controls</h2><p>{process.label.text} · {controlCount} control{controlCount === 1 ? '' : 's'}</p>{!canEditControls && <p className="bpmn-controls-readonly">Read only · you need process authorisation to change controls.</p>}</div><button type="button" aria-label="Close controls" onClick={onClose}>×</button></header>
    <details className="bpmn-controls-access"><summary>Process authorisation <span>{draftAccess.enabled ? 'Enabled' : 'Off'}</span></summary><p>Limit control editing to explicitly authorised project editors.</p><label className="bpmn-check"><input type="checkbox" checked={draftAccess.enabled} disabled={!canManageAccess} onChange={(event) => setDraftAccess((current) => ({ ...current, enabled: event.target.checked }))} /> Protect control editing</label>{draftAccess.enabled && <div className="bpmn-controls-users">{users.filter((user) => user.role !== 'viewer').map((user) => <label key={user.user_id}><input type="checkbox" disabled={!canManageAccess} checked={draftAccess.authorized_user_ids.includes(user.user_id)} onChange={() => setDraftAccess((current) => ({ ...current, authorized_user_ids: current.authorized_user_ids.includes(user.user_id) ? current.authorized_user_ids.filter((id) => id !== user.user_id) : [...current.authorized_user_ids, user.user_id] }))} /><span>{user.display_name}<small>{user.role}</small></span></label>)}</div>}<button type="button" disabled={!canManageAccess} onClick={() => { const authorized_user_ids = draftAccess.enabled && !draftAccess.authorized_user_ids.length ? [currentUserId] : draftAccess.authorized_user_ids; const next = { ...draftAccess, authorized_user_ids }; store.actions.updateNode(process.id, { payload: { ...process.payload, [BPMN_CONTROLS_ACCESS_ATTR]: next } }); setDraftAccess(next) }}>Save authorisation</button></details>
    <div className="bpmn-controls-body"><section className="bpmn-controls-steps"><label>Find process step<input type="search" value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="Search BPMN elements…" /></label><div>{filteredNodes.map((node) => <button type="button" disabled={publishing} className={selectedNode?.id === node.id ? 'active' : ''} key={node.id} onClick={() => { setSelectedNodeId(node.id); setSelectedControlIndex(0); setShowErrors(false); setActionError('') }}><span><strong>{node.label.text || node.node_type}</strong><small>{labelize(node.node_type.replace('bpmn', ''))}</small></span><i aria-label={`${(draftControls[node.id] || []).length} controls`}>{(draftControls[node.id] || []).length}</i></button>)}</div>{!nodes.length && <div className="bpmn-controls-empty"><p>Add a BPMN element before attaching controls.</p><button type="button" onClick={onAddContent}>Add content</button></div>}</section>
      <section className="bpmn-controls-editor">{selectedNode && <><div className="bpmn-controls-editor__heading"><div><span>Selected step</span><h3>{selectedNode.label.text}</h3></div><button type="button" disabled={!canEditControls || publishing} onClick={addControl}>＋ Add control</button></div>{controls.length > 0 && <div className="bpmn-control-tabs">{controls.map((control, index) => <button type="button" disabled={publishing} className={index === selectedControlIndex ? 'active' : ''} key={control.id} onClick={() => { setSelectedControlIndex(index); setShowErrors(false); setActionError('') }}>{control.name || control.control_id}</button>)}</div>}
        {selectedControl && definition ? <div className="control-configurator">
          <div className="control-rule-summary"><span>{definition.publicationState === 'published' ? `Published · v${definition.version}` : 'Draft'}</span></div>
          <section><h4>Control</h4>
            <label>Control name<input disabled={locked} value={definition.name} aria-invalid={!!errors.name} aria-describedby={errors.name ? 'control-name-error' : undefined} onChange={event => updateDefinition(release => ({ ...release, name: event.target.value }))} />{errors.name && <span id="control-name-error" className="control-field-error">{errors.name}</span>}</label>
            <label>Description<textarea disabled={locked} value={definition.purpose} onChange={event => updateDefinition(release => ({ ...release, purpose: event.target.value }))} /></label>
          </section>
          <section className="control-parameters"><h4>Parameters</h4>
            <label>Matching<select disabled={locked} value={definition.match} onChange={event => updateDefinition(release => ({ ...release, match: event.target.value as 'all' | 'any' }))}><option value="all">Match all</option><option value="any">Match any</option></select></label>
            {definition.parameters.map((row, index) => <ControlParameterEditor key={row.id} row={row} index={index} disabled={locked} errors={errors} onChange={next => updateDefinition(release => ({ ...release, parameters: release.parameters.map(parameter => parameter.id === row.id ? next : parameter) }))} onRemove={() => updateDefinition(release => ({ ...release, parameters: release.parameters.filter(parameter => parameter.id !== row.id) }))} />)}
            {errors.parameters && <p className="control-field-error" role="alert">{errors.parameters}</p>}
            <button type="button" disabled={locked} onClick={() => updateDefinition(release => ({ ...release, parameters: [...release.parameters, makeControlParameter()] }))}>+ Add parameter</button>
          </section>
          <section><h4>Evidence</h4><label>Evidence requirements<textarea rows={2} disabled={locked} value={definition.evidenceRequirements.join(', ')} onChange={event => updateDefinition(release => ({ ...release, evidenceRequirements: event.target.value.split(',').map(value => value.trim()).filter(Boolean) }))} /></label><label>Control owner<select disabled={locked} value={selectedControl.owner_user_id || ''} onChange={event => { const user = users.find(candidate => candidate.user_id === event.target.value); updateControl({ owner_user_id: user?.user_id || null, owner_label: user?.display_name || '' }) }}><option value="">Unassigned</option>{users.map(user => <option key={user.user_id} value={user.user_id}>{user.display_name}</option>)}</select></label></section>
          <section><h4>Versions</h4><p>Definition v{definition.version} · Process {definition.bpmn.processVersion}</p><p>{definition.publicationState === 'published' ? 'This release is immutable. Create a new version to change it.' : 'Saving keeps a draft. Publishing creates an immutable definition release.'}</p></section>
          <section className="control-instances"><div className="control-instances-heading"><div><h4>Control instances</h4><p>Keep this control as the default, then override selected values for particular geographies, clients, or engagements.</p></div><button type="button" aria-label="Add control instance" aria-expanded={instanceEditor?.mode === 'create'} aria-controls="control-instance-editor" disabled={!canEditControls || publishing || definition.publicationState !== 'published' || !!instanceEditor} onClick={() => void openNewInstance()}>＋ Add control instance</button></div>
            {definition.publicationState !== 'published' && <p className="control-instance-help">Publish the default control first.</p>}
            {!!instances.length && <div className="control-instance-list">{instances.map((instance) => {
              const updateAvailable = instanceNeedsUpdate(instance, definition)
              return <article key={instance.id}><header><div><strong>{controlInstanceScopeSummary(instance.scope)}</strong><span>Default v{instance.controlVersion} · {instance.overrides.length} override{instance.overrides.length === 1 ? '' : 's'}</span></div>{updateAvailable && <b>Update available</b>}</header><ul>{instance.overrides.map((override) => <li key={override.parameterId}>{instanceOverrideSummary(instance, override)}</li>)}</ul><p>{instance.effectiveFrom || instance.effectiveTo ? `${instance.effectiveFrom || 'Any time'} → ${instance.effectiveTo || 'No end date'}` : 'No effective-date restriction'}</p><div><button type="button" disabled={!canEditControls || !!instanceEditor} onClick={() => setInstanceEditor({ mode: 'edit', instance })}>Edit</button>{updateAvailable && definition.publicationState === 'published' && <button type="button" disabled={!canEditControls || !!instanceEditor} onClick={() => setInstanceEditor({ mode: 'review', instance })}>Review update</button>}<button type="button" disabled={!canEditControls || !!instanceEditor} onClick={() => deleteInstance(instance)}>Delete</button></div></article>
            })}</div>}
            {instanceEditor && <ControlInstanceEditor instance={instanceEditor.instance} siblings={instances} mode={instanceEditor.mode} currentDefinition={instanceEditor.mode === 'review' ? definition : undefined} disabled={!canEditControls} onCancel={() => setInstanceEditor(null)} onSave={saveInstance} />}
          </section>
          <details className="control-technical"><summary>Technical details</summary><dl><dt>Control key</dt><dd>{definition.controlKey}</dd><dt>Element</dt><dd>{definition.bpmn.elementId}</dd><dt>Contract</dt><dd>{originalDefinition?.publicationState === 'published' ? originalDefinition.contract : definition.contract}</dd><dt>Digest</dt><dd>{(originalDefinition?.publicationState === 'published' ? originalDefinition.definitionDigest : definition.definitionDigest) || 'Created on publication'}</dd></dl><button type="button" onClick={download}>Download JSON contract</button></details>
          {actionError && <p role="alert" className="control-field-error">{actionError}</p>}
          <div className="control-actions"><button type="button" disabled={locked} onClick={save}>Save draft</button>{definition.publicationState === 'published' ? <button type="button" disabled={!canEditControls} onClick={() => updateDefinition((release) => ({ ...release, version: release.version + 1, publicationState: 'draft', definitionDigest: null, publishedAt: null }))}>Create new version</button> : <button type="button" className="primary-button" disabled={locked} onClick={publish}>{publishing ? 'Publishing…' : 'Publish control definition'}</button>}</div>
        </div> : selectedControl ? <div className="legacy-control"><h4>Control</h4><p>Add parameters to this control to define its rules.</p><dl><dt>Name</dt><dd>{selectedControl.name || selectedControl.control_id}</dd><dt>Description</dt><dd>{selectedControl.description || '—'}</dd><dt>Owner</dt><dd>{selectedControl.owner_label || 'Unassigned'}</dd><dt>Status</dt><dd>{labelize(selectedControl.status)}</dd></dl><button type="button" disabled={!canEditControls} onClick={() => updateControl({ _costruct_control_definition: editableControlDefinition(selectedControl, { processId: elementId(process), processVersion: String(process.payload.bpmn_process_version || '1.0.0'), elementId: elementId(selectedNode) }) })}>Add parameters</button></div> : <div className="bpmn-controls-empty"><p>No controls are attached to this step.</p><button type="button" disabled={!canEditControls || publishing} onClick={addControl}>Add control</button></div>}
        {selectedControl && <section className="control-removal" aria-label="Remove control"><div><strong>Remove from this step</strong><p>Detach this control, its definition, and any scoped instances from the selected BPMN element.</p></div><button type="button" disabled={!canEditControls || publishing || !!instanceEditor} onClick={() => void removeControl()}>Remove control</button></section>}</>}</section></div>
  </aside>
}
