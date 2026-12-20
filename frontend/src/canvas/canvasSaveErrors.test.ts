import { describe, expect, it } from 'vitest'
import { describeCanvasSaveError, unsavedCanvasVersionMessage } from './canvasSaveErrors'

const apiError = (message: string, detail?: unknown) => Object.assign(new Error(message), { status: 422, body: { detail } })

describe('describeCanvasSaveError', () => {
  it('explains known server codes in plain English', () => {
    const message = describeCanvasSaveError(apiError('duplicate_entity', { code: 'duplicate_entity', id: 'node-1' }))
    expect(message).toMatch(/already exists on this canvas/)
    expect(message).not.toContain('duplicate_entity')
    expect(describeCanvasSaveError(apiError('missing_entity', { code: 'missing_entity' }))).toMatch(/already been removed/)
  })

  it('prefers the plain-English explanation over a technical server message for a known code', () => {
    const message = describeCanvasSaveError(apiError('Canonical BPMN semantic and diagram fields must be changed', {
      code: 'normative_graph_patch_required',
      message: 'Canonical BPMN semantic and diagram fields must be changed',
    }))
    expect(message).toMatch(/BPMN editing tools/)
  })

  it('keeps a readable server message for unknown codes', () => {
    expect(describeCanvasSaveError(apiError('The lane is still in use', { code: 'bpmn_lane_in_use', message: 'The lane is still in use' })))
      .toBe('The lane is still in use')
  })

  it('never shows a bare unknown code', () => {
    const message = describeCanvasSaveError(apiError('some_new_rejection', { code: 'some_new_rejection' }))
    expect(message).not.toContain('some_new_rejection')
    expect(message).toBe('This change needs attention before it can be saved.')
    expect(describeCanvasSaveError(null)).toBe('This change needs attention before it can be saved.')
  })
})

describe('unsavedCanvasVersionMessage', () => {
  it('says the version was saved and why recent edits are missing', () => {
    const message = unsavedCanvasVersionMessage('Someone else changed this canvas at the same time.')
    expect(message).toMatch(/^The version was saved, but your most recent canvas edits are not in it yet\./)
    expect(message).toContain('Someone else changed this canvas at the same time.')
  })

  it('falls back to a general reason', () => {
    expect(unsavedCanvasVersionMessage()).toContain('They are still waiting to save.')
  })
})
