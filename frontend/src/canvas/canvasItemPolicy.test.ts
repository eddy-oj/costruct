import { describe, expect, it } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasNode, NodeKind } from '../types'
import {
  canvasBadgeAttachmentPolicy,
  canvasVisualAttachmentPolicy,
  createCanvasNodeDropSession,
  isVisualAttachment,
  resolveCanvasNodeDropIntent,
} from './canvasItemPolicy'

const node = (id: string, x: number, y: number, node_type: NodeKind = 'rect', extra: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type, x, y, width: 100, height: 80,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...extra,
})

const snapshot = (board: BoardDocument): BoardSnapshot => ({
  board: { id: board.id, project_id: 'project', name: board.name, camera: board.camera, layers: board.layers, revision: 0 },
  nodes: Object.values(board.nodes), edges: [], timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [], tasks: [], assignments: [],
})

const board = (...nodes: CanvasNode[]): BoardDocument => ({
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'ground', name: 'Ground' }],
  nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: {}, order: nodes.map((item) => item.id),
})

describe('canvas item policy', () => {
  it('offers a substantially overlapped regular item as a visual attachment parent', () => {
    const value = board(node('target', 0, 0), node('source', 30, 20))
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source'])).toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'target' })
  })

  it('maps a single regular item dropped on a timeline to task creation', () => {
    const timeline = node('timeline', 0, 0, 'timeline', { width: 500, height: 260, payload: { timelineId: 'plan' } })
    const value = board(timeline, node('source', 120, 90))
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source'])).toEqual({ kind: 'timeline-task', sourceId: 'source', targetId: 'timeline' })
  })

  it('resolves a drop against a transient drag position without mutating the board', () => {
    const value = board(node('source', 0, 0), node('target', 300, 200, 'container', { width: 220, height: 160 }))

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source'])).toBeNull()
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source'], new Map([['source', { x: 350, y: 240 }]])))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'target' })
    expect(value.nodes.source).toMatchObject({ x: 0, y: 0 })
  })

  it('reuses gesture-scoped candidates across transient positions', () => {
    const value = board(node('source', 0, 0), node('target', 300, 200, 'container', { width: 220, height: 160 }))
    const session = createCanvasNodeDropSession(value, snapshot(value), ['source'])
    const overlappingPosition = new Map([['source', { x: 350, y: 240 }]])

    expect(session.resolve()).toBeNull()
    expect(session.resolve(overlappingPosition))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'target' })
    expect(session.resolve()).toBeNull()

    value.nodes.target.x = 800
    expect(session.resolve(overlappingPosition))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'target' })
    expect(createCanvasNodeDropSession(value, snapshot(value), ['source']).resolve(overlappingPosition)).toBeNull()
  })

  it('checks only spatially local drop candidates during a gesture', () => {
    const source = node('source', 0, 0)
    const targets = Array.from({ length: 240 }, (_, index) => node(
      `target-${index}`,
      600 + index * 340,
      (index % 3) * 320,
      'container',
      { width: 180, height: 140 },
    ))
    const value = board(source, ...targets)
    const session = createCanvasNodeDropSession(value, snapshot(value), ['source'])
    const target = targets[137]

    expect(session.candidateCount).toBe(240)
    expect(session.resolve(new Map([['source', { x: target.x + 30, y: target.y + 20 }]])))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: target.id })
    expect(session.lastCandidateCheckCount).toBeLessThan(8)
  })

  it('does not offer an existing visual group as a drop target', () => {
    const group = node('group', 0, 0, 'container', { width: 300, height: 220, lift: -1, payload: { visualGroup: true } })
    const member = node('member', 80, 70, 'rect', { parent_node_id: group.id })
    const source = node('source', 90, 80)
    const value = board(group, member, source)
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source'])).toBeNull()
  })

  it('targets organisation-chart backgrounds and prefers a specifically overlapped descendant', () => {
    const chart = node('chart', 0, 0, 'container', { width: 600, height: 420, payload: { orgChart: true, orgChartId: 'chart' } })
    const role = node('role', 100, 100, 'icon', {
      width: 100, height: 80, model_object_id: 'role-model', parent_node_id: chart.id,
      payload: { orgChartRole: true, orgChartId: chart.id, modelObjectReference: true },
    })
    const nested = node('nested', 300, 100, 'rect', {
      width: 100, height: 80, parent_node_id: chart.id,
      payload: { parentRelation: 'visual_attachment' },
    })
    const source = node('source', 700, 0, 'text')
    const value = board(chart, role, nested, source)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [source.id], new Map([[source.id, { x: 440, y: 300 }]])))
      .toEqual({ kind: 'attachment', sourceId: source.id, targetId: chart.id })
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [source.id], new Map([[source.id, { x: 170, y: 130 }]])))
      .toEqual({ kind: 'attachment', sourceId: source.id, targetId: role.id })
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [source.id], new Map([[source.id, { x: 370, y: 130 }]])))
      .toEqual({ kind: 'attachment', sourceId: source.id, targetId: nested.id })
  })

  it('offers one shared parent for a compatible multi-item drag using the grabbed object as the target anchor', () => {
    const value = board(node('target', 300, 200, 'container', { width: 220, height: 160 }), node('first', 0, 0), node('second', 0, 120))
    const positions = new Map([
      ['first', { x: 40, y: 20 }],
      ['second', { x: 350, y: 240 }],
    ])

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['first', 'second'], positions, 'second')).toEqual({
      kind: 'attachment', sourceId: 'first', sourceIds: ['first', 'second'], anchorId: 'second',
      relationship: 'visual-attachment', targetId: 'target',
    })
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['first', 'second'], positions, 'first')).toBeNull()
  })

  it('does not offer a partial parent drop for a mixed selection or domain target', () => {
    const target = node('target', 0, 0, 'icon', { model_object_id: 'target-model', payload: { modelObjectReference: true } })
    const visual = node('visual', 20, 20, 'text')
    const semantic = node('semantic', 30, 30, 'icon', { model_object_id: 'semantic-model', payload: { modelObjectReference: true } })
    const timeline = node('timeline', 20, 20, 'timeline')
    const value = board(target, visual, semantic, timeline)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['visual', 'semantic'], new Map(), 'visual')).toBeNull()
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['timeline'])).toBeNull()
  })

  it('offers one semantic-child relationship for multiple semantic items', () => {
    const target = node('target', 0, 0, 'icon', { model_object_id: 'target-model', payload: { modelObjectReference: true } })
    const first = node('first', 20, 20, 'icon', { model_object_id: 'first-model', payload: { modelObjectReference: true } })
    const second = node('second', 30, 30, 'icon', { model_object_id: 'second-model', payload: { modelObjectReference: true } })
    const value = board(target, first, second)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['first', 'second'], new Map(), 'first')).toEqual({
      kind: 'attachment', sourceId: 'first', sourceIds: ['first', 'second'], anchorId: 'first',
      relationship: 'semantic-child', targetId: 'target',
    })
  })

  it('uses the ordinary attachment path for a visual dropped on a database model', () => {
    const database = node('database', 0, 0, 'dbmlDatabase')
    const source = node('source', 20, 20)
    const value = board(database, source)
    expect(canvasBadgeAttachmentPolicy(value, source.id, database.id)).toEqual({ allowed: true })
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source']))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'database' })
  })

  it('uses the ordinary attachment path for a visual dropped on a BPMN node', () => {
    const task = node('task', 0, 0, 'bpmnTask')
    const source = node('source', 20, 20, 'text')
    const value = board(task, source)

    expect(canvasBadgeAttachmentPolicy(value, source.id, task.id)).toEqual({ allowed: true })
    expect(canvasBadgeAttachmentPolicy(value, task.id, source.id).allowed).toBe(false)
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), ['source']))
      .toEqual({ kind: 'attachment', sourceId: 'source', targetId: 'task' })
  })

  it('offers DBML groups from the same database as native table drop targets', () => {
    const database = node('database', 0, 0, 'dbmlDatabase', { width: 760, height: 520 })
    const group = node('identity', 300, 100, 'dbmlTableGroup', { width: 330, height: 260, parent_node_id: database.id, payload: { dbmlDatabaseId: database.id } })
    const table = node('users', 40, 120, 'dbmlTable', { width: 286, height: 120, parent_node_id: database.id, payload: { dbmlDatabaseId: database.id } })
    const value = board(database, group, table)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [table.id], new Map([[table.id, { x: 320, y: 130 }]])))
      .toEqual({ kind: 'dbml-table-group', sourceId: table.id, targetId: group.id })
  })

  it('never offers a DBML group owned by another database', () => {
    const firstDatabase = node('database-a', 0, 0, 'dbmlDatabase', { width: 600, height: 420 })
    const secondDatabase = node('database-b', 800, 0, 'dbmlDatabase', { width: 600, height: 420 })
    const foreignGroup = node('foreign-group', 860, 80, 'dbmlTableGroup', { width: 330, height: 260, parent_node_id: secondDatabase.id, payload: { dbmlDatabaseId: secondDatabase.id } })
    const table = node('users', 40, 120, 'dbmlTable', { width: 286, height: 120, parent_node_id: firstDatabase.id, payload: { dbmlDatabaseId: firstDatabase.id } })
    const value = board(firstDatabase, secondDatabase, foreignGroup, table)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [table.id], new Map([[table.id, { x: 880, y: 120 }]]))).toBeNull()
  })

  it('uses the database header as an explicit DBML ungroup drop zone', () => {
    const database = node('database', 0, 0, 'dbmlDatabase', { width: 760, height: 520 })
    const group = node('identity', 200, 90, 'dbmlTableGroup', { width: 330, height: 260, parent_node_id: database.id, payload: { dbmlDatabaseId: database.id } })
    const table = node('users', 225, 140, 'dbmlTable', { width: 286, height: 120, parent_node_id: group.id, payload: { dbmlDatabaseId: database.id } })
    const value = board(database, group, table)

    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [table.id], new Map([[table.id, { x: 80, y: -20 }]])))
      .toEqual({ kind: 'dbml-table-group', sourceId: table.id, targetId: database.id })
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [table.id], new Map([[table.id, { x: 80, y: 240 }]]))).toBeNull()
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [table.id], new Map([[table.id, { x: 560, y: 360 }]])))
      .toEqual({ kind: 'dbml-table-group', sourceId: table.id, targetId: database.id })
  })

  it('classifies the persisted visual attachment marker', () => {
    expect(isVisualAttachment(node('attached', 0, 0, 'text', {
      parent_node_id: 'parent',
      payload: { parentRelation: 'visual_attachment' },
    }))).toBe(true)
    expect(isVisualAttachment(node('ordinary', 0, 0))).toBe(false)
  })

  it('allows supported visuals to attach to shapes or semantic items', () => {
    const semanticItem = node('item', 0, 0, 'icon', {
      model_object_id: 'model-item', payload: { modelObjectReference: true, modelObjectType: 'item' },
    })
    for (const kind of ['text', 'rect', 'circle', 'code', 'icon', 'image'] as const) {
      const source = node(`source-${kind}`, 20, 20, kind)
      const value = board(semanticItem, source)
      expect(canvasVisualAttachmentPolicy(value, source.id, semanticItem.id)).toEqual({ allowed: true })
    }
  })

  it('treats movement within the current parent as a move without a new drop decision', () => {
    const parent = node('parent', 0, 0, 'rect', { width: 260, height: 180 })
    const child = node('child', 30, 30, 'rect', {
      parent_node_id: parent.id,
      payload: { parentRelation: 'visual_attachment' },
    })
    const value = board(parent, child)

    expect(canvasVisualAttachmentPolicy(value, child.id, parent.id).allowed).toBe(false)
    expect(canvasBadgeAttachmentPolicy(value, child.id, parent.id).allowed).toBe(false)
    expect(resolveCanvasNodeDropIntent(
      value,
      snapshot(value),
      [child.id],
      new Map([[child.id, { x: 80, y: 60 }]]),
    )).toBeNull()
  })

  it('keeps semantic item icons on the parent-child path instead of converting them to visual attachments', () => {
    const parent = node('parent-item', 0, 0, 'icon', { model_object_id: 'parent-model', payload: { modelObjectReference: true } })
    const child = node('child-item', 20, 20, 'icon', { model_object_id: 'child-model', payload: { modelObjectReference: true } })
    const value = board(parent, child)

    expect(canvasVisualAttachmentPolicy(value, child.id, parent.id).allowed).toBe(false)
    expect(resolveCanvasNodeDropIntent(value, snapshot(value), [child.id]))
      .toEqual({ kind: 'attachment', sourceId: child.id, targetId: parent.id })
  })

  it('allows managed parents but rejects managed children, locked, cross-layer, and cyclic visual attachments', () => {
    const child = node('child', 0, 0, 'text')
    const descendant = node('descendant', 0, 0, 'rect', { parent_node_id: child.id })
    expect(canvasVisualAttachmentPolicy(board(child, descendant), child.id, descendant.id).allowed).toBe(false)

    const locked = node('locked', 0, 0, 'rect', { locked: true })
    expect(canvasVisualAttachmentPolicy(board(child, locked), child.id, locked.id).allowed).toBe(false)

    const upstairs = node('upstairs', 0, 0, 'rect', { layer_index: 1 })
    expect(canvasVisualAttachmentPolicy(board(child, upstairs), child.id, upstairs.id).allowed).toBe(false)

    const bpmn = node('bpmn', 0, 0, 'bpmnTask')
    expect(canvasVisualAttachmentPolicy(board(child, bpmn), child.id, bpmn.id).allowed).toBe(true)
    expect(canvasVisualAttachmentPolicy(board(child, bpmn), bpmn.id, child.id).allowed).toBe(false)

    const dbml = node('dbml', 0, 0, 'dbmlTable')
    expect(canvasVisualAttachmentPolicy(board(child, dbml), child.id, dbml.id).allowed).toBe(true)

    const timeline = node('timeline-target', 0, 0, 'timeline')
    expect(canvasVisualAttachmentPolicy(board(child, timeline), child.id, timeline.id).allowed).toBe(true)
  })

  it('rejects badges on another badge, visual groups, and cross-layer targets', () => {
    const source = node('source', 0, 0, 'rect')
    const existingBadge = node('badge', 0, 0, 'rect', {
      parent_node_id: 'host',
      payload: { parentRelation: 'visual_attachment', attachmentRole: 'badge' },
    })
    const group = node('group', 0, 0, 'container', { payload: { visualGroup: true } })
    const upstairs = node('upstairs', 0, 0, 'rect', { layer_index: 1 })

    expect(canvasBadgeAttachmentPolicy(board(source, existingBadge), source.id, existingBadge.id).allowed).toBe(false)
    expect(canvasBadgeAttachmentPolicy(board(source, group), source.id, group.id).allowed).toBe(false)
    expect(canvasBadgeAttachmentPolicy(board(source, upstairs), source.id, upstairs.id).allowed).toBe(false)
  })
})
