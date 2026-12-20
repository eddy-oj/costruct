import { BPMN_PENDING_FIELDS, BPMN_PENDING_REQUEST, acknowledgePendingBpmnEdit, bpmnRecoveryError, type BpmnEditRecovery, type PendingBpmnEdit } from './bpmnEditRecovery'
import { authSessionRevision, assertAuthSession } from '../authSession'
import { api } from '../api'
import { readBpmnNormativeAuthority, isTransientNormativeConflict, type BpmnNormativeAuthorityRevision } from '../bpmnNormativeAuthority'
import type { BpmnElementEdit } from './BpmnEditDialog'
import type { CanvasStore } from './engine/store'
import type { BoardDocument, BpmnNormativeMutationResult, CanvasNode } from '../types'
import {
  bpmnProcessForNode, bpmnNodeSize, bpmnNodeDefaults, isBpmnFlow,
  isBpmnFlowNode,
} from './bpmn'

// Keep proposal ownership on the preview itself. The non-enumerable symbol
// survives editor hot reloads and cannot leak into canvas/API payloads.
const PENDING_FIELDS = BPMN_PENDING_FIELDS

export interface SaveBpmnElementOptions {
  store: CanvasStore
  projectId: string
  boardId: string
  canEdit: boolean
  getBoardRevision: () => number
  flushCurrentBoard: () => Promise<void>
  reloadCurrentBoard: (current?: () => boolean) => Promise<void>
  applyCanonicalResult?: (result: BpmnNormativeMutationResult, captured: BoardDocument) => boolean | void
  recovery?: BpmnEditRecovery
  afterCanonicalSave: () => Promise<void>
}

