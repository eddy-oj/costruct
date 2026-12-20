import { describe, expect, it } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasEdge, CanvasNode } from '../types'
import type { DbmlColumn } from '../dbml/domain'
import { buildCanvasFindIndex, searchCanvasFindIndex } from './canvasFind'

const node = (id: string, node_type: CanvasNode['node_type'], label: string, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type, x: 0, y: 0, width: 240, height: 120,
  style: {}, label: { text: label }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})

const column = (name: string, dataType: string): DbmlColumn => ({
  name, dataType, primaryKey: false, notNull: false, unique: false, increment: false,
  defaultValue: '', note: '', checks: [], sourcePartialName: '',
})

const edge = (id: string, label: string, source: string, target: string, style: Record<string, unknown> = {}): CanvasEdge => ({
  id, board_id: 'board', source_node_id: source, target_node_id: target, source: {}, target: {}, waypoints: [],
  routing: 'straight', style, label, directed: true, rewirable: true, sort_order: 0, revision: 0,
})

const database = node('database', 'dbmlDatabase', 'Commerce DB', { payload: { dbmlDialect: 'postgresql' } })
const table = node('users', 'dbmlTable', 'public.users', {
  parent_node_id: database.id,
  payload: {
    dbmlDatabaseId: database.id, dbmlQualifiedName: 'public.users', dbmlTableName: 'users',
    dbmlColumns: [column('email_address', 'varchar(255)'), column('created_at', 'timestamp')],
  },
})
const bpmn = node('approve', 'bpmnTask', 'Approve invoice')
const timeline = node('timeline-node', 'timeline', 'Delivery plan', { payload: { timelineId: 'timeline' } })
const combined = node('combined', 'combinedTimelineView', 'Portfolio view', { payload: { combinedTimelineIds: ['timeline'], grouping: 'source', collapsedTimelineIds: [] } })
const hidden = node('hidden', 'rect', 'Secret architecture', { hidden: true })
const hiddenLayer = node('hidden-layer', 'rect', 'Archived drawing', { layer_index: 1 })
const generic = node('generic', 'rect', 'Release gateway')

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'ground', name: 'Ground' }, { id: 'archive', name: 'Archive', hidden: true }],
  nodes: Object.fromEntries([database, table, bpmn, timeline, combined, hidden, hiddenLayer, generic].map((item) => [item.id, item])),
  edges: {
    relationship: edge('relationship', 'email_address → owner_email', table.id, generic.id, { dbmlRelationship: true }),
    flow: edge('flow', 'Approval flow', bpmn.id, bpmn.id),
    hidden: edge('hidden-edge', 'Secret connection', hidden.id, generic.id),
  },
  order: [database.id, table.id, bpmn.id, timeline.id, combined.id, hidden.id, hiddenLayer.id, generic.id],
}

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: board.camera, layers: board.layers, revision: 0 },
  nodes: Object.values(board.nodes), edges: Object.values(board.edges), timelinePlacements: [],
  timelines: [{ id: 'timeline', project_id: 'project', name: 'Delivery plan', range_start: '2026-08-01', range_end: '2026-08-31', display_config: {}, revision: 0 }],
  lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Operations', sort_order: 0, collapsed: false, base_height: 56 }],
  timelineTasks: [{ id: 'schedule', timeline_id: 'timeline', task_id: 'task', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-04', finish_date: '2026-08-08', revision: 0 }],
  timelineDependencies: [],
  tasks: [{ id: 'task', project_id: 'project', title: 'Deploy search', description: 'Release current-board find', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
  assignments: [],
}

describe('current-board canvas find index', () => {
  it('indexes visible canvas and domain semantics while excluding hidden content', () => {
    const index = buildCanvasFindIndex(board, snapshot)

    expect(searchCanvasFindIndex(index, 'email_address').map((result) => result.typeLabel)).toContain('Column')
    expect(searchCanvasFindIndex(index, 'varchar(255)')).toEqual(expect.arrayContaining([
      expect.objectContaining({ label: 'email_address', context: 'Commerce DB › public.users', target: { kind: 'node', nodeId: 'users' } }),
    ]))
    expect(searchCanvasFindIndex(index, 'approve invoice')[0]).toMatchObject({ category: 'BPMN', target: { kind: 'node', nodeId: 'approve' } })
    expect(searchCanvasFindIndex(index, 'operations')[0]).toMatchObject({ typeLabel: 'Lane', target: { kind: 'timelineLane', nodeId: 'timeline-node', timelineLaneId: 'lane' } })
    expect(searchCanvasFindIndex(index, 'deploy search')).toEqual(expect.arrayContaining([
      expect.objectContaining({ target: { kind: 'timelineTask', nodeId: 'timeline-node', timelineTaskId: 'schedule' } }),
      expect.objectContaining({ target: { kind: 'timelineTask', nodeId: 'combined', timelineTaskId: 'schedule', combined: true } }),
    ]))
    expect(searchCanvasFindIndex(index, 'approval flow')[0]).toMatchObject({ category: 'BPMN', typeLabel: 'BPMN flow' })
    expect(searchCanvasFindIndex(index, 'secret')).toEqual([])
    expect(searchCanvasFindIndex(index, 'archived')).toEqual([])
  })

  it('normalizes accents and ranks exact and prefix labels ahead of contextual matches', () => {
    const index = buildCanvasFindIndex({
      ...board,
      nodes: {
        exact: node('exact', 'rect', 'Résumé'),
        prefix: node('prefix', 'rect', 'Résumé review'),
        context: node('context', 'rect', 'Other', { node_type: 'code', payload: { code: 'const resume = true' } }),
      },
      edges: {}, order: ['context', 'prefix', 'exact'],
    }, { ...snapshot, nodes: [], edges: [] })

    expect(searchCanvasFindIndex(index, 'resume').map((result) => result.label)).toEqual(['Résumé', 'Résumé review', 'Other'])
    expect(searchCanvasFindIndex(index, '  RESUME  ').map((result) => result.label)).toEqual(['Résumé', 'Résumé review', 'Other'])
  })

  it('omits children hidden by a collapsed combined-timeline source', () => {
    const collapsedBoard = structuredClone(board)
    collapsedBoard.nodes.combined.payload.collapsedTimelineIds = ['timeline']
    const index = buildCanvasFindIndex(collapsedBoard, snapshot)

    expect(searchCanvasFindIndex(index, 'deploy search').some((result) => result.target.kind === 'timelineTask' && result.target.combined)).toBe(false)
    expect(searchCanvasFindIndex(index, 'delivery plan').some((result) => result.typeLabel === 'Source timeline')).toBe(true)
  })
})
