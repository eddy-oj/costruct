import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import { dbmlPaintOrder } from './paintOrder'

const node = (id: string, node_type: CanvasNode['node_type'], parent_node_id: string | null = null, layer_index = 0): CanvasNode => ({ id, node_type, parent_node_id, layer_index, board_id: 'b', x: 0, y: 0, width: 200, height: 200, lift: 0, style: { fillOpacity: 1 }, label: {}, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 })
function fixture() {
  const nodes = [node('outer', 'container'), node('db', 'dbmlDatabase', 'outer'), node('group', 'dbmlTableGroup', 'db'), node('table', 'dbmlTable', 'group'), node('db2', 'dbmlDatabase'), node('group2', 'dbmlTableGroup', 'db2'), node('table2', 'dbmlTable', 'group2'), node('other', 'rect'), node('upper', 'rect', null, 1)]
  return { nodes: Object.fromEntries(nodes.map((node) => [node.id, node])), edges: { ref: { id: 'ref', source_node_id: 'table', target_node_id: 'table2', source: {}, target: {}, style: { dbmlRelationship: true }, waypoints: [] } }, order: [] } as unknown as BoardDocument
}

describe('DBML paint order', () => {
  it('orders opaque containers, relationships, and tables with shuffled baselines', () => {
    const board = fixture()
    const ids = [...Object.keys(board.nodes), 'ref']
    for (let shift = 0; shift < ids.length; shift++) {
      const baseline = [...ids.slice(shift), ...ids.slice(0, shift)].reverse()
      const result = dbmlPaintOrder(board, baseline)
      const index = (id: string) => result.indexOf(id)
      expect(new Set(result).size).toBe(ids.length)
      expect(index('outer')).toBeLessThan(index('db'))
      for (const id of ['db', 'db2']) for (const group of ['group', 'group2']) expect(index(id)).toBeLessThan(index(group))
      for (const id of ['group', 'group2']) expect(index(id)).toBeLessThan(index('ref'))
      for (const id of ['table', 'table2']) expect(index('ref')).toBeLessThan(index(id))
      expect(result.at(-1)).toBe('upper')
      expect(dbmlPaintOrder(board, result)).toEqual(result)
    }
  })

  it('preserves other specialist and generic object order', () => {
    const board = fixture()
    board.nodes.bpmn = node('bpmn', 'bpmnPool')
    const baseline = ['ref', 'outer', 'bpmn', 'other', 'db', 'db2', 'group', 'group2', 'table', 'table2', 'upper']
    expect(dbmlPaintOrder(board, baseline).filter((id) => ['outer', 'bpmn', 'other'].includes(id))).toEqual(['outer', 'bpmn', 'other'])
  })
})
