import { describe, expect, it } from 'vitest'
import { clampNodeFontSize, clampNodeOpacity, defaultNodeFillOpacity, nodeSupportsCornerRadius, normalizeNodeColorInput, normalizeNodeCornerRadius, resolveNodeCornerRadius, resolveNodeFontSize, validNodeColor } from './nodeAppearance'

describe('node appearance controls', () => {
  it('accepts six-digit colours and falls back for unsupported values', () => {
    expect(validNodeColor('#A1b2C3', '#000000')).toBe('#A1b2C3')
    expect(validNodeColor('transparent', '#112233')).toBe('#112233')
    expect(normalizeNodeColorInput('#12AbEf')).toBe('#12abef')
    expect(normalizeNodeColorInput('09f')).toBe('#0099ff')
    expect(normalizeNodeColorInput('not-a-colour')).toBeNull()
  })

  it('clamps custom font sizes to the supported range', () => {
    expect(clampNodeFontSize(4)).toBe(8)
    expect(clampNodeFontSize('28')).toBe(28)
    expect(clampNodeFontSize(900)).toBe(400)
    expect(clampNodeFontSize('invalid', 18)).toBe(18)
  })

  it('keeps a configured font size when resolving rendered captions', () => {
    expect(resolveNodeFontSize(21, 11)).toBe(21)
    expect(resolveNodeFontSize(undefined, 11)).toBe(11)
  })

  it('clamps opacity and makes custom-shape backing fills transparent by default', () => {
    expect(clampNodeOpacity(-0.2)).toBe(0)
    expect(clampNodeOpacity('0.45')).toBe(0.45)
    expect(clampNodeOpacity(2)).toBe(1)
    expect(clampNodeOpacity(undefined, 0.7)).toBe(0.7)
    expect(defaultNodeFillOpacity({ node_type: 'image', payload: { canvasCustomShape: true } })).toBe(0)
    expect(defaultNodeFillOpacity({ node_type: 'image', payload: {} })).toBe(1)
  })

  it('resolves custom and responsive pill corner radii for supported cards', () => {
    const card = { node_type: 'rect' as const, payload: {}, style: {}, width: 160, height: 80 }
    expect(nodeSupportsCornerRadius(card)).toBe(true)
    expect(resolveNodeCornerRadius(card)).toBe(9)
    expect(resolveNodeCornerRadius({ ...card, style: { cornerRadius: 12 } })).toBe(12)
    expect(resolveNodeCornerRadius({ ...card, style: { cornerRadius: 'pill' } })).toBe(40)
    expect(resolveNodeCornerRadius({ ...card, style: { cornerRadius: 'pill' }, height: 48 })).toBe(24)
    expect(normalizeNodeCornerRadius(-4, 9)).toBe(0)
    expect(normalizeNodeCornerRadius(5_000, 9)).toBe(999)
  })

  it('excludes notation-defined and custom silhouette geometry from radius controls', () => {
    expect(nodeSupportsCornerRadius({ node_type: 'circle', payload: {} })).toBe(false)
    expect(nodeSupportsCornerRadius({ node_type: 'icon', payload: { nodeShape: 'diamond' } })).toBe(false)
    expect(nodeSupportsCornerRadius({ node_type: 'image', payload: { canvasCustomShape: true } })).toBe(false)
    expect(nodeSupportsCornerRadius({ node_type: 'bpmnTask', payload: {} })).toBe(false)
    expect(nodeSupportsCornerRadius({ node_type: 'dbmlTable', payload: {} })).toBe(false)
  })
})
