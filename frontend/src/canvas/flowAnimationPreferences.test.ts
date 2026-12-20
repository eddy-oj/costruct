import { describe, expect, it } from 'vitest'
import {
  DEFAULT_FLOW_ANIMATION_PREFERENCES,
  FLOW_ANIMATION_SPEEDS,
  FLOW_ANIMATION_STORAGE_KEY,
  FLOW_ANIMATION_PULSE_GAP_MS,
  flowAnimationPixelsPerSecond,
  flowAnimationPulseSweepDuration,
  isEdgeAnimationEnabled,
  normalizeFlowAnimationPreferences,
  readFlowAnimationPreferences,
  writeFlowAnimationPreferences,
} from './flowAnimationPreferences'

describe('flow animation preferences', () => {
  it('normalizes unknown saved values to safe defaults', () => {
    expect(normalizeFlowAnimationPreferences({ speed: 'warp', style: 'sparks' })).toEqual(DEFAULT_FLOW_ANIMATION_PREFERENCES)
    expect(DEFAULT_FLOW_ANIMATION_PREFERENCES.speed).toBe('very_slow')
    expect(DEFAULT_FLOW_ANIMATION_PREFERENCES.dotSpacing).toBe(120)
    expect(normalizeFlowAnimationPreferences({ speed: 'slow', style: 'pulse', dotSpacing: 48 })).toEqual({ speed: 'slow', style: 'pulse', dotSpacing: 60 })
    expect(normalizeFlowAnimationPreferences({ speed: 'fast', style: 'chevrons', dotSpacing: 999 })).toEqual({ speed: 'fast', style: 'pulse', dotSpacing: 180 })
  })

  it('maps static and animated speeds to renderer values', () => {
    expect(FLOW_ANIMATION_PULSE_GAP_MS).toBe(500)
    expect(FLOW_ANIMATION_SPEEDS.map(({ label, pixelsPerSecond }) => [label, pixelsPerSecond])).toEqual([
      ['Static', 0], ['Slow', 8], ['Medium', 16], ['Fast', 28], ['Very fast', 45],
    ])
    expect(flowAnimationPulseSweepDuration('very_slow')).toBe(3600)
    expect(flowAnimationPulseSweepDuration('slow')).toBe(2400)
    expect(flowAnimationPulseSweepDuration('normal')).toBe(1700)
    expect(flowAnimationPulseSweepDuration('fast')).toBe(1200)
    expect(flowAnimationPixelsPerSecond('static')).toBe(0)
    expect(flowAnimationPixelsPerSecond('very_slow')).toBe(8)
    expect(flowAnimationPixelsPerSecond('slow')).toBe(16)
    expect(flowAnimationPixelsPerSecond('normal')).toBe(28)
    expect(flowAnimationPixelsPerSecond('fast')).toBe(45)
  })

  it('keeps legacy directed edges animated while respecting per-edge overrides', () => {
    expect(isEdgeAnimationEnabled({ directed: true, style: {} })).toBe(true)
    expect(isEdgeAnimationEnabled({ directed: false, style: {} })).toBe(false)
    expect(isEdgeAnimationEnabled({ directed: true, style: { animated: false } })).toBe(false)
    expect(isEdgeAnimationEnabled({ directed: false, style: { animated: true } })).toBe(true)
  })

  it('defaults DBML relationships to static while respecting explicit animation overrides', () => {
    expect(isEdgeAnimationEnabled({ directed: true, style: { dbmlRelationship: true } })).toBe(false)
    expect(isEdgeAnimationEnabled({ directed: true, style: { dbmlRelationship: true, animated: false } })).toBe(false)
    expect(isEdgeAnimationEnabled({ directed: true, style: { dbmlRelationship: true, animated: true } })).toBe(false)
  })

  it('reads and writes the global preference', () => {
    const values = new Map<string, string>()
    const storage = {
      getItem: (key: string) => values.get(key) || null,
      setItem: (key: string, value: string) => { values.set(key, value) },
    }
    writeFlowAnimationPreferences({ speed: 'fast', style: 'comet', dotSpacing: 84 }, storage)
    expect(values.has(FLOW_ANIMATION_STORAGE_KEY)).toBe(true)
    expect(readFlowAnimationPreferences(storage)).toEqual({ speed: 'fast', style: 'comet', dotSpacing: 84 })
    storage.setItem(FLOW_ANIMATION_STORAGE_KEY, JSON.stringify({ speed: 'slow', style: 'dots', dotSpacing: 120 }))
    expect(readFlowAnimationPreferences(storage).speed).toBe('slow')
  })
})
