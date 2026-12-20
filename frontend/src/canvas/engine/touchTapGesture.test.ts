import { describe, expect, it } from 'vitest'
import { TOUCH_TAP_SLOP_PX, beginTouchTap, touchContactIsDeferred, touchHandleIsDirect, touchTapAfterMove } from './touchTapGesture'

describe('touch tap gesture', () => {
  it('waits to learn tap or pan before acting on items with the select tool', () => {
    expect(touchContactIsDeferred({ tool: 'select', onDirectHandle: false, onSelectedMovableNode: false })).toBe(true)
  })

  it('lets handles and already-selected items be dragged straight away', () => {
    expect(touchContactIsDeferred({ tool: 'select', onDirectHandle: true, onSelectedMovableNode: false })).toBe(false)
    expect(touchContactIsDeferred({ tool: 'select', onDirectHandle: false, onSelectedMovableNode: true })).toBe(false)
  })

  it('leaves drawing and creation tools acting on first contact', () => {
    for (const tool of ['line', 'arrow', 'pencil', 'rect', 'circle', 'text', 'space'] as const) {
      expect(touchContactIsDeferred({ tool, onDirectHandle: false, onSelectedMovableNode: false })).toBe(false)
    }
  })

  it('treats selection-only handles as direct and owned grips as direct only when their item is selected', () => {
    expect(touchHandleIsDirect([null], new Set())).toBe(true)
    expect(touchHandleIsDirect(['lane-a'], new Set())).toBe(false)
    expect(touchHandleIsDirect(['lane-a'], new Set(['lane-a']))).toBe(true)
    expect(touchHandleIsDirect([], new Set(['lane-a']))).toBe(false)
  })

  it('stays a tap while the finger stays inside the slop circle', () => {
    const start = beginTouchTap(7, { x: 100, y: 100 })
    const wobble = touchTapAfterMove(start, { x: 100 + TOUCH_TAP_SLOP_PX - 1, y: 101 })
    expect(wobble.panning).toBe(false)
  })

  it('becomes a pan past the slop and stays one if the finger returns', () => {
    const start = beginTouchTap(7, { x: 100, y: 100 })
    const panned = touchTapAfterMove(start, { x: 100, y: 100 + TOUCH_TAP_SLOP_PX + 1 })
    expect(panned.panning).toBe(true)
    expect(touchTapAfterMove(panned, { x: 100, y: 100 }).panning).toBe(true)
  })
})
