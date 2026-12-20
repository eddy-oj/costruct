import { describe, expect, it } from 'vitest'
import { DATA_CATEGORY_PRESENTATION, SENSITIVITY_PRESENTATION, governanceBadges } from './governancePresentation'

describe('governance presentation', () => {
  it('does not create a placeholder badge when a table has no metadata labels', () => {
    expect(governanceBadges()).toEqual([])
    expect(governanceBadges(null)).toEqual([])
  })

  it('gives every metadata label a distinct coloured icon', () => {
    const presentations = [...Object.values(DATA_CATEGORY_PRESENTATION), ...Object.values(SENSITIVITY_PRESENTATION)]
    expect(presentations.every(({ color, iconPath }) => /^#[0-9a-f]{6}$/i.test(color) && iconPath.length > 8)).toBe(true)
    expect(new Set(Object.values(DATA_CATEGORY_PRESENTATION).map(({ iconPath }) => iconPath)).size).toBe(Object.keys(DATA_CATEGORY_PRESENTATION).length)
    expect(new Set(Object.values(SENSITIVITY_PRESENTATION).map(({ iconPath }) => iconPath)).size).toBe(Object.keys(SENSITIVITY_PRESENTATION).length)
    expect(SENSITIVITY_PRESENTATION.confidential).toMatchObject({ color: '#ef4444', label: 'Confidential' })
  })
})
