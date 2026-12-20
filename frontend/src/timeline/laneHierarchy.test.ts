import { describe, expect, it } from 'vitest'
import type { Task, TimelineLane, TimelineTask } from '../types'
import { timelineLaneSummary, timelineLaneSummaryGroups, timelineLaneSummaryLevel, timelineLaneTreeRows } from './laneHierarchy'

const lane = (id: string, parent_id: string | null, sibling_order: number): TimelineLane => ({ id, timeline_id: 'timeline', parent_id, label: id, sibling_order, sort_order: sibling_order, collapsed: false, base_height: 56 })

describe('timeline lane hierarchy', () => {
  it('orders nested lanes and limits presentation depth', () => {
    const lanes = [lane('root', null, 0), lane('second', null, 1024), lane('child', 'root', 0), lane('grandchild', 'child', 0)]
    expect(timelineLaneTreeRows(lanes).map((row) => [row.lane.id, row.depth])).toEqual([['root', 0], ['child', 1], ['grandchild', 2], ['second', 0]])
    expect(timelineLaneTreeRows(lanes, 'level:2').map((row) => row.lane.id)).toEqual(['root', 'child', 'second'])
  })

  it('derives a parent summary from every descendant lane', () => {
    const lanes = [lane('root', null, 0), lane('child', 'root', 0)]
    const schedules = [
      { id: 'a', timeline_id: 'timeline', task_id: 'a', parent_id: null, sibling_order: 0, lane_id: 'root', stack_index: 0, start_date: '2026-01-03', finish_date: '2026-01-04', revision: 0 },
      { id: 'b', timeline_id: 'timeline', task_id: 'b', parent_id: null, sibling_order: 0, lane_id: 'child', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-09', revision: 0 },
    ] satisfies TimelineTask[]
    const tasks = [
      { id: 'a', project_id: 'project', title: 'A', description: '', status: 'complete', progress: 100, is_milestone: false, metadata_values: {} },
      { id: 'b', project_id: 'project', title: 'B', description: '', status: 'in_progress', progress: 50, is_milestone: false, metadata_values: {} },
    ] satisfies Task[]
    expect(timelineLaneSummary(lanes, schedules, 'root', tasks)).toEqual({ start: '2026-01-01', finish: '2026-01-09', taskCount: 2, completedTaskCount: 1 })
    expect(timelineLaneSummary(lanes, schedules, 'root', tasks, false)).toEqual({ start: '2026-01-03', finish: '2026-01-04', taskCount: 1, completedTaskCount: 1 })
  })

  it('turns each requested lane depth into named summary nodes', () => {
    const lanes = [lane('root', null, 0), lane('second', null, 1024), lane('child', 'root', 0), lane('grandchild', 'child', 0)]
    expect(timelineLaneSummaryLevel('level:-2')).toBe(2)
    expect(timelineLaneSummaryLevel('level:2')).toBeNull()
    expect(timelineLaneSummaryGroups(lanes, 1).map((group) => [group.lane.label, group.nodes.map((item) => item.id)])).toEqual([
      ['Lanes', ['root', 'second']],
    ])
    expect(timelineLaneSummaryGroups(lanes, 2).map((group) => [group.lane.id, group.nodes.map((item) => item.id)])).toEqual([
      ['root', ['root', 'child']],
      ['second', ['second']],
    ])
  })
})