export async function saveBpmnElementEdit(options: SaveBpmnElementOptions, nodeId: string, edit: BpmnElementEdit) {
  const { store, projectId, boardId, canEdit } = options
    const storedNode = store.doc.board.nodes[nodeId]
    const priorPreview = store.$nodeEditPreviews.get()[nodeId]
    const pendingFields: ReadonlySet<string> = priorPreview
      ? Object.getOwnPropertyDescriptor(priorPreview, PENDING_FIELDS)?.value ?? new Set<string>() : new Set<string>()
    const node = storedNode ? { ...storedNode, ...priorPreview } : undefined
    const process = bpmnProcessForNode(store.doc.board, node)
    if (!node || !process || node.locked || process.locked || !canEdit) {
      throw new Error('This BPMN element cannot be edited here.')
    }
    const definition = process.model_object_id
      ? (store.data.snapshot.bpmnDefinitions || []).find((item) => item.processModelObjectId === process.model_object_id)
      : undefined
    const structural = ['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(node.node_type)
    if (structural && edit.nodeType !== node.node_type) throw new Error('Processes, pools and lanes cannot change type.')
    if (!structural && ['bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnDataInput', 'bpmnDataOutput'].includes(edit.nodeType)) {
      throw new Error('Choose a supported process element type.')
    }
    if ((node.node_type === 'bpmnBoundaryEvent') !== (edit.nodeType === 'bpmnBoundaryEvent')) {
      throw new Error('Detach an attached boundary event before changing its element type.')
    }
    const subtype = edit.subtype === 'none' && edit.nodeType.includes('Event') ? ''
      : edit.subtype || (edit.nodeType === 'bpmnTask' ? 'task' : edit.nodeType === 'bpmnGateway' ? 'exclusive' : '')
    const priorSubtype = node.node_type === 'bpmnTask' ? String(node.payload.bpmn_task_type || 'task')
      : node.node_type === 'bpmnGateway' ? String(node.payload.bpmn_gateway_type || 'exclusive')
        : node.node_type.includes('Event') ? String(node.payload.bpmn_event_definition || '').replace(/^none$/, '') : ''
    const stableBinding = (value: unknown) => JSON.stringify(value ?? null, (_key, item) =>
      item && typeof item === 'object' && !Array.isArray(item)
        ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b))) : item)
    const sameBinding = (next: unknown, prior: unknown) => stableBinding(next) === stableBinding(prior)
    const actorBinding: BpmnElementEdit['actorBinding'] = edit.actorBinding !== undefined ? edit.actorBinding
      : node.node_type === 'bpmnLane' && pendingFields.has('bpmn_actor_binding') && priorPreview?.payload !== undefined
        ? (priorPreview.payload.bpmn_actor_binding as BpmnElementEdit['actorBinding']) ?? null
        : edit.actorBindingSourceRevisionId !== undefined
          ? (storedNode.payload.bpmn_actor_binding as BpmnElementEdit['actorBinding']) ?? null : undefined
    const priorActorRevision = (storedNode.payload.bpmn_actor_binding as {source_reference?: {revision_id?: string}} | undefined)?.source_reference?.revision_id ?? null
    const actorRevision = edit.actorBindingSourceRevisionId !== undefined ? edit.actorBindingSourceRevisionId
      : edit.actorBinding !== undefined && !sameBinding(edit.actorBinding, priorPreview?.payload?.bpmn_actor_binding)
        ? undefined : priorPreview?.payload?.bpmn_actor_binding_source_revision_id as string | null | undefined
    const actorChanged = (actorBinding !== undefined && !sameBinding(actorBinding, storedNode.payload.bpmn_actor_binding))
      || (actorRevision !== undefined && actorRevision !== priorActorRevision)
    const pendingBinding = <T>(explicit: T | null | undefined, key: string, applies: boolean): T | null | undefined =>
      explicit !== undefined ? explicit : applies && pendingFields.has(key) && priorPreview?.payload !== undefined
        ? (priorPreview.payload[key] as T | null | undefined) ?? null : undefined
    const agentApplies = [node.node_type, storedNode.node_type, edit.nodeType].some(kind => ['bpmnTask', 'bpmnSubProcess', 'bpmnCallActivity'].includes(kind))
      || storedNode.payload.bpmn_agent_activity_binding !== undefined
    const agentBinding = pendingBinding(edit.agentBinding, 'bpmn_agent_activity_binding', agentApplies)
    const viewBinding = pendingBinding(edit.viewBinding, 'bpmn_process_view_binding', node.node_type === 'bpmnContainer')
    const agentChanged = agentBinding !== undefined && !sameBinding(agentBinding, storedNode.payload.bpmn_agent_activity_binding)
    const viewChanged = viewBinding !== undefined && !sameBinding(viewBinding, storedNode.payload.bpmn_process_view_binding)
    const catalogueBinding = pendingBinding(edit.catalogueBinding, 'bpmn_process_catalogue_binding', node.node_type === 'bpmnContainer')
    const catalogueChanged = catalogueBinding !== undefined && !sameBinding(catalogueBinding, storedNode.payload.bpmn_process_catalogue_binding)
    const participantName = edit.participantName !== undefined ? edit.participantName.trim()
      : node.node_type === 'bpmnContainer' && pendingFields.has('bpmn_participant_name') && typeof priorPreview?.payload?.bpmn_participant_name === 'string'
        ? priorPreview.payload.bpmn_participant_name.trim() : undefined
    const participantChanged = participantName !== undefined && participantName !== String(storedNode.payload.bpmn_participant_name ?? '')
    const renameOnly = node.node_type === edit.nodeType && subtype === priorSubtype && !actorChanged && !agentChanged && !viewChanged && !catalogueChanged && !participantChanged
    const draftSupported = (!actorChanged || node.node_type === 'bpmnLane') && (!agentChanged || agentApplies)
      && (!viewChanged || node.node_type === 'bpmnContainer') && !catalogueChanged
    if (node.node_type !== edit.nodeType) {
      if (Object.values(store.doc.board.nodes).some((item) => item.node_type === 'bpmnBoundaryEvent' && item.parent_node_id === node.id) && edit.nodeType !== 'bpmnTask') {
        throw new Error('Detach this task’s boundary events before changing its type.')
      }
      if (!(draftSupported && definition?.normativeAuthority?.graphSha256) && !isBpmnFlowNode({ ...node, node_type: edit.nodeType }) && Object.values(store.doc.board.edges).some((edge) => isBpmnFlow(edge) && (edge.source_node_id === nodeId || edge.target_node_id === nodeId))) {
        throw new Error('Remove or reroute this element’s BPMN flows before changing its type.')
      }
    }
    const payload = { ...node.payload }
    delete payload.bpmn_task_type
    delete payload.bpmn_gateway_type
    delete payload.bpmn_event_definition
    if (edit.nodeType === 'bpmnTask') payload.bpmn_task_type = subtype || 'task'
    if (edit.nodeType === 'bpmnGateway') payload.bpmn_gateway_type = subtype || 'exclusive'
    if (edit.nodeType.includes('Event')) payload.bpmn_event_definition = subtype
    if (node.node_type === 'bpmnLane' && actorBinding !== undefined) {
      if (actorBinding) payload.bpmn_actor_binding = actorBinding
      else delete payload.bpmn_actor_binding
      if (actorRevision !== undefined) payload.bpmn_actor_binding_source_revision_id = actorRevision
      else delete payload.bpmn_actor_binding_source_revision_id
    }
    if (agentApplies && agentBinding !== undefined) {
      if (agentBinding) payload.bpmn_agent_activity_binding = agentBinding
      else delete payload.bpmn_agent_activity_binding
    }
    if (node.node_type === 'bpmnContainer' && viewBinding !== undefined) {
      if (viewBinding) payload.bpmn_process_view_binding = viewBinding
      else delete payload.bpmn_process_view_binding
    }
    if (node.node_type === 'bpmnContainer' && catalogueBinding !== undefined) {
      if (catalogueBinding) payload.bpmn_process_catalogue_binding = catalogueBinding
      else delete payload.bpmn_process_catalogue_binding
    }
    if (node.node_type === 'bpmnContainer' && participantName !== undefined) {
      payload.bpmn_participant_name = participantName
    }
    payload.bpmn_kind = edit.nodeType.replace(/^bpmn/, '').replace(/^[A-Z]/, (value) => value.toLowerCase())
    // A group's visible label is its stage name (the BPMN categoryValue).
    if (edit.nodeType === 'bpmnGroup') payload.bpmn_category_value = edit.name.trim()
    const size = node.node_type === edit.nodeType ? { width: node.width, height: node.height } : bpmnNodeSize(edit.nodeType)
    const defaults = bpmnNodeDefaults(edit.nodeType)
    const candidate: CanvasNode = {
      ...node,
      node_type: edit.nodeType,
      label: { ...node.label, anchor: defaults.label.anchor, text: edit.name },
      payload,
      width: size.width,
      height: size.height,
      x: node.x + (node.width - size.width) / 2,
      y: node.y + (node.height - size.height) / 2,
    }
    if (definition?.normativeAuthority?.graphSha256) {
      // Keep semantic previews separate from board diffs: pending movement can
      // finish saving without sending a canonical label through generic edits.
      const preview: Partial<CanvasNode> = { ...priorPreview, ...(renameOnly && edit.nodeType !== 'bpmnGroup' ? { label: candidate.label } : { node_type: candidate.node_type, label: candidate.label, payload: candidate.payload }) }
      if (node.node_type !== edit.nodeType && !draftSupported) Object.assign(preview, { width: candidate.width, height: candidate.height, x: candidate.x, y: candidate.y })
      const ownedFields = new Set(pendingFields)
      if (actorChanged) ownedFields.add('bpmn_actor_binding')
      if (agentChanged) ownedFields.add('bpmn_agent_activity_binding')
      if (viewChanged) ownedFields.add('bpmn_process_view_binding')
      if (participantChanged) ownedFields.add('bpmn_participant_name')
      if (catalogueChanged) ownedFields.add('bpmn_process_catalogue_binding')
      Object.defineProperty(preview, PENDING_FIELDS, { value: ownedFields })
      store.$nodeEditPreviews.set({ ...store.$nodeEditPreviews.get(), [nodeId]: preview })
      const operation = {
        kind: 'edit_element' as const,
        semantic_node_key: String(node.payload.bpmn_semantic_key || node.id),
        node_type: edit.nodeType,
        name: edit.name,
        subtype,
        ...(node.node_type === 'bpmnContainer' && participantChanged
          ? { primary_participant_name: participantName }
          : {}),
        ...(node.node_type === 'bpmnLane' && actorChanged
          ? { actor_binding: actorBinding }
          : {}),
        ...(node.node_type === 'bpmnLane' && actorChanged && actorRevision !== undefined
          ? { actor_binding_source_revision_id: actorRevision }
          : {}),
        ...(agentApplies && agentChanged
          ? { agent_binding: agentBinding }
          : {}),
        ...(node.node_type === 'bpmnContainer' && viewChanged
          ? { view_binding: viewBinding }
          : {}),
        ...(node.node_type === 'bpmnContainer' && catalogueChanged
          ? { catalogue_binding: catalogueBinding }
          : {}),
      }
      const entry: PendingBpmnEdit = { id: crypto.randomUUID(), projectId, boardId, definitionId: definition.id,
        processId: process.id, nodeId, operation, draft: draftSupported, attempted: false }
      Object.defineProperty(preview, BPMN_PENDING_REQUEST, { value: entry.id })
      if (options.recovery) await options.recovery.enqueue(entry)
      else {
        await sendPendingBpmnElementEdit(options, entry)
        acknowledgePendingBpmnEdit(store, entry)
      }
      return
    }
    store.actions.updateNode(nodeId, candidate)
  }

