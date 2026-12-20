import { expect, it } from 'vitest'
import { diffBoards } from './diff'
import type { BoardDocument, CanvasNode } from '../../types'

const empty = (): BoardDocument => ({ id: 'b', name: 'B', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: 1.57, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: {}, edges: {}, order: [] })

it('emits create, update, and delete operations', () => {
  const before = empty()
  before.nodes.old = { id: 'old', board_id: 'b', node_type: 'rect', x: 0, y: 0, width: 1, height: 1, style: {}, label: {}, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 }
  before.nodes.changed = { ...before.nodes.old, id: 'changed' }
  const after = structuredClone(before)
  delete after.nodes.old
  after.nodes.changed.x = 10
  after.nodes.created = { ...before.nodes.changed, id: 'created' }
  expect(diffBoards(before, after).map((item) => item.action).sort()).toEqual(['create', 'delete', 'update'])
})

it('includes a canonical model object only when creating a canvas reference', () => {
  const before = empty()
  const after = empty()
  after.nodes.reference = {
    id: 'reference', model_object_id: 'model-system-1', board_id: 'b', node_type: 'icon',
    x: 0, y: 0, width: 150, height: 100, style: {}, label: { text: 'System 1' },
    layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
    payload: { modelObjectReference: true }, sort_order: 0, revision: 0,
  }
  const create = diffBoards(before, after)[0]
  expect(create.data?.model_object_id).toBe('model-system-1')

  const moved = structuredClone(after)
  moved.nodes.reference.x = 80
  const update = diffBoards(after, moved)[0]
  expect(update.action).toBe('update')
  expect(update.data).toEqual({ x: 80 })

  const replaced = structuredClone(after)
  replaced.nodes.reference.model_object_id = 'model-system-2'
  replaced.nodes.reference.label = { text: 'System 2' }
  const replacementUpdate = diffBoards(after, replaced)[0]
  expect(replacementUpdate).toMatchObject({
    action: 'update', id: 'reference', data: { model_object_id: 'model-system-2' },
  })
})

it('creates a new parent before reparenting an existing node to it', () => {
  const before = empty()
  before.nodes.database = { id: 'database', board_id: 'b', node_type: 'dbmlDatabase', x: 0, y: 0, width: 800, height: 600, style: {}, label: {}, layer_index: 0, lift: -2, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 }
  before.nodes.table = { ...before.nodes.database, id: 'table', node_type: 'dbmlTable', width: 200, height: 120, lift: 1, parent_node_id: 'database', sort_order: 1 }
  const after = structuredClone(before)
  after.nodes.table.parent_node_id = 'group'
  after.nodes.group = { ...before.nodes.database, id: 'group', node_type: 'dbmlTableGroup', width: 400, height: 300, lift: -1, parent_node_id: 'database', sort_order: 2 }

  const operations = diffBoards(before, after)
  expect(operations.map((operation) => `${operation.action}:${operation.id}`)).toEqual(['create:group', 'update:table'])
  expect(operations[1].data).toEqual({ parent_node_id: 'group' })
})

it('moves a database and its tables without resending table contents', () => {
  const before = empty()
  const database: CanvasNode = {
    id: 'database', board_id: 'b', node_type: 'dbmlDatabase', x: 0, y: 0,
    width: 800, height: 600, style: {}, label: { text: 'Client Cell' },
    layer_index: 0, lift: -2, parent_node_id: null, locked: false, hidden: false,
    payload: { source: 'x'.repeat(60_000) }, sort_order: 0, revision: 0,
  }
  before.nodes.database = database
  for (let index = 0; index < 40; index += 1) {
    const id = `table-${index}`
    before.nodes[id] = {
      ...database, id, node_type: 'dbmlTable', x: index * 20, y: index * 10,
      parent_node_id: 'database', payload: { columns: 'x'.repeat(8_000) }, sort_order: index + 1,
    }
  }
  const after = structuredClone(before)
  for (const node of Object.values(after.nodes)) { node.x += 50; node.y += 30 }
  const operations = diffBoards(before, after)
  expect(operations).toHaveLength(41)
  expect(operations.every((operation) => Object.keys(operation.data || {}).join(',') === 'x,y')).toBe(true)
  expect(JSON.stringify(operations).length).toBeLessThan(10_000)
})

it('changes database relationship visibility without resending a large DBML source', () => {
  const before = empty()
  before.nodes.database = {
    id: 'database', board_id: 'b', node_type: 'dbmlDatabase', x: 0, y: 0,
    width: 800, height: 600, style: { dbmlViewType: 'logical' }, label: { text: 'Large schema' },
    layer_index: 0, lift: -2, parent_node_id: null, locked: false, hidden: false,
    payload: { dbmlContent: 'x'.repeat(700_000), dbmlAppliedContent: 'x'.repeat(700_000) }, sort_order: 0, revision: 0,
  }
  const after = structuredClone(before)
  after.nodes.database.payload.dbmlRelationshipsHidden = true

  const operations = diffBoards(before, after)
  expect(operations).toEqual([{
    entity: 'node', action: 'update', id: 'database',
    data: { payload_patch: { set: { dbmlRelationshipsHidden: true } } },
  }])
  expect(new TextEncoder().encode(JSON.stringify(operations)).byteLength).toBeLessThan(1_000)
})
