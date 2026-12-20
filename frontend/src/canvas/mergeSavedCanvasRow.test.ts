import { describe, expect, it } from 'vitest'
import { mergeSavedCanvasRow } from './mergeSavedCanvasRow'
describe('acknowledgements preserve newer edits', () => {
  it('takes a saved title while keeping a drag and label formatting made while it saved', () => {
    const before = { revision: 1, x: 10, label: { text: 'Before', fontSize: 16 }, style: { fill: '#fff' } }
    const current = { ...before, x: 40, label: { text: 'Before', fontSize: 22 } }
    const saved = { ...before, revision: 2, label: { text: 'Saved title', fontSize: 16 } }
    expect(mergeSavedCanvasRow(before, current, saved)).toEqual({ ...saved, x: 40, label: { text: 'Saved title', fontSize: 22 } })
  })
  it('keeps a locally removed style while taking other saved style fields', () => {
    const before = { revision: 1, style: { fill: '#fff', stroke: '#000' } }
    const current = { revision: 1, style: { fill: '#fff' } }
    const saved = { revision: 2, style: { fill: '#123', stroke: '#000' } }
    expect(mergeSavedCanvasRow(before, current, saved)).toEqual({ revision: 2, style: { fill: '#123' } })
  })
})
