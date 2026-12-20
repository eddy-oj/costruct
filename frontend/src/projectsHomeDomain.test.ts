import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DEFAULT_ROOM_ATMOSPHERE,
  projectBarGeometry,
  roomFromSearch,
  stationFromHash,
  timelineWindow,
} from './projectsHomeDomain'

describe('projects home routing state', () => {
  it('defaults new users to the Editorial Gallery afternoon atmosphere', () => {
    expect(DEFAULT_ROOM_ATMOSPHERE).toBe('editorial-gallery')
  })

  it('accepts only known room atmosphere query values', () => {
    expect(roomFromSearch('?room=nocturnal-data')).toBe('nocturnal-data')
    expect(roomFromSearch(`?room=${DEFAULT_ROOM_ATMOSPHERE}&view=portfolio`)).toBe(DEFAULT_ROOM_ATMOSPHERE)
    expect(roomFromSearch('?room=unknown-room')).toBeUndefined()
    expect(roomFromSearch('')).toBeUndefined()
  })

  it('maps only navigable station hashes', () => {
    expect(stationFromHash('#mission-control')).toBe('mission-control')
    expect(stationFromHash('#projects')).toBe('projects')
    expect(stationFromHash('#milestones')).toBe('milestones')
    expect(stationFromHash('#approvals')).toBe('approvals')
    expect(stationFromHash('#overview')).toBeUndefined()
    expect(stationFromHash('#projects/unsafe')).toBeUndefined()
  })
})

describe('projects home timeline geometry', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-08-21T12:00:00.000Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('uses the requested rolling horizon around today', () => {
    const ninetyDays = timelineWindow([], 'ninety-days')
    expect(ninetyDays.start.toISOString()).toBe('2026-07-22T12:00:00.000Z')
    expect(ninetyDays.end.toISOString()).toBe('2026-10-20T12:00:00.000Z')

    const sixMonths = timelineWindow([], 'six-months')
    expect(sixMonths.start.toISOString()).toBe('2026-07-07T12:00:00.000Z')
    expect(sixMonths.end.toISOString()).toBe('2027-01-03T12:00:00.000Z')
  })

  it('fits dated projects with a fourteen-day buffer and falls back when dates are incomplete', () => {
    const fitted = timelineWindow([
      { range_start: '2026-09-01T00:00:00.000Z', range_end: '2026-10-15T00:00:00.000Z' },
      { range_start: '2026-08-15T00:00:00.000Z', range_end: '2026-12-01T00:00:00.000Z' },
    ], 'fit')
    expect(fitted.start.toISOString()).toBe('2026-08-01T00:00:00.000Z')
    expect(fitted.end.toISOString()).toBe('2026-12-15T00:00:00.000Z')

    const fallback = timelineWindow([{ range_start: '2026-08-15T00:00:00.000Z', range_end: null }], 'fit')
    expect(fallback.start.toISOString()).toBe('2026-07-07T12:00:00.000Z')
    expect(fallback.end.toISOString()).toBe('2027-01-03T12:00:00.000Z')
  })

  it('clips project bars to the visible window and rejects unusable ranges', () => {
    const start = new Date('2026-01-01T00:00:00.000Z')
    const end = new Date('2026-01-11T00:00:00.000Z')

    expect(projectBarGeometry({ range_start: '2026-01-03T00:00:00.000Z', range_end: '2026-01-08T00:00:00.000Z' }, start, end)).toEqual({ left: 20, width: 50 })
    expect(projectBarGeometry({ range_start: '2025-12-25T00:00:00.000Z', range_end: '2026-01-06T00:00:00.000Z' }, start, end)).toEqual({ left: 0, width: 50 })
    expect(projectBarGeometry({ range_start: '2026-01-20T00:00:00.000Z', range_end: '2026-01-21T00:00:00.000Z' }, start, end)).toBeNull()
    expect(projectBarGeometry({ range_start: 'not-a-date', range_end: '2026-01-08T00:00:00.000Z' }, start, end)).toBeNull()
    expect(projectBarGeometry({ range_start: null, range_end: null }, start, end)).toBeNull()
  })
})
