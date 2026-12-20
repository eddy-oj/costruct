import type { CanvasEdge } from '../types'

export type FlowAnimationSpeed = 'static' | 'very_slow' | 'slow' | 'normal' | 'fast'
export type FlowAnimationStyle = 'dots' | 'comet' | 'pulse'

export interface FlowAnimationPreferences {
  speed: FlowAnimationSpeed
  style: FlowAnimationStyle
  dotSpacing: number
}

export const MIN_FLOW_DOT_SPACING = 60
export const MAX_FLOW_DOT_SPACING = 180
export const DEFAULT_FLOW_DOT_SPACING = 120

export const DEFAULT_FLOW_ANIMATION_PREFERENCES: FlowAnimationPreferences = {
  speed: 'very_slow',
  style: 'dots',
  dotSpacing: DEFAULT_FLOW_DOT_SPACING,
}

// Keep existing speed IDs tied to their original motion so saved choices do not change pace.
export const FLOW_ANIMATION_SPEEDS: ReadonlyArray<{ value: FlowAnimationSpeed; label: string; pixelsPerSecond: number }> = [
  { value: 'static', label: 'Static', pixelsPerSecond: 0 },
  { value: 'very_slow', label: 'Slow', pixelsPerSecond: 8 },
  { value: 'slow', label: 'Medium', pixelsPerSecond: 16 },
  { value: 'normal', label: 'Fast', pixelsPerSecond: 28 },
  { value: 'fast', label: 'Very fast', pixelsPerSecond: 45 },
]

export const FLOW_ANIMATION_STYLES: ReadonlyArray<{ value: FlowAnimationStyle; label: string }> = [
  { value: 'dots', label: 'Dots' },
  { value: 'comet', label: 'Comet' },
  { value: 'pulse', label: 'Pulse' },
]

export const FLOW_ANIMATION_STORAGE_KEY = 'costruct:flow-animation'
export const FLOW_ANIMATION_PULSE_GAP_MS = 500

export function flowAnimationPulseSweepDuration(speed: FlowAnimationSpeed): number {
  if (speed === 'very_slow') return 3600
  if (speed === 'slow') return 2400
  if (speed === 'fast') return 1200
  if (speed === 'normal') return 1700
  return 0
}

export function normalizeFlowAnimationPreferences(value: unknown): FlowAnimationPreferences {
  const candidate = value && typeof value === 'object' ? value as Partial<FlowAnimationPreferences> : {}
  const speed = FLOW_ANIMATION_SPEEDS.some((option) => option.value === candidate.speed)
    ? candidate.speed as FlowAnimationSpeed
    : DEFAULT_FLOW_ANIMATION_PREFERENCES.speed
  const requestedStyle = typeof candidate.style === 'string' ? String(candidate.style) : ''
  const style = requestedStyle === 'chevrons'
    ? 'pulse'
    : FLOW_ANIMATION_STYLES.some((option) => option.value === requestedStyle)
    ? requestedStyle as FlowAnimationStyle
    : DEFAULT_FLOW_ANIMATION_PREFERENCES.style
  const requestedDotSpacing = Number(candidate.dotSpacing)
  const dotSpacing = Number.isFinite(requestedDotSpacing)
    ? Math.min(MAX_FLOW_DOT_SPACING, Math.max(MIN_FLOW_DOT_SPACING, Math.round(requestedDotSpacing)))
    : DEFAULT_FLOW_ANIMATION_PREFERENCES.dotSpacing
  return { speed, style, dotSpacing }
}

export function flowAnimationPixelsPerSecond(speed: FlowAnimationSpeed): number {
  return FLOW_ANIMATION_SPEEDS.find((option) => option.value === speed)?.pixelsPerSecond || 0
}

export function isEdgeAnimationEnabled(edge: Pick<CanvasEdge, 'directed' | 'style'>): boolean {
  if (edge.style.dbmlRelationship === true) return false
  if (typeof edge.style.animated === 'boolean') return edge.style.animated
  return edge.directed
}

export function readFlowAnimationPreferences(storage: Pick<Storage, 'getItem'> = localStorage): FlowAnimationPreferences {
  try {
    const stored = storage.getItem(FLOW_ANIMATION_STORAGE_KEY)
    return stored ? normalizeFlowAnimationPreferences(JSON.parse(stored)) : { ...DEFAULT_FLOW_ANIMATION_PREFERENCES }
  } catch {
    return { ...DEFAULT_FLOW_ANIMATION_PREFERENCES }
  }
}

export function writeFlowAnimationPreferences(preferences: FlowAnimationPreferences, storage: Pick<Storage, 'setItem'> = localStorage) {
  try {
    storage.setItem(FLOW_ANIMATION_STORAGE_KEY, JSON.stringify(normalizeFlowAnimationPreferences(preferences)))
  } catch {
    // The preference remains active for this session if browser storage is unavailable.
  }
}
