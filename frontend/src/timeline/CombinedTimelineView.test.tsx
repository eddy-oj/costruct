import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardSnapshot, CanvasNode } from '../types'
import { CombinedTimelineBody, CombinedTimelineHeader, combinedTimelineIds } from './CombinedTimelineView'

afterEach(cleanup)

const node: CanvasNode = {
  id: 'combined', board_id: 'board', node_type: 'combinedTimelineView', x: 0, y: 0, width: 960, height: 480,
  style: {}, label: { text: 'Programme view' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { combinedTimelineIds: ['timeline-a', 'timeline-b', 'timeline-a'], grouping: 'source', collapsedTimelineIds: [] }, sort_order: 0, revision: 0,
}

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [], lanes: [],
  timelines: [
    { id: 'timeline-a', project_id: 'project', name: 'Governance', range_start: null, range_end: null, display_config: {}, revision: 0 },
    { id: 'timeline-b', project_id: 'project', name: 'Delivery', range_start: null, range_end: null, display_config: {}, revision: 0 },
  ],
  tasks: [
    { id: 'task-a', project_id: 'project', title: 'Mobilise', description: '', status: 'in_progress', progress: 50, is_milestone: false, metadata_values: {} },
    { id: 'task-b', project_id: 'project', title: 'Launch', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
  ],
  timelineTasks: [
    { id: 'item-a', timeline_id: 'timeline-a', task_id: 'task-a', parent_id: null, sibling_order: 0, lane_id: 'lane-a', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-05', revision: 0 },
    { id: 'item-b', timeline_id: 'timeline-b', task_id: 'task-b', parent_id: null, sibling_order: 0, lane_id: 'lane-b', stack_index: 0, start_date: '2026-08-04', finish_date: '2026-08-09', revision: 0 },
  ],
}

describe('CombinedTimelineView', () => {
  it('deduplicates its live source references and switches grouping without changing source data', () => {
    const onGroupingChange = vi.fn()
    expect(combinedTimelineIds(node)).toEqual(['timeline-a', 'timeline-b'])
    render(<CombinedTimelineHeader node={node} snapshot={snapshot} onGroupingChange={onGroupingChange} />)
    expect(screen.getByText('2 activities · 2 timelines')).toBeInTheDocument()
    expect(screen.getByText(/Live presentation/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Combined timeline grouping'), { target: { value: 'none' } })
    expect(onGroupingChange).toHaveBeenCalledWith('none')
  })

  it('keeps source lanes collapsible and opens the originating schedule from a task bar', () => {
    const onToggleTimeline = vi.fn()
    const onOpenTask = vi.fn()
    render(<CombinedTimelineBody node={node} snapshot={snapshot} onToggleTimeline={onToggleTimeline} onOpenTask={onOpenTask} />)
    fireEvent.click(screen.getByRole('button', { name: /Governance/ }))
    expect(onToggleTimeline).toHaveBeenCalledWith('timeline-a')
    fireEvent.click(screen.getByTitle('Launch · 2026-08-04 to 2026-08-09 · Delivery'))
    expect(onOpenTask).toHaveBeenCalledWith(snapshot.timelines[1], snapshot.timelineTasks[1], expect.objectContaining({
      view: null, sourceItem: snapshot.timelineTasks[1], displayItem: snapshot.timelineTasks[1],
    }))
  })

  it('offers a guarded schedule change after directly dragging an activity bar', () => {
    const onScheduleChange = vi.fn()
    window.PointerEvent = MouseEvent as typeof PointerEvent
    render(<CombinedTimelineBody node={node} snapshot={snapshot} onToggleTimeline={() => undefined} onOpenTask={() => undefined} onScheduleChange={onScheduleChange} />)
    const bar = screen.getByTitle('Launch · 2026-08-04 to 2026-08-09 · Delivery')
    vi.spyOn(bar.parentElement!, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 0, left: 0, top: 0, right: 900, bottom: 38, width: 900, height: 38, toJSON: () => ({}),
    })
    fireEvent.pointerDown(bar, { button: 0, pointerId: 7, clientX: 100 })
    fireEvent.pointerMove(bar, { pointerId: 7, clientX: 200 })
    fireEvent.pointerUp(bar, { pointerId: 7, clientX: 200 })
    expect(onScheduleChange).toHaveBeenCalledWith(
      snapshot.timelines[1], snapshot.timelineTasks[1], expect.objectContaining({ displayItem: snapshot.timelineTasks[1] }),
      { startDate: '2026-08-05', finishDate: '2026-08-10' },
    )
  })

  it('shows source labels and keeps task editing available in the unified view', () => {
    const onOpenTask = vi.fn()
    render(<CombinedTimelineBody node={{ ...node, payload: { ...node.payload, grouping: 'none' } }} snapshot={snapshot} onToggleTimeline={() => undefined} onOpenTask={onOpenTask} />)
    expect(screen.getByText('All activities')).toBeInTheDocument()
    expect(screen.getAllByText(/Delivery/).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByTitle('Launch · Delivery'))
    expect(onOpenTask).toHaveBeenCalledWith(snapshot.timelines[1], snapshot.timelineTasks[1], expect.objectContaining({ sourceItem: snapshot.timelineTasks[1] }))
  })

  it('renders copied activities with durable source provenance', () => {
    const copiedSnapshot: BoardSnapshot = {
      ...snapshot,
      timelines: [...snapshot.timelines, { id: 'working', project_id: 'project', name: 'PMO copy', range_start: null, range_end: null, display_config: {}, revision: 0 }],
      tasks: [...snapshot.tasks, { ...snapshot.tasks[0], id: 'copy-task', title: 'PMO Mobilise' }],
      timelineTasks: [...snapshot.timelineTasks, { ...snapshot.timelineTasks[0], id: 'copy-item', task_id: 'copy-task', timeline_id: 'working' }],
      combinedTimelineViews: [{ id: 'view', project_id: 'project', board_id: 'board', canvas_node_id: 'combined', name: 'Programme view', mode: 'copy', working_timeline_id: 'working', revision: 2 }],
      combinedTimelineSources: [{ id: 'source', view_id: 'view', timeline_id: 'timeline-a', timeline_name: 'Governance', sort_order: 0 }],
      combinedTimelineActivityLinks: [{ id: 'link', view_id: 'view', source_timeline_id: 'timeline-a', source_timeline_task_id: 'item-a', copy_timeline_task_id: 'copy-item', source_timeline_name: 'Governance', source_lane_label: 'Planning', source_task_revision: 0 }],
    }
    const copiedNode = { ...node, payload: { ...node.payload, combinedViewId: 'view', mode: 'copy' } }
    render(<CombinedTimelineHeader node={copiedNode} snapshot={copiedSnapshot} onGroupingChange={() => undefined} />)
    expect(screen.getByText(/PMO working copy/)).toBeInTheDocument()
    cleanup()
    render(<CombinedTimelineBody node={copiedNode} snapshot={copiedSnapshot} onToggleTimeline={() => undefined} onOpenTask={() => undefined} />)
    expect(screen.getAllByText('PMO Mobilise').length).toBeGreaterThan(0)
    expect(screen.getByText('Planning')).toBeInTheDocument()
  })


  it('filters cumulative hierarchy levels and renders a clipped date grid', () => {
    const nestedSnapshot: BoardSnapshot = {
      ...snapshot,
      tasks: [...snapshot.tasks, { ...snapshot.tasks[0], id: 'task-child', title: 'Nested work' }],
      timelineTasks: [...snapshot.timelineTasks, {
        ...snapshot.timelineTasks[0], id: 'item-child', task_id: 'task-child', parent_id: 'item-a',
        start_date: '2026-08-02', finish_date: '2026-08-08',
      }],
    }
    const preference = {
      viewId: 'view', hierarchyFilter: 'level:1' as const, gridFrequency: 'daily' as const,
      visibleRangeStart: '2026-08-03', visibleRangeEnd: '2026-08-06',
      sharedHierarchyFilter: 'level:1' as const, sharedGridFrequency: 'auto' as const,
      sharedRangeStart: null, sharedRangeEnd: null,
      personalOverrides: { hierarchy: true, grid: true, dateRange: true }, revision: 1,
    }
    render(<CombinedTimelineBody node={node} snapshot={nestedSnapshot} preference={preference} onToggleTimeline={() => undefined} onOpenTask={() => undefined} />)
    expect(screen.queryByText('Nested work')).not.toBeInTheDocument()
    expect(document.querySelectorAll('.combined-timeline-grid-line').length).toBeGreaterThan(0)
    const clipped = screen.getByTitle('Mobilise · 2026-08-01 to 2026-08-05 · Governance')
    expect(clipped.style.getPropertyValue('--combined-bar-left')).toBe('0%')

    cleanup()
    render(<CombinedTimelineBody node={node} snapshot={nestedSnapshot} preference={{ ...preference, hierarchyFilter: 'level:2' }} onToggleTimeline={() => undefined} onOpenTask={() => undefined} />)
    expect(screen.getAllByText('Nested work').length).toBeGreaterThan(0)

    cleanup()
    const overrideSnapshot: BoardSnapshot = {
      ...nestedSnapshot,
      timelines: [...nestedSnapshot.timelines, { id: 'working', project_id: 'project', name: 'Overrides', range_start: null, range_end: null, display_config: {}, revision: 0 }],
      tasks: [...nestedSnapshot.tasks, { ...nestedSnapshot.tasks[0], id: 'override-task', title: 'Nested override' }],
      timelineTasks: [...nestedSnapshot.timelineTasks, { ...nestedSnapshot.timelineTasks[0], id: 'override-item', task_id: 'override-task', timeline_id: 'working', parent_id: null }],
      combinedTimelineViews: [{ id: 'view', project_id: 'project', board_id: 'board', canvas_node_id: 'combined', name: 'Programme view', mode: 'live', working_timeline_id: 'working', hierarchy_filter: 'level:1', grid_frequency: 'auto', range_start: null, range_end: null, revision: 1 }],
      combinedTimelineSources: [{ id: 'source', view_id: 'view', timeline_id: 'timeline-a', timeline_name: 'Governance', sort_order: 0 }],
      combinedTimelineActivityLinks: [{ id: 'link', view_id: 'view', source_timeline_id: 'timeline-a', source_timeline_task_id: 'item-child', copy_timeline_task_id: 'override-item', source_timeline_name: 'Governance', source_lane_label: 'Work', source_task_revision: 0 }],
    }
    render(<CombinedTimelineBody node={{ ...node, payload: { ...node.payload, combinedViewId: 'view' } }} snapshot={overrideSnapshot} preference={preference} onToggleTimeline={() => undefined} onOpenTask={() => undefined} />)
    expect(screen.queryByText('Nested override')).not.toBeInTheDocument()
  })

  it('applies hierarchy settings personally or for everyone from the header popover', async () => {
    const controlledNode = { ...node, payload: { ...node.payload, combinedViewId: 'view' } }
    const controlledSnapshot: BoardSnapshot = {
      ...snapshot,
      tasks: [...snapshot.tasks, { ...snapshot.tasks[0], id: 'task-child', title: 'Nested work' }],
      timelineTasks: [...snapshot.timelineTasks, { ...snapshot.timelineTasks[0], id: 'item-child', task_id: 'task-child', parent_id: 'item-a' }],
      combinedTimelineViews: [{
        id: 'view', project_id: 'project', board_id: 'board', canvas_node_id: 'combined', name: 'Programme view',
        mode: 'live', working_timeline_id: null, hierarchy_filter: 'level:1', grid_frequency: 'auto',
        range_start: null, range_end: null, revision: 1,
      }],
      combinedTimelineSources: [
        { id: 'source-a', view_id: 'view', timeline_id: 'timeline-a', timeline_name: 'Governance', sort_order: 0 },
        { id: 'source-b', view_id: 'view', timeline_id: 'timeline-b', timeline_name: 'Delivery', sort_order: 1 },
      ],
    }
    const onHierarchyChange = vi.fn(async () => undefined)
    render(<CombinedTimelineHeader
      node={controlledNode} snapshot={controlledSnapshot} onGroupingChange={() => undefined}
      preference={{
        viewId: 'view', hierarchyFilter: 'level:1', gridFrequency: 'auto', visibleRangeStart: null, visibleRangeEnd: null,
        sharedHierarchyFilter: 'level:1', sharedGridFrequency: 'auto', sharedRangeStart: null, sharedRangeEnd: null,
        personalOverrides: { hierarchy: false, grid: false, dateRange: false }, revision: 1,
      }}
      canEditSharedSettings onHierarchyChange={onHierarchyChange}
      onGridFrequencyChange={async () => undefined} onVisibleRangeChange={async () => undefined} onResetPreference={async () => undefined}
    />)
    const hierarchy = document.querySelector<HTMLDetailsElement>('.combined-timeline-setting')!
    fireEvent.click(hierarchy.querySelector('summary')!)
    expect(screen.getByRole('option', { name: 'Levels 1–2' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Combined timeline hierarchy'), { target: { value: 'all' } })
    fireEvent.click(hierarchy.querySelector<HTMLInputElement>('input[type="checkbox"]')!)
    fireEvent.click(hierarchy.querySelector<HTMLButtonElement>('button')!)
    await vi.waitFor(() => expect(onHierarchyChange).toHaveBeenCalledWith('all', 'project'))
  })

})
