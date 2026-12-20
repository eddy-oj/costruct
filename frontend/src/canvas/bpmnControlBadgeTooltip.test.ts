import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BpmnFinancialControl } from '../types'
import { makeBpmnControl } from './bpmn'
import {
  BPMN_CONTROL_BADGE_TOOLTIP_DELAY_MS,
  BpmnControlBadgeTooltipController,
  bpmnControlBadgeTooltipTarget,
} from './bpmnControlBadgeTooltip'

afterEach(() => vi.useRealTimers())

const controls = (...updates: Partial<BpmnFinancialControl>[]) => updates.map((update, index) => ({
  ...makeBpmnControl(index),
  ...update,
}))

describe('BPMN governance-control badge tooltip', () => {
  it('summarises one control', () => {
    expect(bpmnControlBadgeTooltipTarget('task', controls({ name: 'Invoice approval', description: 'Checks invoices before payment.', status: 'draft' }), { x: 10, y: 20 })).toMatchObject({
      title: 'Invoice approval',
      summary: expect.stringContaining('Checks invoices before payment.\nCTRL-001 · preventive · manual · draft · not tested'),
    })
  })

  it('lists several controls compactly', () => {
    expect(bpmnControlBadgeTooltipTarget('task', controls({ name: 'Invoice approval', status: 'deficient' }, { name: 'Payment evidence', status: 'active', testing_status: 'passed' }), { x: 10, y: 20 })).toMatchObject({
      title: '2 governance controls',
      summary: '• Invoice approval — deficient, not tested\n• Payment evidence — active, passed',
    })
  })

  it('shows after exactly 80 ms and hides immediately on exit', () => {
    vi.useFakeTimers()
    const show = vi.fn()
    const hide = vi.fn()
    const controller = new BpmnControlBadgeTooltipController(show, hide)
    const target = bpmnControlBadgeTooltipTarget('task', controls({ status: 'draft' }), { x: 10, y: 20 })

    controller.hover(target)
    vi.advanceTimersByTime(BPMN_CONTROL_BADGE_TOOLTIP_DELAY_MS - 1)
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(show).toHaveBeenCalledWith(target)
    controller.hover(null)
    expect(hide).toHaveBeenCalledOnce()
  })

  it('cancels a pending tooltip when the pointer leaves', () => {
    vi.useFakeTimers()
    const show = vi.fn()
    const controller = new BpmnControlBadgeTooltipController(show, vi.fn())
    controller.hover(bpmnControlBadgeTooltipTarget('task', controls({ status: 'draft' }), { x: 10, y: 20 }))
    controller.clear()
    vi.runAllTimers()
    expect(show).not.toHaveBeenCalled()
  })
})
