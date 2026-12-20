import { describe, expect, it } from 'vitest'
import { contentLinkControlLabel } from './contentLinkControl'

describe('canvas content-link chip', () => {
  it('names the destination, counts several links, and shows loading', () => {
    expect(contentLinkControlLabel(1, false, 'Supplier approval')).toBe('↗ Supplier approval')
    expect(contentLinkControlLabel(1)).toBe('↗ Open link')
    expect(contentLinkControlLabel(2)).toBe('2 links ▾')
    expect(contentLinkControlLabel(0, false, 'Finance board')).toBe('↗ Finance board')
    expect(contentLinkControlLabel(0)).toBe('↗ Open')
    expect(contentLinkControlLabel(0, true)).toBe('Links…')
  })
})
