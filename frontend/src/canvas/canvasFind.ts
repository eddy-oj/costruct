import type { BoardDocument, BoardSnapshot, CanvasNode, NodeKind } from '../types'
import type { DbmlColumn } from '../dbml/domain'
import { canvasEdgeLayer, isCanvasEdgeHidden, isCanvasLayerHidden } from './layers'

export type CanvasFindCategory = 'Canvas' | 'Database' | 'BPMN' | 'Timeline'

export type CanvasFindTarget =
  | { kind: 'node'; nodeId: string }
  | { kind: 'edge'; edgeId: string }
  | { kind: 'timelineTask'; nodeId: string; timelineTaskId: string; combined?: boolean }
  | { kind: 'timelineLane'; nodeId: string; timelineLaneId: string }

export interface CanvasFindResult {
  id: string
  category: CanvasFindCategory
  typeLabel: string
  label: string
  context: string
  searchText: string
  target: CanvasFindTarget
  order: number
}

const isBpmnNodeKind = (kind: NodeKind) => kind.startsWith('bpmn')
const isDbmlNodeKind = (kind: NodeKind) => kind.startsWith('dbml')

const humanNodeType = (kind: NodeKind) => {
  const known: Partial<Record<NodeKind, string>> = {
    rect: 'Rectangle', circle: 'Circle', icon: 'Item', image: 'Image', text: 'Text', code: 'Code', container: 'Container',
    timeline: 'Timeline', combinedTimelineView: 'Combined timeline',
    dbmlDatabase: 'Database', dbmlTableGroup: 'Table group', dbmlTable: 'Table',
    bpmnContainer: 'BPMN process', bpmnPool: 'BPMN pool', bpmnLane: 'BPMN lane', bpmnTask: 'BPMN task',
    bpmnStartEvent: 'BPMN start event', bpmnIntermediateEvent: 'BPMN intermediate event', bpmnEndEvent: 'BPMN end event',
    bpmnGateway: 'BPMN gateway', bpmnDataObject: 'BPMN data object', bpmnDataInput: 'BPMN data input',
    bpmnDataOutput: 'BPMN data output', bpmnAnnotation: 'BPMN annotation',
  }
  return known[kind] || kind.replace(/([a-z])([A-Z])/g, '$1 $2')
}

const categoryForNode = (node: CanvasNode): CanvasFindCategory => {
  if (isDbmlNodeKind(node.node_type)) return 'Database'
  if (isBpmnNodeKind(node.node_type)) return 'BPMN'
  if (node.node_type === 'timeline' || node.node_type === 'combinedTimelineView') return 'Timeline'
  return 'Canvas'
}

