import { expect, it } from 'vitest'
import { buildWbsRows, filteredWbsRows, resolveTimelineView, visibleTimelineTasks } from './wbs'
import type { Assignment, TimelineTask } from '../types'

const item = (id: string, parent: string | null, order: number): TimelineTask => ({ id, timeline_id: 't', task_id: id, parent_id: parent, sibling_order: order, lane_id: 'lane', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 })

it('builds preorder codes', () => {
  const rows = buildWbsRows([item('a', null, 0), item('b', 'a', 0), item('c', null, 1)])
  expect(rows.map((row) => row.code)).toEqual(['1', '1.1', '2'])
})

it('supports arbitrary hierarchy depth without flattening descendants', () => {
  const rows = buildWbsRows([
    item('a', null, 0),
    item('b', 'a', 0),
    item('c', 'b', 0),
    item('d', 'c', 0),
    item('e', 'd', 0),
  ])
  expect(rows.map((row) => [row.code, row.depth])).toEqual([
    ['1', 0],
    ['1.1', 1],
    ['1.1.1', 2],
    ['1.1.1.1', 3],
    ['1.1.1.1.1', 4],
  ])
})

it('promotes cyclic and missing parents so no row disappears', () => {
  const rows = buildWbsRows([item('a', 'b', 0), item('b', 'a', 0), item('c', 'missing', 1)])
  expect(new Set(rows.map((row) => row.id))).toEqual(new Set(['a', 'b', 'c']))
  expect(rows.some((row) => row.parentId === null)).toBe(true)
})

it('uses the same hierarchy visibility for root and expanded timeline views', () => {
  const items = [
    { ...item('parent', null, 0), stack_index: 0 },
    { ...item('child', 'parent', 0), stack_index: 1 },
    { ...item('grandchild', 'child', 0), stack_index: 2 },
  ]
  const rows = buildWbsRows(items)

  expect(filteredWbsRows(rows, 'level:1', new Set()).map((row) => row.id)).toEqual(['parent'])
  expect(filteredWbsRows(rows, 'level:1', new Set(['parent'])).map((row) => row.id)).toEqual(['parent', 'child'])
  expect(filteredWbsRows(rows, 'level:1', new Set(['parent', 'child'])).map((row) => row.id)).toEqual(['parent', 'child', 'grandchild'])
  expect(filteredWbsRows(rows, 'level:2', new Set()).map((row) => row.id)).toEqual(['parent', 'child'])
  expect(filteredWbsRows(rows, 'all', new Set(['parent'])).map((row) => row.id)).toEqual(['parent', 'child'])
  expect(filteredWbsRows(rows, 'all', new Set(['parent', 'child'])).map((row) => row.id)).toEqual(['parent', 'child', 'grandchild'])
})

it('compacts visible stack rows so filtered lanes contract without changing task ids', () => {
  const items = [
    { ...item('parent', null, 0), stack_index: 2 },
    { ...item('child', 'parent', 0), stack_index: 5 },
  ]

  expect(visibleTimelineTasks(items, ['lane'], 'level:1', new Set())).toEqual([
    expect.objectContaining({ id: 'parent', stack_index: 0 }),
  ])
  expect(visibleTimelineTasks(items, ['lane'], 'all', new Set(['parent']))).toEqual([
    expect.objectContaining({ id: 'parent', stack_index: 0 }),
    expect.objectContaining({ id: 'child', stack_index: 1 }),
  ])
  expect(visibleTimelineTasks(items, ['lane'], 'level:-1', new Set()).map((value) => value.id)).toEqual(['parent', 'child'])
})

it('assigns every visible hierarchy item its own row even when persisted stack indexes overlap', () => {
  const items = [
    { ...item('parent', null, 0), stack_index: 0 },
    { ...item('child', 'parent', 0), stack_index: 0 },
    { ...item('grandchild', 'child', 0), stack_index: 0 },
  ]

  expect(visibleTimelineTasks(items, ['lane'], 'all', new Set(['parent', 'child'])).map((value) => [value.id, value.stack_index])).toEqual([
    ['parent', 0],
    ['child', 1],
    ['grandchild', 2],
  ])
})

it('filters by any selected assignee across responsibility types and retains ancestor context', () => {
  const items = [
    { ...item('parent', null, 0), task_id: 'task-parent' },
    { ...item('matching-child', 'parent', 0), task_id: 'task-child' },
    { ...item('other-child', 'parent', 1), task_id: 'task-other' },
  ]
  const assignments: Assignment[] = [
    { id: 'a1', task_id: 'task-child', user_id: 'user-1', subject_key: 'user-1', subject_label: 'One', responsibility: 'accountable' },
    { id: 'a2', task_id: 'task-other', user_id: 'user-2', subject_key: 'user-2', subject_label: 'Two', responsibility: 'informed' },
  ]

  const view = resolveTimelineView(items, ['lane'], 'level:1', new Set(), null, assignments, ['user-1'], 'outline')
  expect(view.rows.map((row) => row.id)).toEqual(['parent', 'matching-child'])
  expect(view.matchingCount).toBe(1)
  expect(view.matchingRowIds).toEqual(new Set(['matching-child']))
  expect(view.contextRowIds).toEqual(new Set(['parent']))
})

it('sorts sibling branches by date in either direction without changing outline codes', () => {
  const items = [
    { ...item('later', null, 0), start_date: '2026-03-01', finish_date: '2026-03-02' },
    { ...item('later-child', 'later', 0), start_date: '2026-03-01', finish_date: '2026-03-01' },
    { ...item('earlier', null, 1), start_date: '2026-01-01', finish_date: '2026-01-02' },
    { ...item('earlier-child', 'earlier', 0), start_date: '2026-01-02', finish_date: '2026-01-02' },
  ]

  const ascending = resolveTimelineView(items, ['lane'], 'all', new Set(['later', 'earlier']), null, [], [], 'start_asc')
  expect(ascending.rows.map((row) => [row.id, row.code])).toEqual([
    ['earlier', '2'], ['earlier-child', '2.1'], ['later', '1'], ['later-child', '1.1'],
  ])
  const descending = resolveTimelineView(items, ['lane'], 'all', new Set(['later', 'earlier']), null, [], [], 'start_desc')
  expect(descending.rows.map((row) => row.id)).toEqual(['later', 'later-child', 'earlier', 'earlier-child'])
})
