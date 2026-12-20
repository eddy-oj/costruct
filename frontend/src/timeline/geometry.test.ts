import { describe, expect, it } from 'vitest'
import { activityStartContinuationOffset, addDays, automaticTimelineGridFrequency, dateFromX, displayHeight, inclusiveDays, isTimelineGridLine, layoutLanes, resolveRange, tableHeight, timelineDayWidth, TIMELINE_GEOMETRY, timelineDropPlacement, timelineStackReorder, timelineStructuralDropTarget, timelineStructuralReorderPlan, todayMarkerX, xFromDate } from './geometry'

describe('timeline geometry', () => {
  it('uses inclusive UTC dates and reversible x conversion', () => {
    expect(inclusiveDays('2026-08-01', '2026-08-01')).toBe(1)
    expect(addDays('2026-03-29', 1)).toBe('2026-03-30')
    const x = xFromDate('2026-08-01', '2026-08-10', 32)
    expect(dateFromX('2026-08-01', x, 32)).toBe('2026-08-10')
  })

  it('positions today at the centre of its date cell only when it is inside the range', () => {
    const now = new Date('2026-08-26T22:15:00Z')
    expect(todayMarkerX('2026-08-24', '2026-08-30', 32, now)).toBe(TIMELINE_GEOMETRY.labelGutter + 80)
    expect(todayMarkerX('2026-08-27', '2026-08-30', 32, now)).toBeNull()
  })

  it('returns a continuation offset only when an activity crosses the chart boundary', () => {
    expect(activityStartContinuationOffset(100, 80)).toBe(40)
    expect(activityStartContinuationOffset(140, 80)).toBeNull()
    expect(activityStartContinuationOffset(100, 40)).toBeNull()
    expect(activityStartContinuationOffset(40, 80)).toBeNull()
  })

  it('uses daily grids by default and compacts higher-level frequencies', () => {
    const timeline = { id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 0 }
    expect(timelineDayWidth(timeline)).toBe(32)
    expect(timelineDayWidth({ ...timeline, display_config: { gridFrequency: 'weekly' } })).toBe(10)
    expect(timelineDayWidth({ ...timeline, display_config: { gridFrequency: 'fortnightly' } })).toBe(5)
    expect(timelineDayWidth({ ...timeline, display_config: { gridFrequency: 'monthly' } })).toBe(2.4)
  })

  it('resolves Auto from the visible calendar span', () => {
    expect(automaticTimelineGridFrequency('2026-01-01', '2026-03-31')).toBe('daily')
    expect(automaticTimelineGridFrequency('2026-01-01', '2026-12-31')).toBe('weekly')
    expect(automaticTimelineGridFrequency('2026-01-01', '2027-12-31')).toBe('fortnightly')
    expect(automaticTimelineGridFrequency('2026-08-16', '2029-07-14')).toBe('monthly')
  })

  it('places calendar grid lines at the selected frequency', () => {
    expect(isTimelineGridLine('2026-08-18', '2026-08-19', 'daily')).toBe(true)
    expect(isTimelineGridLine('2026-08-18', '2026-08-24', 'weekly')).toBe(true)
    expect(isTimelineGridLine('2026-08-18', '2026-08-25', 'weekly')).toBe(false)
    expect(isTimelineGridLine('2026-08-18', '2026-08-31', 'fortnightly')).toBe(true)
    expect(isTimelineGridLine('2026-08-18', '2026-09-01', 'monthly')).toBe(true)
  })

  it('preserves chart height when adding the table', () => {
    expect(tableHeight(3)).toBe(180)
    expect(displayHeight('both', 320, 3)).toBe(500)
    expect(displayHeight('timeline', 320, 3)).toBe(320)
  })

  it('extends legacy ranges through scheduled dates while preserving explicitly fixed ranges', () => {
    const schedule = { id: 'item', timeline_id: 'timeline', task_id: 'task', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-07-18', finish_date: '2026-08-11', revision: 0 }
    const timeline = { id: 'timeline', project_id: 'project', name: 'Plan', range_start: '2026-06-26', range_end: '2026-07-20', display_config: {}, revision: 0 }

    expect(resolveRange(timeline, [schedule])).toEqual({ start: '2026-06-26', finish: '2026-08-12' })
    expect(resolveRange({ ...timeline, display_config: { rangeMode: 'fixed' } }, [schedule])).toEqual({ start: '2026-06-26', finish: '2026-07-20' })
  })

  it('grows a lane for stacked activities', () => {
    const lanes = [{ id: 'lane', timeline_id: 't', label: 'Lane', sort_order: 0, collapsed: false, base_height: 56 }]
    const schedules = [{ id: 'a', timeline_id: 't', task_id: 'x', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 2, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 }]
    const layout = layoutLanes(lanes, schedules)[0]
    expect(layout.y).toBe(TIMELINE_GEOMETRY.titleRowHeight + TIMELINE_GEOMETRY.calendarRowHeight)
    expect(layout.height).toBe(110)
  })

  it('previews a same-lane drop beneath an existing activity and shifts lower lanes', () => {
    const lanes = [
      { id: 'lane-1', timeline_id: 't', label: 'Lane 1', sort_order: 0, collapsed: false, base_height: 56 },
      { id: 'lane-2', timeline_id: 't', label: 'Lane 2', sort_order: 1, collapsed: false, base_height: 56 },
    ]
    const schedules = [
      { id: 'existing', timeline_id: 't', task_id: 'x', parent_id: null, sibling_order: 0, lane_id: 'lane-1', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 'dragged', timeline_id: 't', task_id: 'y', parent_id: null, sibling_order: 1, lane_id: 'lane-1', stack_index: 0, start_date: '2026-01-03', finish_date: '2026-01-04', revision: 0 },
    ]

    const target = timelineDropPlacement(lanes, schedules, 'dragged', 130, 19, 'lane-1')
    expect(target).toEqual({ laneId: 'lane-1', stackIndex: 1 })

    const layouts = layoutLanes(lanes, schedules, { timelineTaskId: 'dragged', laneId: target!.laneId, stackIndex: target!.stackIndex })
    expect(layouts[0].height).toBe(83)
    expect(layouts[1].y).toBe(TIMELINE_GEOMETRY.headerHeight + 83)
  })

  it('keeps a populated final lane as a stack target below its current boundary', () => {
    const lanes = [{ id: 'lane', timeline_id: 't', label: 'Lane', sort_order: 0, collapsed: false, base_height: 56 }]
    const schedules = [
      { id: 'existing', timeline_id: 't', task_id: 'x', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 'dragged', timeline_id: 't', task_id: 'y', parent_id: null, sibling_order: 1, lane_id: 'lane', stack_index: 0, start_date: '2026-01-03', finish_date: '2026-01-04', revision: 0 },
    ]

    expect(timelineDropPlacement(lanes, schedules, 'dragged', 220, 19, 'lane')).toMatchObject({ laneId: 'lane', stackIndex: 1 })
  })

  it('moves the first activity beneath the second and compacts their stack rows', () => {
    const schedules = [
      { id: 'confirm', timeline_id: 't', task_id: 'x', parent_id: null, sibling_order: 0, lane_id: 'planning', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-04', revision: 0 },
      { id: 'build', timeline_id: 't', task_id: 'y', parent_id: null, sibling_order: 1, lane_id: 'planning', stack_index: 1, start_date: '2026-01-02', finish_date: '2026-01-08', revision: 0 },
    ]

    expect(timelineStackReorder(schedules, 'confirm', 'planning', 2)).toEqual([
      { timelineTaskId: 'build', laneId: 'planning', stackIndex: 0 },
      { timelineTaskId: 'confirm', laneId: 'planning', stackIndex: 1 },
    ])
    expect(timelineStructuralDropTarget(schedules, 'confirm', 'planning', 2)).toEqual({
      timelineTaskId: 'build', position: 'after',
    })
  })

  it('compacts the old lane when moving an activity into a different lane', () => {
    const schedules = [
      { id: 'a', timeline_id: 't', task_id: 'a', parent_id: null, sibling_order: 0, lane_id: 'one', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-04', revision: 0 },
      { id: 'b', timeline_id: 't', task_id: 'b', parent_id: null, sibling_order: 1, lane_id: 'one', stack_index: 1, start_date: '2026-01-02', finish_date: '2026-01-08', revision: 0 },
      { id: 'c', timeline_id: 't', task_id: 'c', parent_id: null, sibling_order: 2, lane_id: 'two', stack_index: 0, start_date: '2026-01-02', finish_date: '2026-01-08', revision: 0 },
    ]

    expect(timelineStackReorder(schedules, 'a', 'two', 0)).toEqual([
      { timelineTaskId: 'b', laneId: 'one', stackIndex: 0 },
      { timelineTaskId: 'a', laneId: 'two', stackIndex: 0 },
      { timelineTaskId: 'c', laneId: 'two', stackIndex: 1 },
    ])
  })

  it('moves an expanded hierarchy branch as one block after a collapsed sibling', () => {
    const schedule = (id: string, parentId: string | null, siblingOrder: number, stackIndex: number) => ({
      id, timeline_id: 't', task_id: id, parent_id: parentId, sibling_order: siblingOrder,
      lane_id: 'lane', stack_index: stackIndex, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0,
    })
    const schedules = [
      schedule('s00', null, 0, 0),
      schedule('s00.1', 's00', 0, 1),
      schedule('s11', null, 1, 2),
      schedule('s13', null, 2, 3),
      schedule('s12', null, 3, 4),
      schedule('s12.1', 's12', 0, 5),
      schedule('s12.2', 's12', 1, 6),
      schedule('s14', null, 4, 7),
    ]

    const plan = timelineStructuralReorderPlan(schedules, 's12', 'lane', 3)
    expect(plan?.target).toEqual({ timelineTaskId: 's13', position: 'before' })
    const nextStacks = new Map(schedules.map((item) => [item.id, item.stack_index]))
    for (const change of plan?.stackChanges || []) nextStacks.set(change.timelineTaskId, change.stackIndex)
    expect([...nextStacks].sort((left, right) => left[1] - right[1]).map(([id]) => id)).toEqual([
      's00', 's00.1', 's11', 's12', 's12.1', 's12.2', 's13', 's14',
    ])
  })

  it('excludes the complete dragged branch when resolving its drop row', () => {
    const lanes = [{ id: 'lane', timeline_id: 't', label: 'Lane', sort_order: 0, collapsed: false, base_height: 56 }]
    const schedules = [
      { id: 's11', timeline_id: 't', task_id: 's11', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 's13', timeline_id: 't', task_id: 's13', parent_id: null, sibling_order: 1, lane_id: 'lane', stack_index: 1, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 's12', timeline_id: 't', task_id: 's12', parent_id: null, sibling_order: 2, lane_id: 'lane', stack_index: 2, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 's12.1', timeline_id: 't', task_id: 's12.1', parent_id: 's12', sibling_order: 0, lane_id: 'lane', stack_index: 3, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
      { id: 's12.2', timeline_id: 't', task_id: 's12.2', parent_id: 's12', sibling_order: 1, lane_id: 'lane', stack_index: 4, start_date: '2026-01-01', finish_date: '2026-01-02', revision: 0 },
    ]

    expect(timelineDropPlacement(lanes, schedules, 's12', 129, 19, 'lane')).toEqual({ laneId: 'lane', stackIndex: 1 })
  })
})
