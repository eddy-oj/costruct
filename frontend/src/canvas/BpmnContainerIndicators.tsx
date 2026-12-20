import { useEffect, useMemo, useRef, useState } from 'react'
import { useStore } from '@nanostores/react'
import type { Camera, CanvasNode } from '../types'
import { bpmnDraftStates } from '../bpmnDrafts'
import type { CanvasStore } from './engine/store'
type BpmnEditTarget = 'element' | 'process' | 'pool'
import { bpmnContainerStates, type BpmnContainerIssue } from './bpmnContainerState'
import { bpmnIssueNodes, canEditBpmnNode, highlightBpmnIssue } from './bpmnIssueActions'
import { bpmnCanvasWarningsVisible } from './bpmnWarningVisibility'
import { createCameraProjector } from './cameraTransform'
import { envelopeIntersectsViewport, projectedNodeEnvelope } from './engine/sceneBudget'
import { isCanvasLayerHidden } from './layers'
import './BpmnContainerIndicators.css'

type Props = { store: CanvasStore; camera: Camera; viewport: {width: number; height: number}; readOnly?: boolean; onEdit?: (nodeId: string, target?: BpmnEditTarget) => void; onValidate?: (processId: string) => void }
const bounded = (value: number, low: number, high: number) => Math.max(low, Math.min(value, Math.max(low, high)))

/** On-canvas BPMN status badges, shown only when the user turns canvas warnings on. */
export function BpmnContainerIndicators(props: Props) {
  return useStore(bpmnCanvasWarningsVisible) ? <BpmnContainerBadges {...props} /> : null
}

function BpmnContainerBadges({ store, camera, viewport, readOnly = false, onEdit, onValidate }: Props) {
  const revision = useStore(store.$revision), dataRevision = useStore(store.$dataRevision)
  const drafts = useStore(bpmnDraftStates), activeLayer = useStore(store.$activeLayer), floor = useStore(store.$floorSpacing)
  const [openId, setOpenId] = useState<string | null>(null)
  const panel = useRef<HTMLDivElement>(null)
  const [issueLimit, setIssueLimit] = useState(50)
  const states = useMemo(() => bpmnContainerStates(store.doc.board, store.data.snapshot, drafts), [store, revision, dataRevision, drafts])
  const projector = createCameraProjector(camera, viewport)
  const visible = states.filter(state => !state.process.hidden && state.process.layer_index === activeLayer && !isCanvasLayerHidden(store.doc.board, activeLayer)).map(state => {
    const node = state.process
    const height = camera.pitch < Math.PI / 2 - .02 ? node.layer_index * floor + (Number(node.lift) || 0) : 0
    const envelope = projectedNodeEnvelope(node, { width: node.width, height: node.height }, height, projector)
    if (!viewport.width || !viewport.height || !envelopeIntersectsViewport(envelope, viewport, 0)) return null
    const point = projector.project(node.x + 12, node.y + 12, height)
    // A large plane can cross the camera near plane while its header is
    // behind the camera. Keep the status on its visible viewport portion.
    const left = point.visible ? point.x : (envelope?.left || 0) + 12
    const top = point.visible ? point.y : (envelope?.top || 0) + 12
    return { ...state, left: bounded(left, 12, viewport.width - 232), top: bounded(top, 12, viewport.height - 44) }
  }).filter((state): state is NonNullable<typeof state> => Boolean(state))
  const open = visible.find(state => state.process.id === openId)
  useEffect(() => { if (openId && !states.some(state => state.process.id === openId)) setOpenId(null) }, [openId, states])
  useEffect(() => { if (openId) { setIssueLimit(50); panel.current?.querySelector<HTMLButtonElement>('button')?.focus() } }, [openId])
  const canEdit = (node: CanvasNode) => canEditBpmnNode(store, node, readOnly)
  const targets = (issue: BpmnContainerIssue) => bpmnIssueNodes(store, issue)
  const highlight = (issue: BpmnContainerIssue) => highlightBpmnIssue(store, issue)
  return <>
    {visible.map(state => <button key={state.process.id} type="button" className={`bpmn-container-indicator ${state.issues.length ? 'bpmn-container-indicator--issues' : ''}`} data-bpmn-container-status={state.process.id} style={{ left: state.left, top: state.top }} aria-label={`Review BPMN status for ${state.process.label.text || 'process'}`} aria-live="polite" aria-atomic="true" aria-expanded={state.process.id === openId} onPointerDown={event => event.stopPropagation()} onClick={() => setOpenId(state.process.id)}>
      {state.issues.length ? `⚠ ${state.issues.length} ${state.issues.length === 1 ? 'issue' : 'issues'}` : state.dirty ? 'Unsaved · not validated' : 'Saved · not validated'}{state.issues.length && state.dirty ? ' · unsaved' : ''}
    </button>)}
    {open && <div ref={panel} className="bpmn-container-issues" role="dialog" aria-modal="false" aria-label={`BPMN issues for ${open.process.label.text || 'process'}`} style={{ left: bounded(open.left, 12, viewport.width - 432), top: bounded(open.top + 38, 12, viewport.height - Math.min(430, viewport.height * .65) - 12) }} onPointerDown={event => event.stopPropagation()} onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setOpenId(null) } }}>
      <header><strong>{open.process.label.text || 'BPMN process'}</strong><button type="button" onClick={() => setOpenId(null)} aria-label="Close BPMN issues">×</button></header>
      <p role="status">{open.dirty ? 'These changes have not been saved yet. You can keep editing.' : open.savedDraft ? 'Your changes are saved as a draft. Validate when you are ready.' : 'These issues do not prevent draft editing.'}</p>
      {open.issues.length ? <ul>{open.issues.slice(0, issueLimit).map(issue => <li key={issue.key}><p>{issue.message}</p><div>
        <button type="button" onClick={() => highlight(issue)} disabled={!targets(issue).length && !issue.edgeIds.length}>Highlight</button>
        {onEdit && canEdit(open.process) && targets(issue).some(canEdit) && <button type="button" onClick={() => { const node = targets(issue).find(canEdit)!; highlight(issue); onEdit(node.id, node.node_type === 'bpmnContainer' ? 'process' : node.node_type === 'bpmnPool' ? 'pool' : 'element'); setOpenId(null) }}>Edit element</button>}
      </div></li>)}</ul> : <p>No issues found by the quick checks. Full validation has not run for these changes.</p>}
      {open.issues.length > issueLimit && <button type="button" onClick={() => setIssueLimit(value => value + 50)}>Show {Math.min(50, open.issues.length - issueLimit)} more issues</button>}
      {onValidate && canEdit(open.process) && <button type="button" disabled={open.dirty} onClick={() => onValidate(open.process.id)}>Validate process</button>}
    </div>}
  </>
}