const visibleNodes = (board: BoardDocument) => {
  const ordered = board.order.map((id) => board.nodes[id]).filter((node): node is CanvasNode => Boolean(node))
  const orderedIds = new Set(ordered.map((node) => node.id))
  const remainder = Object.values(board.nodes)
    .filter((node) => !orderedIds.has(node.id))
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
  return [...ordered, ...remainder].filter((node) => !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
}

const combinedTimelineIds = (node: CanvasNode) => Array.isArray(node.payload.combinedTimelineIds)
  ? [...new Set(node.payload.combinedTimelineIds.filter((value): value is string => typeof value === 'string' && Boolean(value)))]
  : []

export function buildCanvasFindIndex(board: BoardDocument, snapshot: BoardSnapshot): CanvasFindResult[] {
  const results: CanvasFindResult[] = []
  const nodes = visibleNodes(board)
  const tasks = new Map(snapshot.tasks.map((task) => [task.id, task]))
  const timelines = new Map(snapshot.timelines.map((timeline) => [timeline.id, timeline]))
  let order = 0

  for (const node of nodes) {
    const category = categoryForNode(node)
    const typeLabel = humanNodeType(node.node_type)
    const code = node.node_type === 'code' ? String(node.payload.code || '') : ''
    const timeline = node.node_type === 'timeline' ? timelines.get(String(node.payload.timelineId || '')) : undefined
    const fallback = code.split(/\r?\n/).find((line) => line.trim())?.trim() || typeLabel
    const label = node.label.text?.trim() || timeline?.name || fallback
    const nodeSearchText = [label, typeLabel, code, timeline?.name]
    if (node.node_type === 'dbmlDatabase') nodeSearchText.push(String(node.payload.dbmlDialect || ''))
    if (node.node_type === 'dbmlTable') nodeSearchText.push(String(node.payload.dbmlQualifiedName || ''), String(node.payload.dbmlTableName || ''))
    if (node.node_type === 'dbmlTableGroup') nodeSearchText.push(String(node.payload.dbmlQualifiedName || ''), String(node.payload.dbmlGroupName || ''))
    results.push({
      id: `node:${node.id}`,
      category,
      typeLabel,
      label,
      context: `Layer ${node.layer_index + 1}`,
      searchText: nodeSearchText.filter(Boolean).join(' '),
      target: { kind: 'node', nodeId: node.id },
      order: order++,
    })

    if (node.node_type === 'dbmlTable') {
      const database = board.nodes[String(node.payload.dbmlDatabaseId || '')]
      const tableName = String(node.payload.dbmlQualifiedName || node.label.text || 'Table')
      const context = [database?.label.text, tableName].filter(Boolean).join(' › ')
      const columns = Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as DbmlColumn[] : []
      columns.forEach((column, index) => results.push({
        id: `dbml-column:${node.id}:${index}`,
        category: 'Database',
        typeLabel: 'Column',
        label: column.name,
        context,
        searchText: [column.name, column.dataType, `${tableName}.${column.name}`, context].filter(Boolean).join(' '),
        target: { kind: 'node', nodeId: node.id },
        order: order++,
      }))
    }

    if (node.node_type === 'timeline') {
      const timelineId = String(node.payload.timelineId || '')
      const timelineName = timelines.get(timelineId)?.name || label
      snapshot.lanes
        .filter((lane) => lane.timeline_id === timelineId)
        .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
        .forEach((lane) => results.push({
          id: `timeline-lane:${node.id}:${lane.id}`,
          category: 'Timeline', typeLabel: 'Lane', label: lane.label, context: timelineName,
          searchText: `${lane.label} ${timelineName}`,
          target: { kind: 'timelineLane', nodeId: node.id, timelineLaneId: lane.id },
          order: order++,
        }))
      snapshot.timelineTasks
        .filter((item) => item.timeline_id === timelineId)
        .sort((left, right) => left.sibling_order - right.sibling_order || left.id.localeCompare(right.id))
        .forEach((item) => {
          const task = tasks.get(item.task_id)
          if (!task) return
          const lane = snapshot.lanes.find((candidate) => candidate.id === item.lane_id)
          results.push({
            id: `timeline-task:${node.id}:${item.id}`,
            category: 'Timeline', typeLabel: task.is_milestone ? 'Milestone' : 'Activity', label: task.title,
            context: [timelineName, lane?.label].filter(Boolean).join(' › '),
            searchText: [task.title, task.description, timelineName, lane?.label].filter(Boolean).join(' '),
            target: { kind: 'timelineTask', nodeId: node.id, timelineTaskId: item.id },
            order: order++,
          })
        })
    }

    if (node.node_type === 'combinedTimelineView') {
      const collapsed = new Set(Array.isArray(node.payload.collapsedTimelineIds)
        ? node.payload.collapsedTimelineIds.filter((value): value is string => typeof value === 'string')
        : [])
      const grouped = node.payload.grouping !== 'none'
      for (const timelineId of combinedTimelineIds(node)) {
        const timeline = timelines.get(timelineId)
        if (!timeline) continue
        results.push({
          id: `combined-source:${node.id}:${timelineId}`,
          category: 'Timeline', typeLabel: 'Source timeline', label: timeline.name, context: label,
          searchText: `${timeline.name} ${label}`,
          target: { kind: 'node', nodeId: node.id },
          order: order++,
        })
        if (grouped && collapsed.has(timelineId)) continue
        snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId).forEach((item) => {
          const task = tasks.get(item.task_id)
          if (!task) return
          results.push({
            id: `combined-task:${node.id}:${item.id}`,
            category: 'Timeline', typeLabel: task.is_milestone ? 'Milestone' : 'Activity', label: task.title,
            context: `${label} › ${timeline.name}`,
            searchText: [task.title, task.description, label, timeline.name].filter(Boolean).join(' '),
            target: { kind: 'timelineTask', nodeId: node.id, timelineTaskId: item.id, combined: true },
            order: order++,
          })
        })
      }
    }
  }

  Object.values(board.edges)
    .filter((edge) => edge.label.trim() && !isCanvasEdgeHidden(board, edge))
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
    .forEach((edge) => {
      const source = edge.source_node_id ? board.nodes[edge.source_node_id] : undefined
      const target = edge.target_node_id ? board.nodes[edge.target_node_id] : undefined
      const category: CanvasFindCategory = edge.style.dbmlRelationship === true
        ? 'Database'
        : source && target && isBpmnNodeKind(source.node_type) && isBpmnNodeKind(target.node_type) ? 'BPMN' : 'Canvas'
      const typeLabel = edge.style.dbmlRelationship === true ? 'Relationship' : category === 'BPMN' ? 'BPMN flow' : 'Connection'
      results.push({
        id: `edge:${edge.id}`, category, typeLabel, label: edge.label.trim(),
        context: [source?.label.text, target?.label.text].filter(Boolean).join(' → ') || `Layer ${canvasEdgeLayer(board, edge) + 1}`,
        searchText: [edge.label, source?.label.text, target?.label.text].filter(Boolean).join(' '),
        target: { kind: 'edge', edgeId: edge.id }, order: order++,
      })
    })

  return results
}

export const normalizeCanvasFindText = (value: string) => value
  .normalize('NFKD')
  .replace(/[\u0300-\u036f]/g, '')
  .toLocaleLowerCase()
  .trim()

const matchRank = (result: CanvasFindResult, query: string) => {
  const label = normalizeCanvasFindText(result.label)
  const text = normalizeCanvasFindText(result.searchText)
  if (label === query) return 0
  if (label.startsWith(query)) return 1
  if (new RegExp(`(?:^|[^a-z0-9])${query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`).test(text)) return 2
  return text.includes(query) ? 3 : -1
}

export function searchCanvasFindIndex(index: CanvasFindResult[], rawQuery: string): CanvasFindResult[] {
  const query = normalizeCanvasFindText(rawQuery)
  if (!query) return []
  return index
    .map((result) => ({ result, rank: matchRank(result, query) }))
    .filter((match) => match.rank >= 0)
    .sort((left, right) => left.rank - right.rank || left.result.order - right.result.order)
    .map((match) => match.result)
}
