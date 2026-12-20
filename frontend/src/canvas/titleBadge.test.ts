import { describe, expect, it } from 'vitest'
import { defaultTitleBadge, labelWithTitleBadge, nodeSupportsTitleBadge, nodeTitleBadge, readingOrder, titleBadgeMetrics } from './titleBadge'

describe('title badges', () => {
  it('reads a stored badge and repairs unusable values', () => {
    expect(nodeTitleBadge({ label: { text: 'Card', titleBadge: { text: ' 7 ', shape: 'circle', fill: '#1B2F52', textColor: '#92afff' } } }))
      .toEqual({ text: '7', shape: 'circle', fill: '#1b2f52', textColor: '#92afff' })
    expect(nodeTitleBadge({ label: { text: 'Card', titleBadge: { text: 'SECTION 1', shape: 'star', fill: 'red', textColor: '' } as never } }))
      .toEqual({ text: 'SECTION 1', shape: 'square', fill: '#1b2f52', textColor: '#92afff' })
    expect(nodeTitleBadge({ label: { text: 'Card', titleBadge: { text: '   ', shape: 'square', fill: '#000000', textColor: '#ffffff' } } })).toBeNull()
    expect(nodeTitleBadge({ label: { text: 'Card' } })).toBeNull()
  })

  it('caps badge text so it stays a short marker', () => {
    expect(defaultTitleBadge('x'.repeat(40)).text).toHaveLength(24)
  })

  it('is offered on plain rectangles and circles only', () => {
    expect(nodeSupportsTitleBadge({ node_type: 'rect', payload: {} })).toBe(true)
    expect(nodeSupportsTitleBadge({ node_type: 'circle', payload: {} })).toBe(true)
    expect(nodeSupportsTitleBadge({ node_type: 'text', payload: {} })).toBe(false)
    expect(nodeSupportsTitleBadge({ node_type: 'rect', payload: { canvasCustomShape: true } })).toBe(false)
  })

  it('sizes number badges as squares and tags as wider pills, scaled from the title', () => {
    const number = titleBadgeMetrics({ text: '1', shape: 'square' }, 20)
    expect(number.width).toBe(number.height)
    expect(number.room).toBe(number.width + number.gap)
    const twoDigits = titleBadgeMetrics({ text: '12', shape: 'circle' }, 20)
    expect(twoDigits.width).toBe(twoDigits.height)
    expect(twoDigits.radius).toBe(twoDigits.height / 2)
    const tag = titleBadgeMetrics({ text: 'SECTION 1', shape: 'pill' }, 20)
    expect(tag.width).toBeGreaterThan(tag.height * 2)
    expect(titleBadgeMetrics({ text: '1', shape: 'square' }, 40).height).toBeGreaterThan(number.height)
  })

  it('adds, edits and removes a badge without touching the rest of the label', () => {
    const label = { text: 'Design first', fontWeight: 'bold' as const, subtitle: 'Details' }
    const added = labelWithTitleBadge(label, defaultTitleBadge('3'))
    expect(added).toMatchObject({ text: 'Design first', fontWeight: 'bold', subtitle: 'Details', titleBadge: { text: '3', shape: 'square' } })
    const edited = labelWithTitleBadge(added, { shape: 'pill', text: 'SECTION 2', fill: '#0b2a33' })
    expect(edited.titleBadge).toEqual({ text: 'SECTION 2', shape: 'pill', fill: '#0b2a33', textColor: '#92afff' })
    expect(labelWithTitleBadge(edited, { text: '' }).titleBadge).toBeUndefined()
    expect(labelWithTitleBadge(edited, null)).toEqual(label)
  })

  it('orders cards top row first, then left to right', () => {
    const cards = [
      { id: 'c', x: 0, y: 220, height: 170 },
      { id: 'b', x: 700, y: 4, height: 170 },
      { id: 'a', x: 0, y: 0, height: 170 },
    ]
    expect(readingOrder(cards).map((card) => card.id)).toEqual(['a', 'b', 'c'])
  })
})
