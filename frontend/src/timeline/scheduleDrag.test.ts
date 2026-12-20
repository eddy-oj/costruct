import { describe, expect, it } from 'vitest'
import type { TimelineTask } from '../types'
import { schedulePatchForDrag } from './scheduleDrag'

const item = {
  id: 'item-1', timeline_id: 'timeline-1', task_id: 'task-1', parent_id: null,
  sibling_order: 0, lane_id: 'lane-a', stack_index: 0,
  start_date: '2026-08-18', finish_date: '2026-08-29', revision: 0,
} satisfies TimelineTask

describe('timeline drag scheduling', () => {
  it('keeps a lane-only move lane-only', () => {
    expect(schedulePatchForDrag(item, 0, 'move', 'lane-b')).toEqual({ lane_id: 'lane-b' })
  })

  it('moves both dates and the lane when horizontal and vertical movement are combined', () => {
    expect(schedulePatchForDrag(item, 2, 'move', 'lane-b')).toEqual({
      lane_id: 'lane-b', start_date: '2026-08-20', finish_date: '2026-08-31',
    })
  })

  it('changes only the selected edge during a resize', () => {
    expect(schedulePatchForDrag(item, -2, 'start')).toEqual({ start_date: '2026-08-16' })
    expect(schedulePatchForDrag(item, 3, 'finish')).toEqual({ finish_date: '2026-09-01' })
  })
})
