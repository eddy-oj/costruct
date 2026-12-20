import { describe, expect, it, vi } from 'vitest'
import {
  DEFAULT_TIMELINE_APPEARANCE_PREFERENCES,
  formatTimelineTaskLabel,
  normalizeTimelineAppearancePreferences,
  readTimelineAppearancePreferences,
  writeTimelineAppearancePreferences,
} from './appearancePreferences'

describe('timeline appearance preferences', () => {
  it('defaults outline numbers on and preserves an explicit false value', () => {
    expect(normalizeTimelineAppearancePreferences(null)).toEqual(DEFAULT_TIMELINE_APPEARANCE_PREFERENCES)
    expect(normalizeTimelineAppearancePreferences({ showOutlineNumbers: false })).toEqual({ showOutlineNumbers: false })
  })

  it('persists and reads the preference', () => {
    const values = new Map<string, string>()
    const storage = { getItem: vi.fn((key: string) => values.get(key) || null), setItem: vi.fn((key: string, value: string) => values.set(key, value)) }
    writeTimelineAppearancePreferences({ showOutlineNumbers: false }, storage)
    expect(readTimelineAppearancePreferences(storage)).toEqual({ showOutlineNumbers: false })
  })

  it('formats labels from the supplied WBS outline', () => {
    expect(formatTimelineTaskLabel('Migration planning', '7.1', { showOutlineNumbers: true })).toBe('7.1 Migration planning')
    expect(formatTimelineTaskLabel('Migration planning', '7.1', { showOutlineNumbers: false })).toBe('Migration planning')
  })
})
