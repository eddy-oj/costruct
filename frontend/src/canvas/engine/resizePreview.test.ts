import { describe, expect, it } from 'vitest'
import { fixedPreviewTextTransform } from './resizePreview'

describe('fixedPreviewTextTransform', () => {
  it.each([0.25, 0.75, 1, 1.5, 3])('keeps text size and inset fixed while the bar scales to %s', (barScale) => {
    const transform = fixedPreviewTextTransform(barScale, 6)

    expect(barScale * transform.scaleX).toBeCloseTo(1)
    expect(barScale * transform.x).toBeCloseTo(6)
  })
})
