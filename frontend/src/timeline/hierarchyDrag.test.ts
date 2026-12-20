import { describe, expect, it } from 'vitest'
import type { TimelineTask } from '../types'
import { fallsOutsideParent, shouldFoldDragBranch, timelineDescendants } from './hierarchyDrag'

const item = (id: string, parentId: string | null, start = '2026-08-10', finish = '2026-08-20'): TimelineTask => ({
  id, timeline_id: 'timeline', task_id: id, parent_id: parentId, sibling_order: 0,
  lane_id: 'lane', stack_index: 0, start_date: start, finish_date: finish, revision: 0,
})

describe('hierarchy drag behavior', () => {
  it('collects the complete subtree at arbitrary depth', () => {
    const items = [item('root', null), item('child', 'root'), item('grandchild', 'child'), item('other', null)]
    expect(timelineDescendants('root', items).map((entry) => entry.id)).toEqual(['child', 'grandchild'])
  })

  it('folds only branches exceeding twenty descendants', () => {
    expect(shouldFoldDragBranch(20)).toBe(false)
    expect(shouldFoldDragBranch(21)).toBe(true)
  })

  it('detects a proposed child range outside its direct parent', () => {
    const parent = item('parent', null)
    const child = item('child', 'parent', '2026-08-12', '2026-08-15')
    expect(fallsOutsideParent(child, '2026-08-09', '2026-08-15', [parent, child])).toBe(true)
    expect(fallsOutsideParent(child, '2026-08-11', '2026-08-19', [parent, child])).toBe(false)
  })
})