/** Send one durable intent, retaining its exact envelope when a reply is lost. */
export async function sendPendingBpmnElementEdit(options: SaveBpmnElementOptions, entry: PendingBpmnEdit, beforeRequest: () => void = () => {}, current: () => boolean = () => true) {
  const session = authSessionRevision()
  const check = () => {
    assertAuthSession(session)
    if (!current()) throw new Error('This board was closed. Reopen it to continue saving.')
  }
  const { store, projectId, boardId } = options
  check()
  const node = Object.hasOwn(store.doc.board.nodes, entry.nodeId) ? store.doc.board.nodes[entry.nodeId] : undefined
  const process = bpmnProcessForNode(store.doc.board, node)
  const definition = (store.data.snapshot.bpmnDefinitions || []).find(item => item.id === entry.definitionId)
  if (entry.projectId !== projectId || entry.boardId !== boardId || !node || !process || process.id !== entry.processId
    || !definition || definition.processModelObjectId !== process.model_object_id) {
    throw bpmnRecoveryError('This edited element is no longer available in this process. Restore it or review the local proposal.', 404)
  }
  if (!options.canEdit || node.locked || process.locked) throw bpmnRecoveryError('This process is now read-only or locked. Your local proposal is kept.', 403)
  await options.flushCurrentBoard()
  check()
  const currentNode = store.doc.board.nodes[entry.nodeId]
  if (!currentNode) throw bpmnRecoveryError('This edited element was removed while saving. The local proposal is kept.', 404)
  const key = String(currentNode.payload.bpmn_semantic_key || currentNode.id)
  if (!entry.attempted && entry.operation.semantic_node_key === currentNode.id && key !== currentNode.id) entry.operation.semantic_node_key = key
  if (entry.operation.semantic_node_key !== key) throw bpmnRecoveryError('This element has changed identity. Review its local proposal before saving.', 409)
  const captured = structuredClone(store.doc.board)
  const currentDefinition = (store.data.snapshot.bpmnDefinitions || []).find(item => item.id === definition.id) || definition
  if (!entry.request && !currentDefinition.normativeAuthority?.graphSha256) throw bpmnRecoveryError('Reopen or restore the saved process before saving this local proposal.', 422)
  let authority: BpmnNormativeAuthorityRevision | undefined
  let result: BpmnNormativeMutationResult | undefined
  for (let attempt = 0; attempt < 3; attempt++) {
    check()
    try {
      if (!entry.request || authority) entry.request = {
        format: 'costruct.bpmn.normative-mutation-request.v1', board_id: boardId, process_id: process.id, client_request_id: entry.id,
        expected_board_revision: authority?.board_revision ?? options.getBoardRevision(),
        expected_definition_revision: authority?.definition_revision ?? currentDefinition.revision,
        expected_graph_sha256: authority?.graph_sha256 ?? currentDefinition.normativeAuthority!.graphSha256!,
        version_label: 'Edit BPMN element', operations: [entry.operation],
      }
      if (entry.request.format !== 'costruct.bpmn.normative-mutation-request.v1') throw bpmnRecoveryError('This saved proposal belongs to another application.', 400)
      beforeRequest()
      result = await api.applyBpmnNormativeOperations(projectId, definition.id, entry.request, { draft: entry.draft })
      break
    } catch (error) {
      check()
      if (attempt === 2 || !isTransientNormativeConflict(error)) throw error
      authority = await readBpmnNormativeAuthority(projectId, definition.id, boardId, process.id)
      check()
    }
  }
  check()
  if (!result) throw new Error('The BPMN element change did not complete.')
  const stillOwned = () => { try { check(); return true } catch { return false } }
  if (result.changed_nodes?.length && options.applyCanonicalResult) {
    if (options.applyCanonicalResult(result, captured) === false) await options.reloadCurrentBoard(stillOwned)
  } else await options.reloadCurrentBoard(stillOwned)
  check()
  await options.afterCanonicalSave()
  check()
  window.setTimeout(() => { if (authSessionRevision() === session && current()) store.actions.setSelection([entry.nodeId]) }, 0)
}
