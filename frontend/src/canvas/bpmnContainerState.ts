import type { BoardDocument, BoardSnapshot, CanvasNode } from '../types'
import type { BpmnDraftStatus } from '../bpmnDrafts'
import { bpmnProcessForNode, nodeDescendants, validateBpmnProcess } from './bpmn'
import { diffBoards } from './engine/diff'

export interface BpmnContainerIssue {
  key: string
  code: string
  severity: 'error' | 'warning'
  message: string
  nodeIds: string[]
  edgeIds: string[]
}
export interface BpmnContainerState {
  process: CanvasNode
  dirty: boolean
  savedDraft: boolean
  issues: BpmnContainerIssue[]
}

/** Derived view only: validity never decides whether an edit can be saved. */
export function bpmnContainerStates(board: BoardDocument, snapshot: BoardSnapshot, drafts: Record<string, BpmnDraftStatus>): BpmnContainerState[] {
  const processes = Object.values(board.nodes).filter(node => node.node_type === 'bpmnContainer')
  if (!processes.length) return []
  const baseline: BoardDocument = { ...board, nodes: Object.fromEntries(snapshot.nodes.map(node => [node.id, node])), edges: Object.fromEntries(snapshot.edges.map(edge => [edge.id, edge])) }
  const dirtyProcesses = new Set<string>()
  const markNode = (document: BoardDocument, id: string | null) => {
    const node = id ? document.nodes[id] : undefined
    if (!node?.node_type.startsWith('bpmn')) return
    const process = node.node_type === 'bpmnContainer' ? node : bpmnProcessForNode(document, node)
    if (process) dirtyProcesses.add(process.id)
  }
  const scoped = (document: BoardDocument): BoardDocument => ({ ...document, nodes: Object.fromEntries(Object.entries(document.nodes).filter(([,node]) => node.node_type.startsWith('bpmn'))), edges: Object.fromEntries(Object.entries(document.edges).filter(([,edge]) => edge.style.bpmnFlow === true)) })
  for (const change of diffBoards(scoped(baseline), scoped(board))) {
    if (change.entity === 'node') { markNode(baseline, change.id); markNode(board, change.id) }
    else {
      for (const document of [baseline, board]) {
        const edge = document.edges[change.id]
        if (edge?.style.bpmnFlow === true) { markNode(document, edge.source_node_id); markNode(document, edge.target_node_id) }
      }
    }
  }
  return processes.map(process => {
    const dirty = dirtyProcesses.has(process.id)
    const draft = bpmnProcessDraft(board, snapshot, drafts, process)
    // Findings describe the last checked state. A new local edit supersedes
    // them; local checks stay visible and full validation remains optional.
    const findings = !dirty && draft?.requires_validation ? draft.validation?.findings || [] : []
    return { process, dirty, savedDraft: Boolean(draft?.requires_validation), issues: bpmnProcessIssues(board, process, findings) }
  }).filter(state => state.dirty || state.savedDraft || state.issues.length)
}

type BpmnDraftFinding = NonNullable<BpmnDraftStatus['validation']>['findings'][number]

export function bpmnProcessDraft(board: BoardDocument, snapshot: BoardSnapshot, drafts: Record<string, BpmnDraftStatus>, process: CanvasNode) {
  return Object.values(drafts).find(item => item.board_id === board.id && item.process_id === process.id
    && (!snapshot.bpmnDefinitions?.length || snapshot.bpmnDefinitions.some(definition => definition.id === item.definition_id && definition.processModelObjectId === process.model_object_id)))
}

/** Local checks for one process, plus any saved-draft findings mapped onto its canvas items. */
export function bpmnProcessIssues(board: BoardDocument, process: CanvasNode, findings: BpmnDraftFinding[] = []): BpmnContainerIssue[] {
  const members = [process, ...nodeDescendants(board, process.id)]
  const ids = new Set(members.map(node => node.id))
  const edges = Object.values(board.edges).filter(edge => edge.style.bpmnFlow === true && [edge.source_node_id, edge.target_node_id].some(id => id && ids.has(id)))
  const edgeIds = new Set(edges.map(edge => edge.id))
  const semantic = new Map(members.map(node => [String(node.payload.bpmn_semantic_key || node.id), node.id]))
  const semanticEdges = new Map(edges.map(edge => [String(edge.style.bpmn_semantic_key || edge.id), edge.id]))
  const issues = new Map<string, BpmnContainerIssue>()
  const add = (code: string, severity: BpmnContainerIssue['severity'], message: string, nodeIds: string[], targets: string[] = []) => {
    const scopedNodes = [...new Set(nodeIds.filter(id => ids.has(id)))].sort()
    const scopedEdges = [...new Set(targets.filter(id => edgeIds.has(id)))].sort()
    const key = `${code}:${scopedNodes.join(',')}:${scopedEdges.join(',')}`
    if (!issues.has(key)) issues.set(key, { key, code, severity, message, nodeIds: scopedNodes, edgeIds: scopedEdges })
  }
  for (const issue of validateBpmnProcess(board, process.id)) add(issue.code, issue.severity, issue.message, [issue.nodeId, ...(issue.relatedNodeIds || [])].filter((id): id is string => Boolean(id)), issue.edgeId ? [issue.edgeId] : [])
  for (const node of members) {
    if (node.node_type.startsWith('bpmn') && node.node_type !== 'bpmnAnnotation' && !(node.label.text || '').trim()) add('bpmn_element_name_required', 'warning', 'Enter a name for this BPMN element.', [node.id])
  }
  for (const finding of findings) {
    const nodes = (finding.data?.node_ids || []).filter(id => ids.has(id))
    const flows = [...(finding.data?.edge_ids || []).filter(id => edgeIds.has(id)), ...(finding.data?.node_ids || []).filter(id => edgeIds.has(id))]
    for (const ref of finding.element_refs || []) {
      const key = ref.startsWith('xml:') ? ref.slice(4) : ref
      if (semantic.has(key)) nodes.push(semantic.get(key)!)
      else if (ids.has(key)) nodes.push(key)
      if (semanticEdges.has(key)) flows.push(semanticEdges.get(key)!)
      else if (edgeIds.has(key)) flows.push(key)
    }
    const explicitNodes = [...(finding.data?.node_ids || []), ...(finding.data?.edge_ids || [])]
    if (explicitNodes.length && !nodes.length && !flows.length) continue
    add(finding.code, finding.severity === 'error' ? 'error' : 'warning', finding.message, nodes.length || flows.length ? nodes : [process.id], flows)
  }
  return [...issues.values()]
}
