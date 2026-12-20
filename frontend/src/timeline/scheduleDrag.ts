import type { TimelineTask } from '../types'
import { addDays } from './geometry'

export function schedulePatchForDrag(
  item: TimelineTask,
  dayDelta: number,
  edge: 'move' | 'start' | 'finish',
  laneId?: string,
): Partial<TimelineTask> {
  const patch: Partial<TimelineTask> = laneId ? { lane_id: laneId } : {}
  if (!dayDelta) return patch
  if (edge === 'start') patch.start_date = addDays(item.start_date, dayDelta)
  else if (edge === 'finish') patch.finish_date = addDays(item.finish_date, dayDelta)
  else {
    patch.start_date = addDays(item.start_date, dayDelta)
    patch.finish_date = addDays(item.finish_date, dayDelta)
  }
  return patch
}
