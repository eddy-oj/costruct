export type ProjectsHomeStation = 'overview' | 'mission-control' | 'projects' | 'milestones' | 'approvals'
export type ProjectHealth = 'blocked' | 'overdue' | 'complete' | 'on_track' | 'unscheduled'

export interface RoomAtmosphere {
  id: string
  label: string
  description: string
  mood: string
  time: string
  tone: 'light' | 'dark'
}

export const ROOM_ATMOSPHERES: RoomAtmosphere[] = [
  { id: 'biophilic-loft', label: 'Biophilic Loft', description: 'Natural light, living architecture and calm integrated technology.', mood: 'Restore', time: 'Daylight', tone: 'light' },
  { id: 'luminous-glass', label: 'Luminous Glass', description: 'Airy glass architecture for a clear, energetic start to the day.', mood: 'Clarity', time: 'Morning', tone: 'light' },
  { id: 'editorial-gallery', label: 'Editorial Gallery', description: 'Quiet architectural luxury built around a monolithic cobalt data wall.', mood: 'Reflect', time: 'Afternoon', tone: 'light' },
  { id: 'nocturnal-data', label: 'Nocturnal Studio', description: 'A focused dark environment with cinematic cobalt light.', mood: 'Deep focus', time: 'Night', tone: 'dark' },
  { id: 'spatial-light', label: 'Spatial Light Lab', description: 'A pearl-white spatial computing environment shaped by light.', mood: 'Imagine', time: 'Adaptive', tone: 'light' },
]

export const DEFAULT_ROOM_ATMOSPHERE = 'editorial-gallery'
export const ROOM_ATMOSPHERES_BY_ID = Object.fromEntries(ROOM_ATMOSPHERES.map((room) => [room.id, room])) as Record<string, RoomAtmosphere>

export function roomFromSearch(search: string): string | undefined {
  const candidate = new URLSearchParams(search).get('room') || ''
  return ROOM_ATMOSPHERES_BY_ID[candidate] ? candidate : undefined
}

export function stationFromHash(hash: string): ProjectsHomeStation | undefined {
  const candidate = hash.replace(/^#/, '')
  return candidate === 'mission-control' || candidate === 'projects' || candidate === 'milestones' || candidate === 'approvals' ? candidate : undefined
}

export function formatCompactDate(value?: string | Date | null): string {
  if (!value) return '—'
  const date = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }).format(date)
}

export interface TimelineProject {
  range_start?: string | null
  range_end?: string | null
}

export function timelineWindow(projects: TimelineProject[], horizon: 'ninety-days' | 'six-months' | 'fit' = 'six-months') {
  const now = new Date()
  if (horizon === 'ninety-days') return { start: new Date(now.getTime() - 30 * 86400000), end: new Date(now.getTime() + 60 * 86400000) }
  if (horizon === 'six-months') return { start: new Date(now.getTime() - 45 * 86400000), end: new Date(now.getTime() + 135 * 86400000) }

  const starts = projects.map((project) => project.range_start ? new Date(project.range_start).getTime() : Number.NaN).filter(Number.isFinite)
  const ends = projects.map((project) => project.range_end ? new Date(project.range_end).getTime() : Number.NaN).filter(Number.isFinite)
  if (!starts.length || !ends.length) return { start: new Date(now.getTime() - 45 * 86400000), end: new Date(now.getTime() + 135 * 86400000) }
  const padding = 14 * 86400000
  return { start: new Date(Math.min(...starts) - padding), end: new Date(Math.max(...ends) + padding) }
}

export function projectBarGeometry(project: TimelineProject, start: Date, end: Date) {
  if (!project.range_start || !project.range_end) return null
  const projectStart = new Date(project.range_start).getTime()
  const projectEnd = new Date(project.range_end).getTime()
  if (!Number.isFinite(projectStart) || !Number.isFinite(projectEnd)) return null
  const windowStart = start.getTime()
  const windowEnd = end.getTime()
  const span = Math.max(1, windowEnd - windowStart)
  if (projectEnd < windowStart || projectStart > windowEnd) return null
  const clippedStart = Math.max(projectStart, windowStart)
  const clippedEnd = Math.min(projectEnd, windowEnd)
  return {
    left: Math.max(0, Math.min(100, ((clippedStart - windowStart) / span) * 100)),
    width: Math.max(1.5, Math.min(100, ((clippedEnd - clippedStart) / span) * 100)),
  }
}
