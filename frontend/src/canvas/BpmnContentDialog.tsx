import { laneAdoptionReason } from './bpmnLaneSelection'
import { FormEvent, useEffect, useMemo, useState } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import type { BpmnNodeKind, CanvasNode, DatabaseInstance, DatabaseTable, ModelObject } from '../types'
import { BPMN_NODE_OPTIONS, bpmnProcessForNode, bpmnPoolForNode, directBpmnLanes, nodeDescendants } from './bpmn'
import type { CanvasStore } from './engine/store'
import './BpmnContentDialog.css'

export type BpmnLaneMode = 'new' | 'explorer' | 'record'

export interface BpmnLaneDraft {
  mode: BpmnLaneMode
  label: string
  parentId: string
  sourceId: string
  source: ModelObject | null
}

export interface BpmnContentValue {
  kind: Exclude<BpmnNodeKind, 'bpmnContainer' | 'bpmnDataInput' | 'bpmnDataOutput'>
  label: string
  parentId: string
  payload: Record<string, unknown>
  adoptLaneIds: string[]
  source: ModelObject | null
}

export function BpmnContentDialog({
  store, container, initialKind = 'bpmnTask', initialLabel = '', source = null, initialLaneDraft = null, initialAdoptLaneIds = [],
  explorerItems = [], databaseInstances = [], instanceTables = {}, onLoadTables, onBrowseRecord,
  definitionLibraryEnabled = false, onClose, onInsert, onStartConnection,
}: {
  store: CanvasStore
  container: CanvasNode
  initialKind?: BpmnContentValue['kind']
  initialLabel?: string
  source?: ModelObject | null
  initialAdoptLaneIds?: string[]
  initialLaneDraft?: BpmnLaneDraft | null
  definitionLibraryEnabled?: boolean
  explorerItems?: ModelObject[]
  databaseInstances?: DatabaseInstance[]
  instanceTables?: Record<string, { loading: boolean; tables: DatabaseTable[]; error: string }>
  onLoadTables?: (instance: DatabaseInstance) => void
  onBrowseRecord?: (instance: DatabaseInstance, table: DatabaseTable, draft: BpmnLaneDraft) => void
  onClose: () => void
  onInsert: (value: BpmnContentValue) => void | Promise<void>
  onStartConnection?: (tool: 'line' | 'arrow') => void
}) {
  const process = bpmnProcessForNode(store.doc.board, container) || container
  const contentParents = useMemo(() => {
    const lanes = container.node_type === 'bpmnLane' ? [] : directBpmnLanes(store.doc.board, container.id)
    const subprocesses = nodeDescendants(store.doc.board, container.id).filter(node => node.node_type === 'bpmnSubProcess')
    return [container, ...lanes, ...subprocesses]
  }, [container, store])
  const structuralParents = useMemo(() => [process, ...nodeDescendants(store.doc.board, process.id).filter((node) => node.node_type === 'bpmnPool')], [process, store])
  const structuralParent = useMemo(() => {
    if (container.node_type === 'bpmnPool' || container.node_type === 'bpmnContainer') return container
    if (container.node_type === 'bpmnLane' && container.parent_node_id) {
      const parent = store.doc.board.nodes[container.parent_node_id]
      if (parent && ['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return parent
    }
    return process
  }, [container, process, store])
  // A Group frames work across lanes, so it sits on a process, pool or subprocess.
  const groupParents = useMemo(() => [structuralParent, ...contentParents.filter((item) => item.node_type !== 'bpmnLane' && item.id !== structuralParent.id)], [contentParents, structuralParent])
  const defaultParentId = (next: BpmnContentValue['kind']) => next === 'bpmnLane' ? initialLaneDraft?.parentId || structuralParent.id
    : next === 'bpmnGroup' ? groupParents[0].id
      : contentParents.find((item) => item.node_type === 'bpmnLane')?.id || container.id
  const availablePoolLanes = Object.values(store.doc.board.nodes).filter(n => n.node_type === 'bpmnLane' && bpmnProcessForNode(store.doc.board, n)?.id === process.id).sort((a,b) => a.y-b.y || a.x-b.x)
  const protectedIds = new Set(Object.values(store.doc.board.nodes).filter(n => store.data?.snapshot.access?.modelObjects?.[n.model_object_id || ''] === 'view').map(n => n.id))
  const poolLaneGroups = [...new Set(availablePoolLanes.map(n => bpmnPoolForNode(store.doc.board,n)?.id || ''))]
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const sourceLabel = source?.name || initialLabel
  const defaultLaneLabel = `Lane ${directBpmnLanes(store.doc.board, structuralParent.id).length + 1}`
  const initialLaneSource = initialLaneDraft?.source || source
  const [kind, setKind] = useState<BpmnContentValue['kind']>(initialKind)
  const [label, setLabel] = useState(initialLaneDraft?.label || sourceLabel || (initialKind === 'bpmnLane' ? defaultLaneLabel : BPMN_NODE_OPTIONS.find((item) => item.kind === initialKind)?.defaultLabel || 'Task'))
  const [parentId, setParentId] = useState(initialLaneDraft?.parentId || defaultParentId(initialKind))
  const [adoptLaneIds, setAdoptLaneIds] = useState<string[]>(() => initialAdoptLaneIds.filter(id => { const lane=store.doc.board.nodes[id]; return lane && !laneAdoptionReason(store.doc.board,lane,protectedIds) }))
  const [marker, setMarker] = useState('')
  const [laneMode, setLaneMode] = useState<BpmnLaneMode>(initialLaneDraft?.mode || (initialLaneSource?.object_type === 'linkedRecord' ? 'record' : initialLaneSource ? 'explorer' : 'new'))
  const [laneSourceId, setLaneSourceId] = useState(initialLaneDraft?.sourceId || initialLaneSource?.id || '')
  const [query, setQuery] = useState('')
  const [instanceId, setInstanceId] = useState(databaseInstances[0]?.id || '')
  const [tableName, setTableName] = useState('')
  const option = BPMN_NODE_OPTIONS.find((item) => item.kind === kind)!
  const selectedExplorerSource = explorerItems.find((item) => item.id === laneSourceId)
    || (initialLaneSource?.object_type !== 'linkedRecord' && initialLaneSource?.id === laneSourceId ? initialLaneSource : null)
  const selectedRecordSource = initialLaneSource?.object_type === 'linkedRecord' ? initialLaneSource : null
  const selectedLaneSource = laneMode === 'record' ? selectedRecordSource : laneMode === 'explorer' ? selectedExplorerSource : null
  const selectedInstance = databaseInstances.find((item) => item.id === instanceId)
  const tableState = selectedInstance ? instanceTables[selectedInstance.id] : undefined
  const selectedTable = tableState?.tables.find((table) => table.qualified_name === tableName)
  const filteredItems = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return explorerItems.filter((item) => !needle || item.name.toLowerCase().includes(needle) || item.object_type.toLowerCase().includes(needle))
  }, [explorerItems, query])

  useEffect(() => {
    if (kind === 'bpmnLane' && laneMode === 'record' && selectedInstance && !tableState) onLoadTables?.(selectedInstance)
  }, [kind, laneMode, selectedInstance, tableState, onLoadTables])

  const laneDraft = (): BpmnLaneDraft => ({ mode: laneMode, label, parentId, sourceId: laneSourceId, source: selectedLaneSource })
  const chooseLaneMode = (next: BpmnLaneMode) => {
    setLaneMode(next)
    if (next === 'new') { setLaneSourceId(''); setLabel(defaultLaneLabel) }
    if (next === 'explorer') {
      const nextSource = initialLaneSource?.object_type !== 'linkedRecord' ? initialLaneSource : null
      setLaneSourceId(nextSource?.id || '')
      setLabel(nextSource?.name || defaultLaneLabel)
    }
    if (next === 'record') {
      setLaneSourceId(selectedRecordSource?.id || '')
      setLabel(selectedRecordSource?.name || defaultLaneLabel)
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (kind === 'bpmnLane' && laneMode !== 'new' && !selectedLaneSource) return
    const payload = kind === 'bpmnGateway' ? { bpmn_gateway_type: marker || 'exclusive' }
      : ['bpmnStartEvent', 'bpmnBoundaryEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent'].includes(kind) ? { bpmn_event_definition: marker }
        : kind === 'bpmnTask' ? { bpmn_task_type: marker || 'task' } : {}
    if (saving) return
    setSaving(true); setError('')
    try { await onInsert({ kind, label: label.trim() || option.defaultLabel, parentId: kind === 'bpmnPool' ? process.id : parentId, payload, adoptLaneIds, source: kind === 'bpmnLane' ? selectedLaneSource : source }) } catch (reason) { setError((reason as Error).message) } finally { setSaving(false) }
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => !saving && event.target === event.currentTarget && onClose()}>
    <form className="insert-dialog bpmn-content-dialog" role="dialog" aria-modal="true" aria-labelledby="bpmn-content-title" onSubmit={submit}>
      <header className="bpmn-dialog__header"><div><span>BPMN process map</span><h2 id="bpmn-content-title">Add process content</h2></div><button type="button" aria-label="Close" disabled={saving} onClick={onClose}>×</button></header>
      <div className="bpmn-content-types" role="radiogroup" aria-label="BPMN element type">
        {BPMN_NODE_OPTIONS.map((item) => <button type="button" role="radio" aria-checked={kind === item.kind} className={kind === item.kind ? 'active' : ''} key={item.kind} onClick={() => {
          setKind(item.kind)
          setLabel(item.kind === 'bpmnLane' ? initialLaneDraft?.label || sourceLabel || defaultLaneLabel : sourceLabel || item.defaultLabel)
          setMarker('')
          setParentId(defaultParentId(item.kind))
        }}><strong>{item.label}</strong><small>{item.description}</small></button>)}
      </div>
      <section className="bpmn-connectors" aria-labelledby="bpmn-connectors-title">
        <h3 id="bpmn-connectors-title">Connectors</h3>
        <div className="bpmn-connector-tiles">
          <button type="button" onClick={() => onStartConnection?.('line')}><strong>Association line</strong><span role="img" aria-label="Dotted association line preview"><svg viewBox="0 0 180 24"><line x1="8" y1="12" x2="172" y2="12" /></svg></span></button>
          <button type="button" onClick={() => onStartConnection?.('arrow')}><strong>Sequence / message flow</strong><span role="img" aria-label="Sequence and message flow previews"><svg viewBox="0 0 180 36"><defs><marker id="bpmn-sequence-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" /></marker><marker id="bpmn-message-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 1 1 L 9 5 L 1 9" /></marker></defs><line className="sequence" x1="8" y1="10" x2="170" y2="10" markerEnd="url(#bpmn-sequence-arrow)" /><circle cx="10" cy="27" r="4" /><line className="message" x1="14" y1="27" x2="170" y2="27" markerEnd="url(#bpmn-message-arrow)" /></svg></span></button>
        </div>
      </section>
      {kind === 'bpmnLane' ? <section className="bpmn-lane-context" aria-labelledby="bpmn-lane-context-title">
        <div className="bpmn-lane-context__heading"><h3 id="bpmn-lane-context-title">Lane details</h3><p>Name the lane or link it to existing project data, then choose where it belongs.</p></div>
        <div className="bpmn-lane-dialog__modes" role="tablist" aria-label="Lane source"><button type="button" role="tab" aria-selected={laneMode === 'new'} className={laneMode === 'new' ? 'active' : ''} onClick={() => chooseLaneMode('new')}><strong>New lane</strong><small>Enter a new name</small></button><button type="button" role="tab" aria-selected={laneMode === 'explorer'} className={laneMode === 'explorer' ? 'active' : ''} onClick={() => chooseLaneMode('explorer')}><strong>Explorer item</strong><small>Link an existing item</small></button><button type="button" role="tab" aria-selected={laneMode === 'record'} className={laneMode === 'record' ? 'active' : ''} onClick={() => chooseLaneMode('record')}><strong>Database record</strong><small>Select one record</small></button></div>
        {laneMode === 'explorer' && <div className="bpmn-lane-dialog__source"><label>Search Explorer<input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search by name or type…" autoFocus={shouldAutoFocusModalInput()} /></label><label>Explorer item<select value={laneSourceId} onChange={(event) => { const nextSource = explorerItems.find((item) => item.id === event.target.value); setLaneSourceId(event.target.value); if (nextSource) setLabel(nextSource.name) }}><option value="">Select an item…</option>{filteredItems.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.object_type}</option>)}</select></label></div>}
        {laneMode === 'record' && !selectedRecordSource && <div className="bpmn-lane-dialog__source">{!databaseInstances.length && <p>No database instances with record browsing are available.</p>}{!!databaseInstances.length && <><label>Database instance<select value={instanceId} onChange={(event) => { setInstanceId(event.target.value); setTableName('') }}><option value="">Select an instance…</option>{databaseInstances.map((instance) => <option key={instance.id} value={instance.id}>{instance.name} · {instance.environment}</option>)}</select></label><label>Table<select value={tableName} disabled={!tableState || tableState.loading} onChange={(event) => setTableName(event.target.value)}><option value="">{tableState?.loading ? 'Loading tables…' : 'Select a table…'}</option>{tableState?.tables.map((table) => <option key={table.qualified_name} value={table.qualified_name}>{table.qualified_name}</option>)}</select></label>{tableState?.error && <p className="error">{tableState.error} <button type="button" onClick={() => selectedInstance && onLoadTables?.(selectedInstance)}>Retry</button></p>}<button className="bpmn-lane-dialog__browse" type="button" disabled={!selectedInstance || !selectedTable} onClick={() => selectedInstance && selectedTable && onBrowseRecord?.(selectedInstance, selectedTable, laneDraft())}>Browse records…</button></>}</div>}
        {laneMode === 'record' && selectedRecordSource && <p className="bpmn-lane-dialog__selected">Selected database record: <strong>{selectedRecordSource.name}</strong></p>}
        <div className="bpmn-dialog__fields"><label>Lane name<input value={label} onChange={(event) => setLabel(event.target.value)} autoFocus={laneMode === 'new' && shouldAutoFocusModalInput()} /></label><label>Place inside<select value={parentId} required onChange={(event) => setParentId(event.target.value)}>{structuralParents.map((item) => <option key={item.id} value={item.id}>{item.node_type === 'bpmnPool' ? 'Pool' : 'Process'} · {item.label.text}</option>)}</select></label></div>
      </section> : <div className="bpmn-dialog__fields">
        <label>Label<input aria-label={kind === 'bpmnPool' ? 'BPMN pool label' : 'BPMN element label'} list={kind === 'bpmnPool' && definitionLibraryEnabled ? 'library-new-pool-name-suggestions' : undefined} value={label} onChange={(event) => setLabel(event.target.value)} autoFocus={shouldAutoFocusModalInput()} />{kind === 'bpmnPool' && definitionLibraryEnabled && <span className="create-item-dialog__field-help bpmn-dialog__guidance">Suggested: choose the participant boundary when it fits. Other names remain available.</span>}</label>
        {kind === 'bpmnPool' && definitionLibraryEnabled && <datalist id="library-new-pool-name-suggestions"><option value="Client roles" /><option value="Platform roles" /><option value="MSP roles" /><option value="Third-party roles" /></datalist>}
        {kind !== 'bpmnPool' && <label>Place inside<select value={parentId} onChange={(event) => setParentId(event.target.value)}>{(kind === 'bpmnGroup' ? groupParents : contentParents).map((item) => <option key={item.id} value={item.id}>{item.node_type === 'bpmnLane' ? 'Lane' : item.node_type === 'bpmnPool' ? 'Pool' : item.node_type === 'bpmnSubProcess' ? 'Subprocess' : 'Process'} · {item.label.text}</option>)}</select></label>}
        {kind === 'bpmnPool' && availablePoolLanes.length > 0 && <fieldset><legend>Move existing lanes into this pool</legend>{poolLaneGroups.map(poolId => <section key={poolId || 'outside'}><h4>{poolId ? store.doc.board.nodes[poolId].label.text || 'Pool' : 'Outside a pool'}</h4>{availablePoolLanes.filter(lane => (bpmnPoolForNode(store.doc.board,lane)?.id || '') === poolId).map(lane => { const reason = laneAdoptionReason(store.doc.board,lane,protectedIds); return <label key={lane.id}><input type="checkbox" disabled={Boolean(reason) || saving} checked={adoptLaneIds.includes(lane.id)} onChange={() => setAdoptLaneIds(current => current.includes(lane.id) ? current.filter(id => id !== lane.id) : [...current,lane.id])} /> {lane.label.text || 'Lane'}{reason && <small> · {reason}</small>}</label> })}</section>)}</fieldset>}
        {kind === 'bpmnGateway' && <label>Gateway type<select value={marker || 'exclusive'} onChange={(event) => setMarker(event.target.value)}><option value="exclusive">Exclusive (X)</option><option value="parallel">Parallel (+)</option><option value="inclusive">Inclusive (O)</option><option value="event_based">Event based</option></select></label>}
        {['bpmnStartEvent', 'bpmnBoundaryEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent'].includes(kind) && <label>Event definition<select value={marker} onChange={(event) => setMarker(event.target.value)}><option value="">None</option><option value="message">Message</option><option value="timer">Timer</option><option value="signal">Signal</option><option value="error">Error</option><option value="conditional">Conditional</option><option value="escalation">Escalation</option><option value="compensation">Compensation</option><option value="terminate">Terminate</option></select></label>}
        {kind === 'bpmnTask' && <label>Task type<select value={marker || 'task'} onChange={(event) => setMarker(event.target.value)}><option value="task">Task</option><option value="userTask">User task</option><option value="serviceTask">Service task</option><option value="manualTask">Manual task</option><option value="scriptTask">Script task</option><option value="businessRuleTask">Business rule task</option><option value="sendTask">Send task</option><option value="receiveTask">Receive task</option></select></label>}
      </div>}
      {error && <p role="alert" className="error">{error}</p>}
      <footer><button type="button" disabled={saving} onClick={onClose}>Cancel</button><button className="primary-button" disabled={saving || (kind === 'bpmnLane' && laneMode !== 'new' && !selectedLaneSource)}>Add {option.label}</button></footer>
    </form>
  </div>
}
