import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  BPMN_LANE_TOOLTIP_DELAY_MS,
  BpmnLaneTooltipController,
  bpmnLaneHeaderAt,
  pointInBpmnLaneHeader,
  type BpmnLaneHeaderRegion,
} from './bpmnLaneTooltip'

const region = (id: string): BpmnLaneHeaderRegion => ({
  id,
  label: `Full ${id} lane name`,
  points: [{ x: 10, y: 10 }, { x: 70, y: 10 }, { x: 70, y: 150 }, { x: 10, y: 150 }],
  minX: 10,
  minY: 10,
  maxX: 70,
  maxY: 150,
})

afterEach(() => vi.useRealTimers())

describe('BPMN lane tooltip', () => {
  it('hit-tests the visible header polygon', () => {
    const lane = region('finance')
    expect(pointInBpmnLaneHeader(lane, { x: 30, y: 80 })).toBe(true)
    expect(pointInBpmnLaneHeader(lane, { x: 90, y: 80 })).toBe(false)
    expect(bpmnLaneHeaderAt([lane], { x: 30, y: 80 })).toBe(lane)
  })

  it('shows the full lane after exactly 100 ms and hides on exit', () => {
    vi.useFakeTimers()
    const show = vi.fn()
    const hide = vi.fn()
    const controller = new BpmnLaneTooltipController(show, hide)
    const lane = region('finance')

    controller.hover(lane)
    vi.advanceTimersByTime(BPMN_LANE_TOOLTIP_DELAY_MS - 1)
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(show).toHaveBeenCalledWith(lane)
    controller.hover(null)
    expect(hide).toHaveBeenCalledOnce()
  })

  it('cancels pending work when switching lanes or being destroyed', () => {
    vi.useFakeTimers()
    const show = vi.fn()
    const hide = vi.fn()
    const controller = new BpmnLaneTooltipController(show, hide)
    const first = region('first')
    const second = region('second')

    controller.hover(first)
    vi.advanceTimersByTime(60)
    controller.hover(second)
    vi.advanceTimersByTime(99)
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(show).toHaveBeenCalledWith(second)

    controller.hover(first)
    controller.destroy()
    vi.runAllTimers()
    expect(show).toHaveBeenCalledTimes(1)
    expect(hide).toHaveBeenCalledOnce()
  })

  it('opens immediately for click or touch disclosure', () => {
    const show = vi.fn()
    const hide = vi.fn()
    const controller = new BpmnLaneTooltipController(show, hide)
    const lane = region('finance')

    controller.open(lane)
    expect(show).toHaveBeenCalledWith(lane)
    controller.clear()
    expect(hide).toHaveBeenCalledOnce()
  })
})
