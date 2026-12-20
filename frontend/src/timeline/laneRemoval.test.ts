import { describe, expect, it } from 'vitest'
import { laneRemovalWarning } from './laneRemoval'

describe('laneRemovalWarning', () => {
  it('names every other timeline that will lose shared project tasks', () => {
    const warning = laneRemovalWarning({ timelineEntryCount: 2, projectTaskCount: 2, otherTimelines: [
      { name: 'Other plan', entryCount: 1 }, { name: 'Milestones', entryCount: 2 },
    ] })
    expect(warning).toContain('delete 2 underlying project tasks')
    expect(warning).toContain('Other plan (1), Milestones (2)')
    expect(warning).toContain('Their entries will be removed there too')
  })
})
