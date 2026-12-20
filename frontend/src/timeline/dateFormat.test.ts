import { describe, expect, it } from 'vitest'
import { formatTimelineDate, parseTimelineDate } from './dateFormat'

describe('timeline date display', () => {
  it('formats ISO calendar dates using the requested compact display', () => {
    expect(formatTimelineDate('2026-03-20')).toBe('20-Mar-26')
    expect(formatTimelineDate('2026-08-04')).toBe('04-Aug-26')
  })

  it('parses compact and four-digit-year input back to ISO', () => {
    expect(parseTimelineDate('20-Mar-26')).toBe('2026-03-20')
    expect(parseTimelineDate('20-mar-2026')).toBe('2026-03-20')
    expect(parseTimelineDate('2026-03-20')).toBe('2026-03-20')
  })

  it('rejects impossible or ambiguous dates', () => {
    expect(parseTimelineDate('31-Feb-26')).toBeNull()
    expect(parseTimelineDate('20/03/26')).toBeNull()
  })
})
