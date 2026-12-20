import type { ModelObject, TimelineTask } from '../types'

export interface ModelObjectTimelineDropTarget {
  timelineId: string
  laneId: string | null
  date: string
}

export function canDropModelObjectOnTimeline(item: ModelObject): boolean {
  return item.object_type !== 'timeline'
    && !item.object_type.startsWith('bpmn')
}

export function nextTimelineStackIndex(
  schedules: TimelineTask[],
  laneId: string,
  startDate: string,
  finishDate: string,
): number {
  const occupied = new Set(schedules
    .filter((item) => item.lane_id === laneId && item.start_date <= finishDate && item.finish_date >= startDate)
    .map((item) => item.stack_index))
  let stackIndex = 0
  while (occupied.has(stackIndex)) stackIndex += 1
  return stackIndex
}
