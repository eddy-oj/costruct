import { describe, expect, it } from 'vitest'
import type { TimelineTask } from '../types'
import { buildWbsRows } from './wbs'
import { planRowDrop } from './rowDragPlan'

const items = [
  ['a', null], ['b', 'a'], ['c', 'b'], ['d', 'a'], ['e', 'a'], ['f', null], ['g', 'f'],
].map(([id, parent_id], index) => ({ id, parent_id, sibling_order: index, lane_id: 'lane', stack_index: index } as TimelineTask))
const rows = buildWbsRows(items)
const plan = (source: string[], target: string, edge: 'before' | 'after') => planRowDrop(rows, rows, source, target, edge)

describe('row drop placement', () => {
  it('keeps a reordered child in its parent and moves its subtree together', () => {
    expect(plan(['b', 'c'], 'd', 'after')).toMatchObject({ sourceIds: ['b'], targetId: 'd', position: 'after', markerId: 'd' })
  })
  it('promotes a child above its parent', () => {
    expect(plan(['d'], 'a', 'before')).toMatchObject({ targetId: 'a', position: 'root_before' })
  })
  it('can reorder a child to the last position while the pointer is still over a sibling', () => {
    expect(plan(['b'], 'e', 'after')).toMatchObject({ targetId: 'e', position: 'after' })
  })
  it('promotes a child below the last descendant of its parent', () => {
    expect(planRowDrop(rows, rows, ['d'], 'e', 'after', true)).toMatchObject({ targetId: 'a', position: 'root_after', markerId: 'e' })
  })
  it('promotes a deeply nested child directly to root rather than one level', () => {
    expect(plan(['c'], 'd', 'before')).toMatchObject({ targetId: 'a', position: 'root_before' })
  })
  it('positions a promoted row beside the other root, without nesting there', () => {
    expect(plan(['d'], 'g', 'after')).toMatchObject({ targetId: 'f', position: 'root_after', markerId: 'g' })
  })
  it('moves root branches beside other roots even when hovering a descendant', () => {
    expect(plan(['f'], 'c', 'before')).toMatchObject({ targetId: 'a', position: 'before' })
  })
  it('does not drop a branch on itself or its descendants', () => {
    expect(plan(['a'], 'c', 'after')).toBeNull()
    expect(plan(['b'], 'c', 'before')).toBeNull()
  })
  it('uses full hierarchy and visible markers for collapsed branches', () => {
    const visible = rows.filter((row) => !['b', 'c', 'd', 'e', 'g'].includes(row.id))
    expect(planRowDrop(rows, visible, ['f'], 'a', 'after')).toMatchObject({ targetId: 'a', position: 'after', markerId: 'a' })
  })
  it('preserves outline order and removes selected descendants from a bulk move', () => {
    expect(plan(['d', 'c', 'b'], 'f', 'after')).toMatchObject({ sourceIds: ['b', 'd'], targetId: 'f', position: 'root_after' })
  })
  it('allows selections from different parents to move to root together', () => {
    expect(plan(['g', 'd'], 'a', 'before')).toMatchObject({ sourceIds: ['d', 'g'], position: 'root_before' })
  })
})
