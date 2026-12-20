import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DialogProvider } from '../dialogs/DialogProvider'
import type { BoardSnapshot, ProjectUser, Timeline } from '../types'
import { TimelineContainerHeader } from './TimelineContainerHeader'

const timeline: Timeline = {
  id: 'timeline', project_id: 'project', name: 'Stakeholder plan', range_start: '2026-08-01', range_end: '2026-10-31', display_config: {}, revision: 0,
}

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], timelineDependencies: [], assignments: [],
  timelines: [timeline], lanes: [], tasks: [], timelineTasks: [],
}

afterEach(cleanup)

describe('TimelineContainerHeader', () => {
  it('uses one hierarchy control for lane summaries and task levels', () => {
    const nestedSnapshot: BoardSnapshot = {
      ...snapshot,
      lanes: [
        { id: 'root-lane', timeline_id: timeline.id, parent_id: null, label: 'Data migration', sort_order: 0, sibling_order: 0, collapsed: false, base_height: 56 },
        { id: 'child-lane', timeline_id: timeline.id, parent_id: 'root-lane', label: 'Extract', sort_order: 1024, sibling_order: 0, collapsed: false, base_height: 56 },
      ],
    }
    render(<TimelineContainerHeader snapshot={nestedSnapshot} timeline={timeline} hierarchyFilter="level:-1" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} />)
    expect(screen.getByLabelText('Timeline hierarchy')).toHaveValue('level:-1')
    expect(screen.getByRole('option', { name: 'Level -1 · Root lanes' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Level -2 · Nested lanes' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Root level · Root tasks' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Timeline lanes')).not.toBeInTheDocument()
  })

  it('filters from assigned project users and offers shared outline/date sorting', async () => {
    const projectUsers: ProjectUser[] = [
      { id: null, user_id: 'user-1', email: 'owner@example.com', display_name: 'Project Owner', role: 'owner' },
      { id: 'membership-2', user_id: 'user-2', email: 'viewer@example.com', display_name: 'Unused Viewer', role: 'viewer' },
    ]
    const assignedSnapshot: BoardSnapshot = {
      ...snapshot,
      tasks: [{ id: 'task-1', project_id: 'project', title: 'Plan', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
      timelineTasks: [{ id: 'item-1', timeline_id: timeline.id, task_id: 'task-1', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-02', revision: 0 }],
      assignments: [{ id: 'assignment-1', task_id: 'task-1', user_id: 'user-1', subject_key: 'user-1', subject_label: 'Project Owner', responsibility: 'consulted' }],
    }
    const onUserFilter = vi.fn(async () => undefined)
    const onSortMode = vi.fn(async () => undefined)
    render(<TimelineContainerHeader snapshot={assignedSnapshot} timeline={timeline} hierarchyFilter="all" projectUsers={projectUsers} userFilterIds={[]} sortMode="outline" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onHierarchyFilter={async () => undefined} onUserFilter={onUserFilter} onSortMode={onSortMode} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} />)

    fireEvent.click(screen.getByLabelText('Filter timeline by people'))
    expect(screen.getByRole('checkbox', { name: /Project Owner/ })).toBeVisible()
    expect(screen.queryByText('Unused Viewer')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: /Project Owner/ }))
    await waitFor(() => expect(onUserFilter).toHaveBeenCalledWith(['user-1']))

    fireEvent.change(screen.getByLabelText('Timeline sort order'), { target: { value: 'start_desc' } })
    await waitFor(() => expect(onSortMode).toHaveBeenCalledWith('start_desc'))
  })

  it('uses the combined-view apply flow for personal and shared grid settings', async () => {
    const onGridFrequency = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineContainerHeader
      snapshot={snapshot}
      timeline={timeline}
      hierarchyFilter="all"
      gridFrequency="auto"
      effectiveGridFrequency="weekly"
      hasPersonalRange={false}
      canEditSharedRange
      onHierarchyFilter={async () => undefined}
      onGridFrequency={onGridFrequency}
      onVisibleRange={async () => undefined}
      onResetPersonalRange={async () => undefined}
      onMaximiseView={() => undefined}
    /></DialogProvider>)

    const frequency = screen.getByLabelText('Timeline grid')
    const gridControl = frequency.closest('details')!
    fireEvent.click(gridControl.querySelector('summary')!)
    expect(frequency).toHaveValue('auto')
    fireEvent.change(frequency, { target: { value: 'monthly' } })
    expect(onGridFrequency).not.toHaveBeenCalled()
    fireEvent.click(gridControl.querySelector('footer button:last-child')!)
    await waitFor(() => expect(onGridFrequency).toHaveBeenCalledWith('monthly', 'personal'))

    fireEvent.click(gridControl.querySelector('summary')!)
    fireEvent.change(screen.getByLabelText('Timeline grid'), { target: { value: 'weekly' } })
    fireEvent.click(gridControl.querySelector('input[type="checkbox"]')!)
    fireEvent.click(gridControl.querySelector('footer button:last-child')!)
    await waitFor(() => expect(onGridFrequency).toHaveBeenLastCalledWith('weekly', 'project'))
  })

  it('offers Use shared setting for personal hierarchy overrides', async () => {
    const onResetDisplayPreference = vi.fn(async () => undefined)
    render(<TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="level:1" sharedHierarchyFilter="all" personalOverrides={{ hierarchy: true, grid: false }} gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onResetDisplayPreference={onResetDisplayPreference} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} />)
    const hierarchyControl = screen.getByLabelText('Timeline hierarchy').closest('details')!
    fireEvent.click(hierarchyControl.querySelector('summary')!)
    expect(screen.queryByRole('checkbox', { name: 'Set for everyone' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use shared setting' }))
    await waitFor(() => expect(onResetDisplayPreference).toHaveBeenCalledWith('hierarchy'))
  })

  it('defaults date changes to Only me and explains why viewers cannot change the shared range', async () => {
    const onCanvasPointerDown = vi.fn()
    render(<div onPointerDown={onCanvasPointerDown}><TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="all" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} /></div>)
    fireEvent.click(screen.getByLabelText('Timeline date range'))
    const dialog = await screen.findByRole('dialog', { name: 'Timeline date range' })
    expect(dialog.parentElement?.parentElement).toBe(document.body)
    expect(screen.getByLabelText('Start date')).toHaveValue('2026-08-01')
    expect(screen.getByLabelText('Finish date')).toHaveValue('2026-10-31')
    expect(screen.getByRole('button', { name: 'Apply for me' })).toBeVisible()
    fireEvent.pointerDown(screen.getByLabelText('Start date'))
    expect(onCanvasPointerDown).not.toHaveBeenCalled()
    expect(await screen.findByLabelText(/Only me/)).toBeChecked()
    expect(screen.getByLabelText(/All project users/)).toBeDisabled()
    expect(screen.getByText(/Requires a Project Editor/)).toBeInTheDocument()
  })

  it('offers an icon-only maximise action with an immediate tooltip label', () => {
    const onMaximiseView = vi.fn()
    render(<TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="all" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={onMaximiseView} />)
    const button = screen.getByRole('button', { name: 'Maximise timeline and table' })
    expect(button).toHaveAttribute('data-tooltip', 'Maximise timeline and table')
    expect(button).toHaveTextContent('')
    fireEvent.click(button)
    expect(onMaximiseView).toHaveBeenCalledOnce()
  })

  it('renames the timeline inline on double click and cancels with Escape', async () => {
    const onRename = vi.fn(async () => true)
    const onCanvasPointerDown = vi.fn()
    render(<div onPointerDown={onCanvasPointerDown}><TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="all" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} canRename onRename={onRename} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} /></div>)
    fireEvent.doubleClick(screen.getByTitle('Double-click to rename timeline'))
    const input = screen.getByLabelText('Timeline title')
    fireEvent.pointerDown(input)
    expect(onCanvasPointerDown).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: 'Programme delivery' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(onRename).toHaveBeenCalledWith('Programme delivery'))

    fireEvent.doubleClick(screen.getByTitle('Double-click to rename timeline'))
    const cancelled = screen.getByLabelText('Timeline title')
    fireEvent.change(cancelled, { target: { value: 'Do not save' } })
    fireEvent.keyDown(cancelled, { key: 'Escape' })
    expect(onRename).toHaveBeenCalledOnce()

    fireEvent.doubleClick(screen.getByTitle('Double-click to rename timeline'))
    const empty = screen.getByLabelText('Timeline title')
    fireEvent.change(empty, { target: { value: '   ' } })
    fireEvent.blur(empty)
    expect(onRename).toHaveBeenCalledOnce()
    expect(screen.getByText('Programme delivery')).toBeInTheDocument()
  })

  it('keeps read-only titles static and restores the prior title after a failed blur save', async () => {
    const onRename = vi.fn(async () => { throw new Error('Network unavailable') })
    const { rerender } = render(<TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="all" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} onRename={onRename} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} />)
    expect(screen.queryByTitle('Double-click to rename timeline')).not.toBeInTheDocument()
    rerender(<TimelineContainerHeader snapshot={snapshot} timeline={timeline} hierarchyFilter="all" gridFrequency="auto" effectiveGridFrequency="weekly" hasPersonalRange={false} canEditSharedRange={false} canRename onRename={onRename} onHierarchyFilter={async () => undefined} onGridFrequency={async () => undefined} onVisibleRange={async () => undefined} onResetPersonalRange={async () => undefined} onMaximiseView={() => undefined} />)
    fireEvent.doubleClick(screen.getByTitle('Double-click to rename timeline'))
    const input = screen.getByLabelText('Timeline title')
    fireEvent.change(input, { target: { value: 'Rejected title' } })
    fireEvent.blur(input)
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Rename failed'))
    expect(screen.getByText('Stakeholder plan')).toBeInTheDocument()
  })
})
