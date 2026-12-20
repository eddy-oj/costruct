import { describe, expect, it } from 'vitest'
import type { CanvasNode } from '../types'
import { applyPresentationStatusOption, presentationStatus, presentationStatusPayload, resetPresentationStatusAppearancePayload } from './presentationStatus'

const node = {
  payload: {
    presentationStatus: {
      value: 'pending', label: 'PENDING', fill: '#885500', stroke: '#aa7700', textColor: '#ffffff',
      options: [
        { value: 'ready', label: 'Ready', fill: '#2244aa', stroke: '#3355bb', textColor: '#ffffff' },
      ],
    },
    scenarioProcess: { mapStatus: 'pending', mapStatusLabel: 'Pending' },
  },
} as CanvasNode

describe('presentation status', () => {
  it('normalizes a saved node badge', () => {
    expect(presentationStatus(node)).toMatchObject({ label: 'PENDING', placement: 'bottom-left', fontSize: 14 })
  })

  it('can change a manual badge option without changing process evidence', () => {
    const current = presentationStatus(node)!
    const updated = applyPresentationStatusOption(current, 'ready')
    expect(presentationStatusPayload(node, updated)).toMatchObject({
      presentationStatus: { value: 'ready', label: 'READY', fill: '#2244aa' },
      scenarioProcess: { mapStatus: 'pending', mapStatusLabel: 'Pending' },
    })
  })

  it('removes only the presentation status', () => {
    expect(presentationStatusPayload(node, null)).toEqual({ scenarioProcess: { mapStatus: 'pending', mapStatusLabel: 'Pending' } })
  })

  it('resets older derived badges without changing their mapped state', () => {
    const derived = {
      ...node,
      payload: {
        ...node.payload,
        presentationStatus: {
          ...node.payload.presentationStatus,
          source: 'derived',
          fontSize: 18,
          placement: 'top-right',
        },
        presentationStatusOverride: { fontSize: 18, placement: 'top-right' },
      },
    } as CanvasNode
    expect(resetPresentationStatusAppearancePayload(derived)).toMatchObject({
      presentationStatus: { value: 'pending', fontSize: 14, placement: 'bottom-left' },
      scenarioProcess: { mapStatus: 'pending', mapStatusLabel: 'Pending' },
    })
    expect(resetPresentationStatusAppearancePayload(derived)).not.toHaveProperty('presentationStatusOverride')
  })
})
