export interface TimelineAppearancePreferences {
  showOutlineNumbers: boolean
}

export const TIMELINE_APPEARANCE_STORAGE_KEY = 'costruct:timeline-appearance'

export const DEFAULT_TIMELINE_APPEARANCE_PREFERENCES: TimelineAppearancePreferences = {
  showOutlineNumbers: true,
}

export function normalizeTimelineAppearancePreferences(value: unknown): TimelineAppearancePreferences {
  const candidate = value && typeof value === 'object' ? value as Partial<TimelineAppearancePreferences> : {}
  return {
    showOutlineNumbers: typeof candidate.showOutlineNumbers === 'boolean'
      ? candidate.showOutlineNumbers
      : DEFAULT_TIMELINE_APPEARANCE_PREFERENCES.showOutlineNumbers,
  }
}

export function readTimelineAppearancePreferences(storage: Pick<Storage, 'getItem'> = localStorage): TimelineAppearancePreferences {
  try {
    const stored = storage.getItem(TIMELINE_APPEARANCE_STORAGE_KEY)
    return stored ? normalizeTimelineAppearancePreferences(JSON.parse(stored)) : { ...DEFAULT_TIMELINE_APPEARANCE_PREFERENCES }
  } catch {
    return { ...DEFAULT_TIMELINE_APPEARANCE_PREFERENCES }
  }
}

export function writeTimelineAppearancePreferences(preferences: TimelineAppearancePreferences, storage: Pick<Storage, 'setItem'> = localStorage) {
  try {
    storage.setItem(TIMELINE_APPEARANCE_STORAGE_KEY, JSON.stringify(normalizeTimelineAppearancePreferences(preferences)))
  } catch {
    // The in-memory preference remains usable when browser storage is unavailable.
  }
}

export function formatTimelineTaskLabel(title: string, outline: string | undefined, preferences: TimelineAppearancePreferences): string {
  return preferences.showOutlineNumbers && outline ? `${outline} ${title}` : title
}
