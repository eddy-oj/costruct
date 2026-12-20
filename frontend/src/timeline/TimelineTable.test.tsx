import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DialogProvider } from '../dialogs/DialogProvider'
import type { BoardSnapshot, ProjectUser, Timeline } from '../types'
import { TimelineTable } from './TimelineTable'

const timeline: Timeline = {
  id: 'timeline-1', project_id: 'project-1', name: 'Delivery', range_start: '2026-08-01', range_end: '2026-08-31', display_config: {}, revision: 0,
}

const snapshot: BoardSnapshot = {
  board: { id: 'board-1', project_id: 'project-1', name: 'Board', camera: {}, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], timelines: [timeline], timelineDependencies: [], assignments: [],
  lanes: [{ id: 'lane-1', timeline_id: timeline.id, label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 }],
  tasks: [{ id: 'task-1', project_id: 'project-1', title: 'Build', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
  timelineTasks: [{ id: 'item-1', timeline_id: timeline.id, task_id: 'task-1', parent_id: null, sibling_order: 0, lane_id: 'lane-1', stack_index: 0, start_date: '2026-08-03', finish_date: '2026-08-05', revision: 0 }],
}

const projectUsers: ProjectUser[] = [
  { id: null, user_id: 'user-1', email: 'owner@example.com', display_name: 'Project Owner', role: 'owner' },
  { id: 'membership-1', user_id: 'user-2', email: 'editor@example.com', display_name: 'Project Editor', role: 'editor' },
]

afterEach(cleanup)

const renderRowActions = (overrides: Partial<React.ComponentProps<typeof TimelineTable>> = {}) => render(<DialogProvider><TimelineTable
  snapshot={{ ...snapshot,
    tasks: [...snapshot.tasks, { ...snapshot.tasks[0], id: 'task-child', title: 'Child' }],
    timelineTasks: [...snapshot.timelineTasks, { ...snapshot.timelineTasks[0], id: 'item-child', task_id: 'task-child', parent_id: 'item-1' }],
  }} timeline={timeline} projectUsers={projectUsers}
  onAssignment={async () => undefined} onTaskPatch={async () => undefined} onSchedulePatch={async () => undefined}
  onCreateTask={async () => undefined} onAddLane={async () => undefined} onLanePatch={async () => undefined}
  onWbsMove={async () => undefined} onWbsReparent={async () => undefined} onManageDependencies={() => undefined}
  onAddMetadata={async () => undefined} hierarchyFilter="all" expandedBranches={['item-1']}
  onExpandedChange={async () => undefined} selectedItemId={null} onSelectItem={() => undefined} {...overrides}
/></DialogProvider>)

describe('TimelineTable', () => {
  it('deletes the right-clicked row, independent of selection, and closes the menu', () => {
    const onDeleteRow = vi.fn()
    renderRowActions({ onDeleteRow, selectedItemId: 'item-1' })
    fireEvent.contextMenu(screen.getByLabelText('Activity 1.1').closest('tr')!)
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete row' }))
    expect(onDeleteRow).toHaveBeenCalledExactlyOnceWith('item-child')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('keeps the row handle first and frozen, outside reordered data columns', () => {
    renderRowActions({ tablePreferences: { columnWidths: {}, frozenColumnCount: 1, columnOrder: ['activity', 'outline'] } })
    const handle = screen.getByRole('button', { name: 'Drag Build row' })
    const row = handle.closest('tr')!
    expect(row.firstElementChild).toBe(handle.closest('td'))
    expect(handle.closest('td')).toHaveClass('timeline-row-handle-cell')
    expect(row).toHaveAttribute('draggable', 'false')
    expect(handle).toHaveAttribute('draggable', 'true')
    expect(screen.getByLabelText('Activity 1').closest('td')!.style.getPropertyValue('--timeline-frozen-left')).toBe('32px')
  })

  it('drags from the handle and promotes a nested row above its parent', () => {
    const onWbsMove = vi.fn(async () => undefined)
    const onWbsReparent = vi.fn(async () => undefined)
    renderRowActions({ onWbsMove, onWbsReparent })
    const transfer = { effectAllowed: '', dropEffect: '', setData: vi.fn(), setDragImage: vi.fn() }
    fireEvent.dragStart(screen.getByRole('button', { name: 'Drag Child row' }), { dataTransfer: transfer })
    const parent = screen.getByLabelText('Activity 1').closest('tr')!
    vi.spyOn(parent, 'getBoundingClientRect').mockReturnValue({ top: 100, bottom: 132, height: 32 } as DOMRect)
    const dragEvent = (type: string) => {
      const event = new Event(type, { bubbles: true, cancelable: true })
      Object.defineProperties(event, { clientY: { value: 101 }, dataTransfer: { value: transfer } })
      return event
    }
    fireEvent(parent, dragEvent('dragover'))
    expect(screen.getByRole('status')).toHaveTextContent('Move to root level')
    fireEvent(parent, dragEvent('drop'))
    expect(onWbsMove).toHaveBeenCalledExactlyOnceWith('item-child', 'item-1', 'root_before')
    expect(onWbsReparent).not.toHaveBeenCalled()
  })

  it('supports keyboard movement through the handle and protects read-only rows', () => {
    const onWbsMove = vi.fn(async () => undefined)
    const onDeleteRow = vi.fn()
    const view = renderRowActions({ onWbsMove, onDeleteRow })
    fireEvent.keyDown(screen.getByRole('button', { name: 'Drag Child row' }), { key: 'ArrowUp', altKey: true })
    expect(onWbsMove).toHaveBeenCalledWith('item-child', 'item-1', 'root_before')
    view.unmount()
    renderRowActions({ canEdit: false, onDeleteRow })
    expect(screen.getByRole('button', { name: 'Drag Child row' })).toBeDisabled()
    fireEvent.contextMenu(screen.getByLabelText('Activity 1.1').closest('tr')!)
    expect(screen.queryByRole('menuitem', { name: 'Delete row' })).not.toBeInTheDocument()
  })

  it('manages lanes and shows lane actions from the table name', async () => {
    const twoLanes: BoardSnapshot = { ...snapshot, lanes: [...snapshot.lanes, { ...snapshot.lanes[0], id: 'lane-2', label: 'Review', sort_order: 1 }] }
    const onAddLane = vi.fn(async (_label: string) => undefined)
    const onLanePatch = vi.fn(async (_id: string, _patch: unknown) => undefined)
    const onLaneReorder = vi.fn(async (_lane: unknown, _target: unknown, _position: unknown) => undefined)
    const onRemoveLane = vi.fn(async (_lane: unknown) => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={twoLanes} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={onAddLane} onLanePatch={onLanePatch} onLaneReorder={onLaneReorder} onRemoveLane={onRemoveLane}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    fireEvent.contextMenu(screen.getByRole('button', { name: 'Delivery' }))
    const menu = screen.getByRole('menu', { name: 'Lane actions for Delivery' })
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Remove lane' }))
    expect(onRemoveLane).toHaveBeenCalledWith(twoLanes.lanes[0])

    fireEvent.click(screen.getByRole('button', { name: 'Edit Lanes' }))
    const modal = screen.getByRole('dialog', { name: 'Edit Lanes' })
    fireEvent.change(within(modal).getByLabelText('New lane label'), { target: { value: 'Testing' } })
    fireEvent.click(within(modal).getByRole('button', { name: 'Add lane' }))
    await waitFor(() => expect(onAddLane).toHaveBeenCalledWith('Testing'))
    fireEvent.click(within(modal).getByRole('button', { name: 'Edit lane label for Review' }))
    fireEvent.change(within(modal).getByLabelText('New label for Review'), { target: { value: 'Approval' } })
    fireEvent.click(within(modal).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onLanePatch).toHaveBeenCalledWith('lane-2', { label: 'Approval' }))
    fireEvent.click(within(modal).getByRole('button', { name: 'Remove lane Review' }))
    expect(onRemoveLane).toHaveBeenLastCalledWith(twoLanes.lanes[1])
    const reorderHandle = within(modal).getByRole('button', { name: /Reorder lane Review/ })
    await waitFor(() => expect(reorderHandle).toBeEnabled())
    fireEvent.keyDown(reorderHandle, { key: 'ArrowUp' })
    await waitFor(() => expect(onLaneReorder).toHaveBeenCalledWith(twoLanes.lanes[1], twoLanes.lanes[0], 'before'))
  })

  it('protects the last lane from removal in both table entry points', () => {
    render(<DialogProvider><TimelineTable
      snapshot={snapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined} onRemoveLane={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)
    fireEvent.contextMenu(screen.getByTitle('Edit lane label'))
    expect(screen.getByRole('menuitem', { name: 'Remove lane' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Edit Lanes' }))
    expect(screen.getByRole('button', { name: 'Remove lane Delivery' })).toBeDisabled()
  })

  it('shows matching assignees with ancestor context and disables structural dragging in a partial view', () => {
    const filteredSnapshot: BoardSnapshot = {
      ...snapshot,
      tasks: [
        { ...snapshot.tasks[0], id: 'task-parent', title: 'Programme' },
        { ...snapshot.tasks[0], id: 'task-child', title: 'Assigned delivery' },
        { ...snapshot.tasks[0], id: 'task-other', title: 'Other delivery' },
      ],
      timelineTasks: [
        { ...snapshot.timelineTasks[0], id: 'item-parent', task_id: 'task-parent' },
        { ...snapshot.timelineTasks[0], id: 'item-child', task_id: 'task-child', parent_id: 'item-parent', sibling_order: 0 },
        { ...snapshot.timelineTasks[0], id: 'item-other', task_id: 'task-other', parent_id: 'item-parent', sibling_order: 1 },
      ],
      assignments: [{ id: 'assignment-1', task_id: 'task-child', user_id: 'user-1', subject_key: 'user-1', subject_label: 'Project Owner', responsibility: 'responsible' }],
    }
    const { container } = render(<DialogProvider><TimelineTable
      snapshot={filteredSnapshot} timeline={timeline} projectUsers={projectUsers} userFilterIds={['user-1']} sortMode="outline"
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="level:1" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    expect(screen.getByDisplayValue('Programme')).toBeVisible()
    expect(screen.getByDisplayValue('Assigned delivery')).toBeVisible()
    expect(screen.queryByDisplayValue('Other delivery')).not.toBeInTheDocument()
    expect(container.querySelector('[data-timeline-item-id="item-parent"]')).toHaveAttribute('data-filter-context', 'true')
    expect(container.querySelector('[data-timeline-item-id="item-child"]')).toHaveAttribute('draggable', 'false')
    expect(screen.getByText('1 of 3 activities')).toBeVisible()
  })

  it('shows and edits activity notes from the fixed Notes column', async () => {
    const onTaskPatch = vi.fn(async () => undefined)
    const notesSnapshot: BoardSnapshot = { ...snapshot, tasks: [{ ...snapshot.tasks[0], description: 'Waiting for the security decision.' }] }
    render(<DialogProvider><TimelineTable
      snapshot={notesSnapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={onTaskPatch}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    expect(screen.getByRole('columnheader', { name: /Notes/ })).toBeVisible()
    const preview = screen.getByRole('button', { name: /Open notes for Build: Waiting for the security decision/ })
    expect(preview).toHaveTextContent('Waiting for the security decision.')
    expect(preview).toHaveAttribute('title', 'Waiting for the security decision.')
    fireEvent.click(preview)
    const textarea = screen.getByLabelText('Notes for Build')
    expect(textarea).toHaveValue('Waiting for the security decision.')
    fireEvent.change(textarea, { target: { value: 'Approval is scheduled for Friday.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save notes' }))
    await waitFor(() => expect(onTaskPatch).toHaveBeenCalledWith('task-1', { description: 'Approval is scheduled for Friday.' }))
  })

  it('requires and formats an isolated blocker line before marking an activity blocked', async () => {
    const onTaskPatch = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={onTaskPatch}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    fireEvent.change(screen.getByLabelText('Status for Build'), { target: { value: 'blocked' } })
    expect(onTaskPatch).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Blocker notes · Build' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Mark blocked' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter the blocker before saving this activity as blocked.')
    fireEvent.change(screen.getByLabelText('Blocker for Build'), { target: { value: 'Vendor access has not been approved.' } })
    fireEvent.change(screen.getByLabelText('Supporting notes for Build'), { target: { value: 'Owner: Procurement. Recovery: approve supplier access.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Mark blocked' }))
    await waitFor(() => expect(onTaskPatch).toHaveBeenCalledWith('task-1', {
      status: 'blocked',
      description: 'BLOCKED — Vendor access has not been approved.\n\nOwner: Procurement. Recovery: approve supplier access.',
    }))
  })

  it('cancels a blocked status change without patching and warns when a blocked reason is missing', () => {
    const onTaskPatch = vi.fn(async () => undefined)
    const blockedSnapshot: BoardSnapshot = { ...snapshot, tasks: [{ ...snapshot.tasks[0], status: 'blocked', description: '' }] }
    const { rerender } = render(<DialogProvider><TimelineTable
      snapshot={snapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={onTaskPatch}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    fireEvent.change(screen.getByLabelText('Status for Build'), { target: { value: 'blocked' } })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onTaskPatch).not.toHaveBeenCalled()

    rerender(<DialogProvider><TimelineTable
      snapshot={blockedSnapshot} timeline={timeline} canEdit={false} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={onTaskPatch}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)
    const warning = screen.getByRole('button', { name: /Reason missing for blocked activity Build/ })
    expect(warning).toHaveTextContent('BLOCKED — reason missing · Add')
    fireEvent.click(warning)
    expect(screen.getByRole('dialog', { name: 'Blocker notes · Build' })).toBeVisible()
    expect(screen.getByLabelText('Blocker for Build')).toHaveTextContent('BLOCKED — reason missing')
    expect(screen.getByLabelText('Supporting notes for Build')).toHaveTextContent('No supporting notes have been added.')
    expect(screen.queryByRole('button', { name: 'Save notes' })).not.toBeInTheDocument()
  })

  it('shows only the isolated blocker first line in a blocked timeline cell', () => {
    const blockedSnapshot: BoardSnapshot = {
      ...snapshot,
      tasks: [{ ...snapshot.tasks[0], status: 'blocked', description: 'BLOCKED — Azure cost approval is missing.\n\nOwner: programme sponsor. Do not incur spend.' }],
    }
    render(<DialogProvider><TimelineTable
      snapshot={blockedSnapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    const preview = screen.getByRole('button', { name: /Open notes for Build/ })
    expect(preview).toHaveTextContent('BLOCKED — Azure cost approval is missing.')
    expect(preview).not.toHaveTextContent('Owner: programme sponsor')
  })

  it('renders compact deliverable chips and saves edits from the structured editor', async () => {
    const onDeliverablesSave = vi.fn(async (_task: unknown, _deliverables: unknown[]) => undefined)
    const deliverableSnapshot: BoardSnapshot = {
      ...snapshot,
      taskDeliverables: [
        {
          id: 'deliverable-1', project_id: 'project-1', task_id: 'task-1', external_key: 'dossier',
          kind: 'project_document', title: 'Signed dossier', status: 'verified', sort_order: 0,
          project_document_id: 'document-1', board_id: null, bpmn_definition_id: null, project_version_id: null,
          repository: null, source_revision: null, repository_path: null, sha256: null, external_url: null,
          notes: 'Approved', created_by_id: 'user-1', updated_by_id: 'user-1', created_at: '', updated_at: '',
        },
        {
          id: 'deliverable-2', project_id: 'project-1', task_id: 'task-1', external_key: 'run',
          kind: 'ci_run', title: 'Release run', status: 'available', sort_order: 1,
          project_document_id: null, board_id: null, bpmn_definition_id: null, project_version_id: null,
          repository: null, source_revision: null, repository_path: null, sha256: null,
          external_url: 'https://ci.example.test/42', notes: null, created_by_id: 'user-1', updated_by_id: 'user-1', created_at: '', updated_at: '',
        },
        {
          id: 'deliverable-3', project_id: 'project-1', task_id: 'task-1', external_key: 'board',
          kind: 'board', title: 'Release board', status: 'planned', sort_order: 2,
          project_document_id: null, board_id: 'board-1', bpmn_definition_id: null, project_version_id: null,
          repository: null, source_revision: null, repository_path: null, sha256: null, external_url: null,
          notes: null, created_by_id: 'user-1', updated_by_id: 'user-1', created_at: '', updated_at: '',
        },
      ],
    }
    render(<DialogProvider><TimelineTable
      snapshot={deliverableSnapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onDeliverablesSave={onDeliverablesSave}
      deliverableResourceOptions={[
        { kind: 'project_document', id: 'document-1', label: 'Stage dossier', detail: 'Project document' },
        { kind: 'project_document', id: 'document-2', label: 'Approval record', detail: 'Document · Stage S11' },
        { kind: 'board', id: 'board-1', label: 'Programme roadmap', detail: 'Board · revision 12' },
      ]}
      onAddMetadata={async () => undefined} hierarchyFilter="all" expandedBranches={[]}
      onExpandedChange={async () => undefined} selectedItemId={null} onSelectItem={() => undefined}
    /></DialogProvider>)

    expect(screen.getByRole('button', { name: /Open Signed dossier; Project document; status verified/ })).toBeVisible()
    expect(screen.getByRole('button', { name: /Open Release run; CI run; status available/ })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Edit all 3 deliverables for Build' })).toHaveTextContent('+1 more')
    fireEvent.click(screen.getByRole('button', { name: 'Edit deliverables for Build' }))
    expect(screen.getByRole('dialog', { name: 'Deliverables · Build' })).toBeVisible()
    expect(screen.getByLabelText('Costruct resource for deliverable 1')).toHaveDisplayValue('Stage dossier · Project document')
    expect(screen.getByLabelText('Costruct resource for deliverable 3')).toHaveDisplayValue('Programme roadmap · Board · revision 12')
    fireEvent.click(screen.getByRole('button', { name: '＋ Add deliverable' }))
    expect(screen.getByLabelText('Title for deliverable 4')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Remove deliverable 4' }))
    expect(screen.queryByLabelText('Title for deliverable 4')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Title for deliverable 1'), { target: { value: 'Approved dossier' } })
    fireEvent.change(screen.getByLabelText('Costruct resource for deliverable 1'), { target: { value: 'document-2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save deliverables' }))
    await waitFor(() => expect(onDeliverablesSave).toHaveBeenCalledOnce())
    expect(onDeliverablesSave.mock.calls[0][1][0]).toMatchObject({
      external_key: 'dossier', title: 'Approved dossier', project_document_id: 'document-2', sort_order: 0,
    })
  })

  it('loads named project resources only when the deliverables editor opens', () => {
    const onLoadDeliverableResources = vi.fn()
    render(<DialogProvider><TimelineTable
      snapshot={snapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={async () => undefined}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId={null} onSelectItem={() => undefined}
      deliverableResourcesLoading onLoadDeliverableResources={onLoadDeliverableResources}
    /></DialogProvider>)

    expect(onLoadDeliverableResources).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Add deliverable for Build' }))
    expect(onLoadDeliverableResources).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Save deliverables' })).toBeDisabled()
  })

  it('creates from table background and row context menus and dismisses them consistently', () => {
    const onCreateTask = vi.fn()
    render(<DialogProvider><TimelineTable
      snapshot={snapshot} timeline={timeline} projectUsers={projectUsers}
      onAssignment={async () => undefined} onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined} onCreateTask={onCreateTask}
      onAddLane={async () => undefined} onLanePatch={async () => undefined}
      onWbsMove={async () => undefined} onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined} onAddMetadata={async () => undefined}
      hierarchyFilter="all" expandedBranches={[]} onExpandedChange={async () => undefined}
      selectedItemId="item-1" onSelectItem={() => undefined}
    /></DialogProvider>)

    const table = screen.getByRole('region', { name: 'Timeline work breakdown table' })
    fireEvent.contextMenu(table, { clientX: 40, clientY: 60 })
    let menu = screen.getByRole('menu', { name: 'Timeline task creation' })
    expect(within(menu).getAllByRole('menuitem').map((button) => button.textContent)).toEqual(['Add new task'])
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Add new task' }))
    expect(onCreateTask).toHaveBeenCalledWith({ anchorTimelineTaskId: 'item-1', position: 'after', origin: 'table' })

    const row = screen.getByLabelText('Activity 1').closest('tr')!
    fireEvent.contextMenu(row, { clientX: 80, clientY: 100 })
    menu = screen.getByRole('menu', { name: 'Timeline task creation' })
    expect(within(menu).getAllByRole('menuitem').map((button) => button.textContent)).toEqual(['Add new task above', 'Add new task below'])
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Add new task above' }))
    expect(onCreateTask).toHaveBeenLastCalledWith({ anchorTimelineTaskId: 'item-1', position: 'before', origin: 'table' })

    fireEvent.contextMenu(row)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu', { name: 'Timeline task creation' })).not.toBeInTheDocument()
    fireEvent.contextMenu(row)
    fireEvent.scroll(table.querySelector('.timeline-table__scroll')!)
    expect(screen.queryByRole('menu', { name: 'Timeline task creation' })).not.toBeInTheDocument()
    fireEvent.contextMenu(row)
    fireEvent.resize(window)
    expect(screen.queryByRole('menu', { name: 'Timeline task creation' })).not.toBeInTheDocument()
    fireEvent.contextMenu(row)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('menu', { name: 'Timeline task creation' })).not.toBeInTheDocument()
  })

  it('keeps personal view and export controls available while project content is read-only', () => {
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      canEdit={false}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
    /></DialogProvider>)

    expect(screen.queryByRole('button', { name: /New task/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit Lanes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Import XLSX' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export XLSX' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Maximise timeline and table' })).toBeEnabled()
    expect(screen.getByLabelText('Activity 1')).toBeDisabled()
    expect(screen.getByLabelText('Type for Build')).toBeDisabled()
    expect(screen.getByLabelText('Start for Build')).toBeDisabled()
    expect(screen.getByText('Unassigned')).toBeVisible()
    fireEvent.contextMenu(screen.getByRole('region', { name: 'Timeline work breakdown table' }))
    expect(screen.queryByRole('menu', { name: 'Timeline task creation' })).not.toBeInTheDocument()
  })

  it('centres, focuses, and highlights a selected activity row', async () => {
    const scrollIntoView = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView })
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      canEdit={false}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId="item-1"
      onSelectItem={() => undefined}
    /></DialogProvider>)

    const row = screen.getByLabelText('Activity 1').closest('tr')!
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'auto', block: 'center', inline: 'nearest' }))
    expect(row).toHaveAttribute('aria-selected', 'true')
    expect(row).toHaveClass('selected-row')
    expect(row).toHaveFocus()
    delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView
  })

  it('delegates maximisation to the shared canvas workspace', () => {
    const onMaximiseView = vi.fn()
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
      onMaximiseView={onMaximiseView}
    /></DialogProvider>)

    const button = screen.getByRole('button', { name: 'Maximise timeline and table' })
    expect(button).toHaveTextContent('')
    expect(button).toHaveAttribute('data-tooltip', 'Maximise timeline and table')
    fireEvent.click(button)
    expect(onMaximiseView).toHaveBeenCalledOnce()
  })

  it('changes an activity between standard and milestone types', () => {
    const onTaskPatch = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={onTaskPatch}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
    /></DialogProvider>)

    const type = screen.getByLabelText('Type for Build')
    expect(type).toHaveValue('standard')
    fireEvent.change(type, { target: { value: 'milestone' } })
    expect(onTaskPatch).toHaveBeenCalledWith('task-1', { is_milestone: true })
  })

  it('offers project users and submits the selected assignee', async () => {
    const onAssignment = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={onAssignment}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
    /></DialogProvider>)

    fireEvent.click(screen.getByRole('button', { name: '+ Assign' }))
    const assignee = await screen.findByLabelText('Assignee')
    expect(screen.getByRole('option', { name: 'Project Owner · owner@example.com' })).toBeInTheDocument()
    fireEvent.change(assignee, { target: { value: 'user-2' } })
    fireEvent.change(screen.getByLabelText('Responsibility'), { target: { value: 'accountable' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add assignment' }))

    await waitFor(() => expect(onAssignment).toHaveBeenCalledWith('task-1', 'user-2', 'accountable'))
  })

  it('shows responsibility badges and missing-email warnings on assignments and dates', () => {
    const warningSnapshot: BoardSnapshot = {
      ...snapshot,
      assignments: [
        { id: 'assignment-r', task_id: 'task-1', user_id: 'user-2', subject_key: 'user:user-2', subject_label: 'Project Editor', responsibility: 'responsible' },
        { id: 'assignment-a', task_id: 'task-1', user_id: 'user-3', subject_key: 'user:user-3', subject_label: 'Imported Owner', responsibility: 'accountable' },
        { id: 'assignment-c', task_id: 'task-1', user_id: null, subject_key: 'advisory', subject_label: 'Advisory team', responsibility: 'consulted' },
        { id: 'assignment-i', task_id: 'task-1', user_id: null, subject_key: 'steerco', subject_label: 'SteerCo', responsibility: 'informed' },
      ],
      tasks: [{ ...snapshot.tasks[0], metadata_values: { _costruct_date_warnings: { start: true, finish: true } } }],
    }
    const usersWithPending: ProjectUser[] = [
      ...projectUsers,
      { id: 'membership-2', user_id: 'user-3', email: '', display_name: 'Imported Owner', role: 'viewer', needs_email: true },
    ]
    const onAssignmentRemove = vi.fn(async () => undefined)
    const onEditProjectUser = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={warningSnapshot}
      timeline={timeline}
      projectUsers={usersWithPending}
      onAssignment={async () => undefined}
      onAssignmentRemove={onAssignmentRemove}
      onEditProjectUser={onEditProjectUser}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
    /></DialogProvider>)

    const disclosure = screen.getByRole('button', { name: 'Show all 4 assignments for Build' })
    expect(disclosure).toHaveTextContent('+3 more')
    expect(disclosure).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(disclosure)

    const popover = screen.getByRole('dialog', { name: 'Assignments for Build' })
    expect(disclosure).toHaveAttribute('aria-expanded', 'true')
    expect(within(popover).getByLabelText('Responsible group')).toHaveTextContent('R')
    expect(within(popover).getByLabelText('Accountable group')).toHaveTextContent('A')
    expect(within(popover).getByLabelText('Consulted group')).toHaveTextContent('C')
    expect(within(popover).getByLabelText('Informed group')).toHaveTextContent('I')
    expect(within(popover).getByText('Project Editor')).toBeInTheDocument()
    expect(within(popover).getByText('Imported Owner')).toBeInTheDocument()
    expect(within(popover).getByText('Advisory team')).toBeInTheDocument()
    expect(within(popover).getByText('SteerCo')).toBeInTheDocument()
    expect(within(popover).getByLabelText('Imported Owner needs an email address')).toHaveAttribute('title', expect.stringContaining('does not have an email address'))
    expect(within(popover).getByRole('button', { name: 'Add email' })).toBeInTheDocument()
    expect(within(popover).getByRole('button', { name: 'Remove Accountable assignment for Imported Owner' })).toBeInTheDocument()
    expect(within(popover).getByRole('button', { name: '＋ Add assignment' })).toBeInTheDocument()
    expect(screen.getByLabelText('Start date warning for Build')).toHaveAttribute('title', expect.stringContaining('No start date was supplied'))
    expect(screen.getByLabelText('Finish date warning for Build')).toHaveAttribute('title', expect.stringContaining('No end date was supplied'))
  })

  it('applies saved widths and frozen columns and persists freeze and resize changes', async () => {
    const onTablePreferencesChange = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
      tablePreferences={{ columnWidths: { activity: 260 }, frozenColumnCount: 2 }}
      onTablePreferencesChange={onTablePreferencesChange}
    /></DialogProvider>)

    const activityHeader = screen.getByText('Activity', { selector: 'th span' }).closest('th')!
    expect(activityHeader).toHaveStyle({ width: '260px' })
    expect(activityHeader).toHaveClass('timeline-table__cell--frozen')
    expect(screen.getByRole('button', { name: 'Unfreeze all columns through Activity' })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Freeze columns through Lane' }))
    expect(onTablePreferencesChange).toHaveBeenLastCalledWith({ columnWidths: { activity: 260 }, frozenColumnCount: 4, columnOrder: [] })

    const pointerEvent = (type: string, clientX: number) => {
      const event = new Event(type, { bubbles: true })
      Object.defineProperty(event, 'clientX', { value: clientX })
      return event
    }
    fireEvent(screen.getByRole('separator', { name: 'Resize Activity column' }), pointerEvent('pointerdown', 100))
    fireEvent(window, pointerEvent('pointermove', 140))
    fireEvent(window, pointerEvent('pointerup', 140))
    await waitFor(() => expect(onTablePreferencesChange).toHaveBeenLastCalledWith({ columnWidths: { activity: 300 }, frozenColumnCount: 2, columnOrder: [] }))
  })

  it('reorders headers and matching body cells by drag and persists the order', async () => {
    const onTablePreferencesChange = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
      tablePreferences={{ columnWidths: {}, frozenColumnCount: 0, columnOrder: [] }}
      onTablePreferencesChange={onTablePreferencesChange}
    /></DialogProvider>)

    const data = new Map<string, string>()
    const dataTransfer = {
      effectAllowed: 'none', dropEffect: 'none',
      setData: (type: string, value: string) => data.set(type, value),
      getData: (type: string) => data.get(type) || '',
    }
    const activityGrip = screen.getByRole('button', { name: 'Reorder Activity column' })
    const statusHeader = screen.getByText('Status', { selector: 'th span' }).closest('th')!
    vi.spyOn(statusHeader, 'getBoundingClientRect').mockReturnValue({ x: 0, y: 0, left: 0, top: 0, right: 100, bottom: 30, width: 100, height: 30, toJSON: () => ({}) })

    fireEvent.dragStart(activityGrip, { dataTransfer })
    const columnDragEvent = (type: string) => {
      const event = new Event(type, { bubbles: true, cancelable: true })
      Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
      Object.defineProperty(event, 'clientX', { value: 10 })
      return event
    }
    fireEvent(statusHeader, columnDragEvent('dragover'))
    expect(statusHeader).toHaveClass('timeline-column-drop-before')
    fireEvent(statusHeader, columnDragEvent('drop'))

    const expectedOrder = ['outline', 'type', 'lane', 'start', 'finish', 'activity', 'status', 'notes', 'progress', 'assignments', 'dependencies', 'deliverables']
    await waitFor(() => expect(onTablePreferencesChange).toHaveBeenLastCalledWith({ columnWidths: {}, frozenColumnCount: 0, columnOrder: expectedOrder }))
    const activityCell = screen.getByLabelText('Activity 1').closest('td')!
    expect([...activityCell.parentElement!.children].indexOf(activityCell)).toBe(6)
    expect(screen.getByRole('button', { name: 'Reset column order' })).toBeInTheDocument()
  })

  it('supports keyboard column reordering with pickup and drop announcements', async () => {
    const onTablePreferencesChange = vi.fn(async () => undefined)
    render(<DialogProvider><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      projectUsers={projectUsers}
      onAssignment={async () => undefined}
      onTaskPatch={async () => undefined}
      onSchedulePatch={async () => undefined}
      onCreateTask={async () => undefined}
      onAddLane={async () => undefined}
      onLanePatch={async () => undefined}
      onWbsMove={async () => undefined}
      onWbsReparent={async () => undefined}
      onManageDependencies={() => undefined}
      onAddMetadata={async () => undefined}
      hierarchyFilter="all"
      expandedBranches={[]}
      onExpandedChange={async () => undefined}
      selectedItemId={null}
      onSelectItem={() => undefined}
      tablePreferences={{ columnWidths: {}, frozenColumnCount: 1, columnOrder: [] }}
      onTablePreferencesChange={onTablePreferencesChange}
    /></DialogProvider>)

    const grip = screen.getByRole('button', { name: 'Reorder Activity column' })
    fireEvent.keyDown(grip, { key: ' ' })
    expect(grip).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText(/Activity picked up/)).toBeInTheDocument()
    fireEvent.keyDown(grip, { key: 'ArrowLeft' })
    fireEvent.keyDown(grip, { key: ' ' })

    const expectedOrder = ['activity', 'outline', 'type', 'lane', 'start', 'finish', 'status', 'notes', 'progress', 'assignments', 'dependencies', 'deliverables']
    await waitFor(() => expect(onTablePreferencesChange).toHaveBeenLastCalledWith({ columnWidths: {}, frozenColumnCount: 1, columnOrder: expectedOrder }))
    expect(screen.getByText(/Activity dropped at column 1/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reorder Activity column' })).toHaveAttribute('aria-pressed', 'false')
  })
})
