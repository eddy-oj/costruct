import { describe, expect, it } from 'vitest'
import type { TimelineDependency, TimelineTask } from '../types'
import { planDependencyMove } from './dependencyMove'

const item = (id: string, start: string, finish: string, parentId: string | null = null): TimelineTask => ({
  id, timeline_id: 'timeline', task_id: `task-${id}`, parent_id: parentId, sibling_order: 0,
  lane_id: 'lane', stack_index: 0, start_date: start, finish_date: finish, revision: 0,
})
const dependency = (id: string, predecessorId: string, successorId: string, dependencyType: TimelineDependency['dependency_type'] = 'finish_to_start', lagDays = 0): TimelineDependency => ({
  id, timeline_id: 'timeline', predecessor_id: predecessorId, successor_id: successorId,
  dependency_type: dependencyType, lag_days: lagDays,
})

describe('dependency move planning', () => {
  it('detects when a later predecessor violates its successor constraint', () => {
    const plan = planDependencyMove('a', 4, [item('a', '2026-08-01', '2026-08-05'), item('b', '2026-08-08', '2026-08-10')], [dependency('ab', 'a', 'b')])
    expect(plan.violatedDependencies.map((value) => value.id)).toEqual(['ab'])
    expect([...plan.dependentIds]).toEqual(['b'])
  })

  it('accounts for dependency type and lag', () => {
    const schedules = [item('a', '2026-08-01', '2026-08-03'), item('b', '2026-08-06', '2026-08-09')]
    expect(planDependencyMove('a', 3, schedules, [dependency('ss', 'a', 'b', 'start_to_start', 2)]).violatedDependencies).toHaveLength(0)
    expect(planDependencyMove('a', 4, schedules, [dependency('ss', 'a', 'b', 'start_to_start', 2)]).violatedDependencies).toHaveLength(1)
    expect(planDependencyMove('a', 3, schedules, [dependency('ff', 'a', 'b', 'finish_to_finish', 4)]).violatedDependencies).toHaveLength(1)
  })

  it('includes downstream dependency branches and hierarchy descendants', () => {
    const schedules = [
      item('a', '2026-08-01', '2026-08-05'), item('a-child', '2026-08-02', '2026-08-03', 'a'),
      item('b', '2026-08-06', '2026-08-08'), item('b-child', '2026-08-07', '2026-08-07', 'b'),
      item('c', '2026-08-09', '2026-08-11'),
    ]
    const plan = planDependencyMove('a', 2, schedules, [dependency('ab', 'a-child', 'b'), dependency('bc', 'b', 'c')])
    expect([...plan.movedBranchIds]).toEqual(['a', 'a-child'])
    expect([...plan.dependentIds]).toEqual(['b', 'c', 'b-child'])
  })
})
