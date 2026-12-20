import { describe, expect, it } from 'vitest'
import { compactExplorerGrid, orderedExplorerSelection, updateExplorerSelection, type ExplorerSelectionState } from './explorerSelection'

const order = ['board:1', 'item:parent', 'item:hidden-child', 'item:last', 'user:1']
const state = (selected: string[] = [], anchor: string | null = null): ExplorerSelectionState => ({ selected: new Set(selected), anchor })

describe('Explorer selection', () => {
  it('replaces selection on a plain click', () => {
    const next = updateExplorerSelection(state(['board:1'], 'board:1'), 'item:last', order)
    expect([...next.selected]).toEqual(['item:last'])
    expect(next.anchor).toBe('item:last')
  })

  it('toggles with Ctrl or Command semantics', () => {
    const added = updateExplorerSelection(state(['board:1'], 'board:1'), 'item:last', order, { toggle: true })
    expect([...added.selected]).toEqual(['board:1', 'item:last'])
    const removed = updateExplorerSelection(added, 'board:1', order, { toggle: true })
    expect([...removed.selected]).toEqual(['item:last'])
  })

  it('selects the range represented by the supplied visible row order', () => {
    const next = updateExplorerSelection(state(['item:parent'], 'item:parent'), 'item:last', order, { range: true })
    expect([...next.selected]).toEqual(['item:parent', 'item:hidden-child', 'item:last'])
  })

  it('adds the supplied row range when toggle and range modifiers are combined', () => {
    const next = updateExplorerSelection(state(['board:1', 'item:parent'], 'item:parent'), 'item:last', order, { toggle: true, range: true })
    expect([...next.selected]).toEqual(['board:1', 'item:parent', 'item:hidden-child', 'item:last'])
  })

  it('returns selected keys in logical Explorer order', () => {
    expect(orderedExplorerSelection(new Set(['user:1', 'board:1', 'item:last']), order)).toEqual(['board:1', 'item:last', 'user:1'])
  })

  it('centers an approximately square compact grid using the largest actual bounds', () => {
    expect(compactExplorerGrid([
      { width: 150, height: 100 },
      { width: 190, height: 108 },
      { width: 130, height: 130 },
      { width: 170, height: 84 },
    ], { x: 500, y: 400 })).toEqual([
      { x: 389, y: 319 }, { x: 611, y: 319 },
      { x: 389, y: 481 }, { x: 611, y: 481 },
    ])
  })
})
