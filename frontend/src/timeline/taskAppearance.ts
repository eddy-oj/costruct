export interface TimelineTaskAppearance {
  colour: string | null
  fontSize: number
}

export const TIMELINE_TASK_COLOUR_KEY = '_costruct_timeline_colour'
export const TIMELINE_TASK_FONT_SIZE_KEY = '_costruct_timeline_font_size'
export const DEFAULT_TIMELINE_TASK_FONT_SIZE = 11

export const TIMELINE_TASK_COLOURS = [
  { label: 'Blue', value: '#3B82F6' },
  { label: 'Teal', value: '#14B8A6' },
  { label: 'Green', value: '#22C55E' },
  { label: 'Amber', value: '#F59E0B' },
  { label: 'Orange', value: '#F97316' },
  { label: 'Red', value: '#EF4444' },
  { label: 'Purple', value: '#8B5CF6' },
  { label: 'Pink', value: '#EC4899' },
] as const

export const TIMELINE_TASK_FONT_SIZES = [9, 11, 13, 15, 18] as const

const validColour = (value: unknown) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)

export function timelineTaskAppearance(metadata: Record<string, unknown>): TimelineTaskAppearance {
  const rawSize = Number(metadata[TIMELINE_TASK_FONT_SIZE_KEY])
  return {
    colour: validColour(metadata[TIMELINE_TASK_COLOUR_KEY]) ? String(metadata[TIMELINE_TASK_COLOUR_KEY]).toUpperCase() : null,
    fontSize: Number.isFinite(rawSize) && rawSize >= 8 && rawSize <= 24 ? rawSize : DEFAULT_TIMELINE_TASK_FONT_SIZE,
  }
}

export function withTimelineTaskAppearance(
  metadata: Record<string, unknown>,
  patch: Partial<TimelineTaskAppearance>,
): Record<string, unknown> {
  const next = { ...metadata }
  if ('colour' in patch) {
    if (validColour(patch.colour)) next[TIMELINE_TASK_COLOUR_KEY] = String(patch.colour).toUpperCase()
    else delete next[TIMELINE_TASK_COLOUR_KEY]
  }
  if ('fontSize' in patch) {
    const fontSize = Number(patch.fontSize)
    if (Number.isFinite(fontSize) && fontSize >= 8 && fontSize <= 24 && fontSize !== DEFAULT_TIMELINE_TASK_FONT_SIZE) next[TIMELINE_TASK_FONT_SIZE_KEY] = fontSize
    else delete next[TIMELINE_TASK_FONT_SIZE_KEY]
  }
  return next
}
