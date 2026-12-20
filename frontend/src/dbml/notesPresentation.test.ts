import { describe, expect, it } from 'vitest'
import { dbmlNotes, fitDbmlPreview } from './notesPresentation'

const measure = (text: string) => Array.from(text).reduce((width, char) => width + (char === 'W' ? 3 : 1), 0)

describe('DBML notes presentation', () => {
  it('fits measured text with an ellipsis only when content is omitted', () => {
    expect(fitDbmlPreview(' WW abc ', 8, measure)).toBe('WW …')
    expect(fitDbmlPreview('short', 5, measure)).toBe('short')
    expect(fitDbmlPreview('long', 1, measure)).toBe('…')
    expect(fitDbmlPreview('long', 0, measure)).toBe('')
    expect(fitDbmlPreview('long', -20, measure)).toBe('')
    expect(fitDbmlPreview(' \n ', 5, measure)).toBe('')
  })
  it('normalizes only the preview, without a fixed character cutoff or broken Unicode', () => {
    const note = 'one\n  two\tthree'
    expect(fitDbmlPreview(note, 20, measure)).toBe('one two three')
    expect(dbmlNotes(note)).toBe(note)
    expect(dbmlNotes('  first\n  indented\n')).toBe('  first\n  indented\n')
    expect(dbmlNotes('  group\n', 'group')).toBe('  group\n')
    expect(fitDbmlPreview('a'.repeat(300), 400, measure)).toHaveLength(300)
    expect(fitDbmlPreview('😀😀😀😀', 3, measure)).toBe('😀😀…')
  })
  it('provides explicit empty-state text for tables and groups', () => {
    expect(dbmlNotes('  \n ')).toBe('No table notes')
    expect(dbmlNotes(undefined, 'group')).toBe('No group notes')
  })
})
