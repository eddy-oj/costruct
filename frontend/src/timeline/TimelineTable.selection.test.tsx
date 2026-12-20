import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DialogProvider } from '../dialogs/DialogProvider'
import type { BoardSnapshot } from '../types'
import { TimelineTable } from './TimelineTable'

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [],
  timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 0 }],
  lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 }],
  tasks: [
    { id: 'task-parent', project_id: 'project', title: 'Parent', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
    { id: 'task-child', project_id: 'project', title: 'Selected child', description: '', status: 'in_progress', progress: 20, is_milestone: false, metadata_values: {} },
  ],
  timelineTasks: [
    { id: 'item-parent', timeline_id: 'timeline', task_id: 'task-parent', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-10', revision: 0 },
    { id: 'item-child', timeline_id: 'timeline', task_id: 'task-child', parent_id: 'item-parent', sibling_order: 0, lane_id: 'lane', stack_index: 1, start_date: '2026-08-03', finish_date: '2026-08-05', revision: 0 },
  ],
}

afterEach(cleanup)

describe('TimelineTable selection', () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn()
  })

  it('reveals and marks the selected canvas activity even when the hierarchy is filtered to roots', () => {
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={snapshot.timelines[0]}
      onTaskPatch={vi.fn(async () => undefined)}
      onSchedulePatch={vi.fn(async () => undefined)}
      onCreateTask={vi.fn(async () => undefined)}
      onAddLane={vi.fn(async () => undefined)}
      onLanePatch={vi.fn(async () => undefined)}
      onWbsMove={vi.fn(async () => undefined)}
      onWbsReparent={vi.fn(async () => undefined)}
      projectUsers={[]}
      onAssignment={vi.fn(async () => undefined)}
      onManageDependencies={vi.fn()}
      onAddMetadata={vi.fn(async () => undefined)}
      hierarchyFilter="level:1"
      expandedBranches={[]}
      onExpandedChange={vi.fn(async () => undefined)}
      selectedItemId="item-child"
      onSelectItem={vi.fn()}
    /></DialogProvider>)

    const selectedRow = screen.getByLabelText('Activity 1.1').closest('tr')
    expect(selectedRow).toHaveAttribute('data-timeline-item-id', 'item-child')
    expect(selectedRow).toHaveAttribute('aria-selected', 'true')
    expect(selectedRow).toHaveClass('selected-row')
  })

  it('marks every selected row and reports modifier clicks as additive selection', () => {
    const onSelectItem = vi.fn()
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={snapshot.timelines[0]}
      onTaskPatch={vi.fn(async () => undefined)}
      onSchedulePatch={vi.fn(async () => undefined)}
      onCreateTask={vi.fn(async () => undefined)}
      onAddLane={vi.fn(async () => undefined)}
      onLanePatch={vi.fn(async () => undefined)}
      onWbsMove={vi.fn(async () => undefined)}
      onWbsBulkMove={vi.fn(async () => undefined)}
      onWbsReparent={vi.fn(async () => undefined)}
      projectUsers={[]}
      onAssignment={vi.fn(async () => undefined)}
      onManageDependencies={vi.fn()}
      onAddMetadata={vi.fn(async () => undefined)}
      hierarchyFilter="all"
      expandedBranches={['item-parent']}
      onExpandedChange={vi.fn(async () => undefined)}
      selectedItemId="item-child"
      selectedItemIds={['item-parent', 'item-child']}
      onSelectItem={onSelectItem}
    /></DialogProvider>)

    const parentRow = screen.getByLabelText('Activity 1').closest('tr')!
    const childRow = screen.getByLabelText('Activity 1.1').closest('tr')!
    expect(parentRow).toHaveAttribute('aria-selected', 'true')
    expect(childRow).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(parentRow, { ctrlKey: true })
    fireEvent.click(childRow)
    expect(onSelectItem).toHaveBeenNthCalledWith(1, 'item-parent', true)
    expect(onSelectItem).toHaveBeenNthCalledWith(2, 'item-child', false)
  })
})
