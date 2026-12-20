import { describe, expect, it } from 'vitest'
import { buildPdfFromJpeg } from './bpmnPdfExport'

describe('BPMN PDF adapter', () => {
  it('wraps a JPEG in a structurally indexed one-page PDF', () => {
    const bytes = buildPdfFromJpeg(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]), 32, 24, 'Approval (v1)')
    const text = new TextDecoder('latin1').decode(bytes)
    expect(text.startsWith('%PDF-1.4')).toBe(true)
    expect(text).toContain('/Subtype /Image /Width 32 /Height 24')
    expect(text).toContain('/Title (Approval \\(v1\\))')
    expect(text.endsWith('%%EOF\n')).toBe(true)
    const startXref = Number(text.match(/startxref\n(\d+)\n/)?.[1])
    expect(text.slice(startXref, startXref + 4)).toBe('xref')
    const entries = text.slice(startXref).split('\n').slice(3, 9)
    entries.forEach((entry, index) => expect(text.slice(Number(entry.slice(0, 10)))).toMatch(new RegExp(`^${index + 1} 0 obj`)))
  })
})
