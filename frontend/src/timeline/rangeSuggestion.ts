import { addDays, inclusiveDays } from './geometry'

export const LONG_TIMELINE_DAY_THRESHOLD = 180
export const SUGGESTED_TIMELINE_DAYS = 30

export interface TimelineRangeSuggestion {
  originalStart: string
  originalFinish: string
  suggestedStart: string
  suggestedFinish: string
  dayCount: number
}

export function suggestTimelineRange(start: string, finish: string): TimelineRangeSuggestion | null {
  const dayCount = inclusiveDays(start, finish)
  if (dayCount <= LONG_TIMELINE_DAY_THRESHOLD) return null
  return {
    originalStart: start,
    originalFinish: finish,
    suggestedStart: addDays(finish, -(SUGGESTED_TIMELINE_DAYS - 1)),
    suggestedFinish: finish,
    dayCount,
  }
}
