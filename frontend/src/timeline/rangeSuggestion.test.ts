import { describe, expect, it } from 'vitest'
import { suggestTimelineRange } from './rangeSuggestion'

describe('suggestTimelineRange', () => {
  it('leaves ordinary ranges alone', () => {
    expect(suggestTimelineRange('2026-01-01', '2026-03-01')).toBeNull()
  })

  it('suggests the last 30 inclusive days of a long schedule', () => {
    expect(suggestTimelineRange('2025-01-01', '2026-08-17')).toEqual({
      originalStart: '2025-01-01',
      originalFinish: '2026-08-17',
      suggestedStart: '2026-07-19',
      suggestedFinish: '2026-08-17',
      dayCount: 594,
    })
  })
})
