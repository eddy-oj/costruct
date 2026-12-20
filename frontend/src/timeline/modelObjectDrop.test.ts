import { describe, expect, it } from 'vitest'
import type { ModelObject, TimelineTask } from '../types'
import { canDropModelObjectOnTimeline, nextTimelineStackIndex } from './modelObjectDrop'

const modelObject = (objectType: string): ModelObject => ({
  id: 'object-1', project_id: 'project-1', folder_id: null,
  object_type: objectType, name: 'Source object', metadata_values: {}, created_at: '', updated_at: '',
})

const schedule = (id: string, stackIndex: number, startDate: string, finishDate: string): TimelineTask => ({
  id, timeline_id: 'timeline-1', task_id: `task-${id}`, parent_id: null, sibling_order: 0,
  lane_id: 'lane-1', stack_index: stackIndex, start_date: startDate, finish_date: finishDate, revision: 0,
})

describe('model-object timeline drops', () => {
  it('accepts ordinary objects while rejecting timeline and BPMN containers', () => {
    expect(canDropModelObjectOnTimeline(modelObject('item'))).toBe(true)
    expect(canDropModelObjectOnTimeline(modelObject('activity'))).toBe(true)
    expect(canDropModelObjectOnTimeline(modelObject('timeline'))).toBe(false)
    expect(canDropModelObjectOnTimeline(modelObject('bpmnTask'))).toBe(false)
  })

  it('uses the first free overlapping stack row', () => {
    const schedules = [
      schedule('one', 0, '2026-08-01', '2026-08-08'),
      schedule('two', 1, '2026-08-03', '2026-08-04'),
      schedule('later', 2, '2026-09-01', '2026-09-03'),
    ]
    expect(nextTimelineStackIndex(schedules, 'lane-1', '2026-08-04', '2026-08-09')).toBe(2)
    expect(nextTimelineStackIndex(schedules, 'lane-1', '2026-08-20', '2026-08-24')).toBe(0)
  })
})
