import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardSnapshot } from '../types'
import { DependencyEditor } from './DependencyEditor'

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [],
  timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 0 }],
  lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 }],
  tasks: [
    { id: 'task-a', project_id: 'project', title: 'Confirm scope', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
    { id: 'task-b', project_id: 'project', title: 'Build experience', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
    { id: 'task-c', project_id: 'project', title: 'Launch', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
  ],
  timelineTasks: [
    { id: 'item-a', timeline_id: 'timeline', task_id: 'task-a', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-02', revision: 0 },
    { id: 'item-b', timeline_id: 'timeline', task_id: 'task-b', parent_id: null, sibling_order: 1, lane_id: 'lane', stack_index: 0, start_date: '2026-08-03', finish_date: '2026-08-04', revision: 0 },
    { id: 'item-c', timeline_id: 'timeline', task_id: 'task-c', parent_id: null, sibling_order: 2, lane_id: 'lane', stack_index: 0, start_date: '2026-08-05', finish_date: '2026-08-06', revision: 0 },
  ],
}

afterEach(cleanup)

describe('DependencyEditor', () => {
  it('lists predecessors before progressively revealing the add workflow', () => {
    const onAdd = vi.fn(async () => undefined)
    const withDependency = {
      ...snapshot,
      timelineDependencies: [{ id: 'dependency', timeline_id: 'timeline', predecessor_id: 'item-b', successor_id: 'item-c', dependency_type: 'finish_to_start' as const, lag_days: 0 }],
    }
    render(<DependencyEditor snapshot={withDependency} timelineId="timeline" targetId="item-c" onAdd={onAdd} onRemove={vi.fn(async () => undefined)} onClose={() => undefined} />)
    expect(screen.getByText('2 · Build experience')).toBeVisible()
    expect(screen.getByRole('button', { name: /Add predecessor/ })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('searchbox', { name: 'Search activities' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Add predecessor/ }))
    expect(screen.getByText('Search below or click an activity directly on the timeline.')).toBeVisible()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search activities' }), { target: { value: 'confirm' } })
    expect(screen.getByRole('button', { name: '1 Confirm scope ＋ Add' })).toBeVisible()
    expect(screen.queryByRole('button', { name: /Build experience.*Add/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '1 Confirm scope ＋ Add' }))
    expect(onAdd).toHaveBeenCalledWith('item-a', 'item-c')
  })

  it('shows a compact empty state until add is requested', () => {
    render(<DependencyEditor snapshot={snapshot} timelineId="timeline" targetId="item-c" onAdd={vi.fn(async () => undefined)} onRemove={vi.fn(async () => undefined)} onClose={() => undefined} />)
    expect(screen.getByText('No predecessors have been added yet.')).toBeVisible()
    expect(screen.queryByLabelText('Dependency search results')).not.toBeInTheDocument()
  })
})
