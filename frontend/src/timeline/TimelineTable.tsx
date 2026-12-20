import { useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, DragEvent as ReactDragEvent, KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent } from 'react'
import { createPortal } from 'react-dom'
import type { Assignment, BoardSnapshot, ProjectUser, Task, TaskDeliverable, TaskNotesIntent, Timeline, TimelineHierarchyFilter, TimelineLane, TimelineSortMode, TimelineTablePreferences, TimelineTask, TimelineTaskCreationPlacement } from '../types'
import { buildWbsRows, canToggleWbsBranch, resolveTimelineView } from './wbs'
import { exportTimelineXlsx, inspectTimelineXlsx } from './xlsx'
import type { MissingDateStrategy, TimelineDeliverableImportRow, TimelineDeliverablesImportMode, TimelineImportReport, TimelineImportRow, TimelineWorkbookInspection } from './xlsx'
import { planRowDrop, type RowDropPlan, type RowMovePosition } from './rowDragPlan'
import { TIMELINE_ROW_HANDLE_WIDTH, clampTimelineColumnWidth, orderedTimelineTableColumns, timelineTableColumns } from './tableGeometry'
import { useDialogs } from '../dialogs/DialogProvider'
import { activityHeight, inclusiveDays, layoutLanes, resolveRange, timelineDayWidth, TIMELINE_GEOMETRY, xFromDate } from './geometry'
import { TimelineDateInput } from './TimelineDateInput'
import { TimelineExportModal } from './TimelineExportModal'
import { TimelineImportWizard } from './TimelineImportWizard'
import { DeliverablesEditor, type DeliverableResourceOption } from './DeliverablesEditor'
import { TaskNotesDialog } from './TaskNotesDialog'
import { TimelineLanesModal } from './TimelineLanesModal'
import { blockerFirstLine } from './blockerNotes'

interface Props {
  snapshot: BoardSnapshot
  timeline: Timeline
  canEdit?: boolean
  onTaskPatch: (taskId: string, patch: Partial<Task>) => Promise<void>
  onSchedulePatch: (item: TimelineTask, patch: Partial<TimelineTask>) => Promise<void>
  onCreateTask: (intent: TimelineTaskCreationPlacement) => void | Promise<void>
  onDeleteRow?: (timelineTaskId: string) => void | Promise<void>
  onAddLane: (label: string, parentId?: string | null) => Promise<void>
  onLanePatch: (laneId: string, patch: Partial<TimelineLane>) => Promise<void>
  onLaneReorder?: (lane: TimelineLane, target: TimelineLane, position: 'before' | 'after' | 'inside') => Promise<void>
  onRemoveLane?: (lane: TimelineLane) => Promise<void>
  onWbsMove: (sourceId: string, targetId: string, position: RowMovePosition | 'indent' | 'outdent') => Promise<void>
  onWbsBulkMove?: (sourceIds: string[], targetId: string, position: RowMovePosition) => Promise<void>
  onWbsReparent: (sourceId: string, targetId: string) => Promise<void>
  projectUsers: ProjectUser[]
  onAssignment: (taskId: string, userId: string, responsibility: string) => Promise<void>
  onAssignmentRemove?: (assignment: Assignment) => Promise<void>
  onEditProjectUser?: (projectUser: ProjectUser) => Promise<void>
  onManageDependencies: (timelineTaskId: string) => void
  onDeliverablesSave?: (task: Task, deliverables: Array<Partial<TaskDeliverable> & Pick<TaskDeliverable, 'external_key' | 'kind' | 'title' | 'status' | 'sort_order'>>) => Promise<void>
  onOpenDeliverable?: (deliverable: TaskDeliverable) => void
  deliverableResourceOptions?: DeliverableResourceOption[]
  deliverableResourcesLoading?: boolean
  deliverableResourcesError?: string
  onLoadDeliverableResources?: () => void
  onAddMetadata: (key: string) => Promise<void>
  hierarchyFilter: TimelineHierarchyFilter
  expandedBranches: string[]
  userFilterIds?: string[]
  sortMode?: TimelineSortMode
  onExpandedChange: (expanded: string[], filter: TimelineHierarchyFilter) => Promise<void>
  selectedItemId: string | null
  selectedItemIds?: string[]
  onSelectItem: (id: string, additive?: boolean) => void
  onImportTimeline?: (rows: TimelineImportRow[], dryRun: boolean, clientRequestId: string, missingDateStrategy: MissingDateStrategy, deliverables: TimelineDeliverableImportRow[] | null, deliverablesMode: TimelineDeliverablesImportMode, contract: TimelineWorkbookInspection['contract']) => Promise<TimelineImportReport>
  tablePreferences?: TimelineTablePreferences
  onTablePreferencesChange?: (preferences: TimelineTablePreferences) => Promise<void>
  onMaximiseView?: () => void
}

const WbsActionIcon = ({ path }: { path: string }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
const FreezeIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6l-1 5 3 3v2H7v-2l3-3-1-5Zm3 10v8" /></svg>
const ColumnGripIcon = () => <svg viewBox="0 0 12 18" aria-hidden="true"><circle cx="3" cy="4" r="1" /><circle cx="9" cy="4" r="1" /><circle cx="3" cy="9" r="1" /><circle cx="9" cy="9" r="1" /><circle cx="3" cy="14" r="1" /><circle cx="9" cy="14" r="1" /></svg>
const MaximiseIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5M4 9l6-6M20 9l-6-6M4 15l6 6M20 15l-6 6" /></svg>
const DEFAULT_TABLE_PREFERENCES: TimelineTablePreferences = { columnWidths: {}, frozenColumnCount: 0, columnOrder: [] }
const RESPONSIBILITY_BADGES: Record<string, { code: string; label: string }> = {
  responsible: { code: 'R', label: 'Responsible' },
  accountable: { code: 'A', label: 'Accountable' },
  consulted: { code: 'C', label: 'Consulted' },
  informed: { code: 'I', label: 'Informed' },
}
const RESPONSIBILITY_ORDER = ['responsible', 'accountable', 'consulted', 'informed']
const DELIVERABLE_KIND_LABELS: Record<TaskDeliverable['kind'], string> = {
  project_document: 'Project document', board: 'Board', bpmn_definition: 'BPMN definition',
  project_version: 'Project version', repository_file: 'Repository file', ci_run: 'CI run', external_url: 'External URL',
}

function assignmentDetails(assignment: Assignment, projectUsers: ProjectUser[]) {
  const responsibility = RESPONSIBILITY_BADGES[assignment.responsibility] || {
    code: assignment.responsibility.slice(0, 1).toUpperCase() || '?',
    label: assignment.responsibility || 'Assignment',
  }
  const projectUser = assignment.user_id ? projectUsers.find((candidate) => candidate.user_id === assignment.user_id) : undefined
  return { responsibility, needsEmail: Boolean(projectUser && (projectUser.needs_email || !projectUser.email)) }
}

function AssignmentChip({ assignment, projectUsers }: { assignment: Assignment; projectUsers: ProjectUser[] }) {
  const { responsibility, needsEmail } = assignmentDetails(assignment, projectUsers)
  return <span className={`assignment-chip assignment-chip--${assignment.responsibility}`} title={`${responsibility.label}: ${assignment.subject_label}`}>
    <b aria-label={`${responsibility.label} assignment`} title={responsibility.label}>{responsibility.code}</b>
    <span>{assignment.subject_label}</span>
    {needsEmail && <i className="assignment-email-warning" role="img" aria-label={`${assignment.subject_label} needs an email address`} title={`${assignment.subject_label} does not have an email address. Add one from Project users to resolve this warning.`}>!</i>}
  </span>
}

export function TimelineTable({ snapshot, timeline, canEdit = true, onTaskPatch, onSchedulePatch, onCreateTask, onDeleteRow, onAddLane, onLanePatch, onRemoveLane, onWbsMove, onWbsBulkMove, projectUsers, onAssignment, onAssignmentRemove, onEditProjectUser, onManageDependencies, onDeliverablesSave, onOpenDeliverable, deliverableResourceOptions, deliverableResourcesLoading, deliverableResourcesError, onLoadDeliverableResources, onAddMetadata, hierarchyFilter, expandedBranches, userFilterIds = [], sortMode = 'outline', onExpandedChange, selectedItemId, selectedItemIds, onSelectItem, onImportTimeline, tablePreferences = DEFAULT_TABLE_PREFERENCES, onTablePreferencesChange, onMaximiseView }: Props) {
  const dialogs = useDialogs()
  const onLaneReorder = (arguments[0] as Props).onLaneReorder
  const [draggedRows, setDraggedRows] = useState<string[]>([])
  const [dropTarget, setDropTarget] = useState<RowDropPlan | null>(null)
  const [columnOrder, setColumnOrder] = useState<string[]>(tablePreferences.columnOrder || [])
  const [draggedColumnKey, setDraggedColumnKey] = useState<string | null>(null)
  const [columnDropTarget, setColumnDropTarget] = useState<{ index: number; edge: 'before' | 'after' } | null>(null)
  const [keyboardColumnKey, setKeyboardColumnKey] = useState<string | null>(null)
  const [columnReorderAnnouncement, setColumnReorderAnnouncement] = useState('')
  const [metadataSort, setMetadataSort] = useState<{ key: string; direction: 1 | -1 } | null>(null)
  const [importState, setImportState] = useState<{ fileName: string; inspection: TimelineWorkbookInspection } | null>(null)
  const [exportOpen, setExportOpen] = useState(false)
  const [assignmentPopover, setAssignmentPopover] = useState<{ taskId: string; taskTitle: string; top: number; left: number } | null>(null)
  const [deliverablesTaskId, setDeliverablesTaskId] = useState<string | null>(null)
  const [notesDialog, setNotesDialog] = useState<{ taskId: string; intent: TaskNotesIntent } | null>(null)
  const [creationMenu, setCreationMenu] = useState<{ x: number; y: number; anchorTimelineTaskId?: string } | null>(null)
  const [lanesOpen, setLanesOpen] = useState(false)
  const [laneMenu, setLaneMenu] = useState<{ laneId: string; x: number; y: number } | null>(null)
  const [draggedLaneId, setDraggedLaneId] = useState<string | null>(null)
  const [laneReorderAnnouncement, setLaneReorderAnnouncement] = useState('')
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id)
  const tasks = new Map(snapshot.tasks.map((task) => [task.id, task]))
  const lanes = snapshot.lanes.filter((lane) => lane.timeline_id === timeline.id).sort((a, b) => a.sort_order - b.sort_order)
  const rows = useMemo(() => buildWbsRows(schedules, lanes.map((lane) => lane.id)), [schedules, lanes])
  const expanded = useMemo(() => new Set(expandedBranches), [expandedBranches])
  const resolvedView = resolveTimelineView(schedules, lanes.map((lane) => lane.id), hierarchyFilter, expanded, selectedItemId, snapshot.assignments, userFilterIds, sortMode)
  const visibleRows = resolvedView.rows
  const visibleSchedules = resolvedView.schedules
  const visibleScheduleById = new Map(visibleSchedules.map((item) => [item.id, item]))
  const hasChildren = new Set(rows.filter((row) => row.parentId).map((row) => row.parentId))
  const baseColumns = timelineTableColumns(snapshot, timeline)
  const columns = orderedTimelineTableColumns(baseColumns, columnOrder)
  useEffect(() => setColumnOrder(tablePreferences.columnOrder || []), [tablePreferences.columnOrder])
  const [columnWidths, setColumnWidths] = useState<Record<string, number>>(tablePreferences.columnWidths)
  useEffect(() => setColumnWidths(tablePreferences.columnWidths), [tablePreferences.columnWidths])
  const resolvedColumnWidths = columns.map((column) => clampTimelineColumnWidth(columnWidths[column.key] ?? column.defaultWidth, column.minimumWidth))
  const frozenColumnCount = Math.min(columns.length, Math.max(0, tablePreferences.frozenColumnCount))
  const frozenOffsets = resolvedColumnWidths.map((_, index) => resolvedColumnWidths.slice(0, index).reduce((sum, width) => sum + width, TIMELINE_ROW_HANDLE_WIDTH))
  const tableStyle = { '--timeline-table-width': `${resolvedColumnWidths.reduce((sum, width) => sum + width, TIMELINE_ROW_HANDLE_WIDTH)}px` } as CSSProperties
  const hasCustomColumnOrder = columns.some((column, index) => column.key !== baseColumns[index]?.key)
  const displayedRows = metadataSort ? [...visibleRows].sort((a, b) => String(tasks.get(a.item.task_id)?.metadata_values?.[metadataSort.key] ?? '').localeCompare(String(tasks.get(b.item.task_id)?.metadata_values?.[metadataSort.key] ?? '')) * metadataSort.direction) : visibleRows
  const structuralEditingEnabled = canEdit && !userFilterIds.length && sortMode === 'outline' && !metadataSort
  const selectedIds = useMemo(() => new Set(selectedItemIds?.length ? selectedItemIds : selectedItemId ? [selectedItemId] : []), [selectedItemId, selectedItemIds])
  const displayedRowKey = displayedRows.map((row) => row.id).join('|')
  const renderedRange = resolveRange(timeline, schedules, new Set(snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id)))
  const laneLayouts = layoutLanes(lanes, visibleSchedules)
  const laneLayoutById = new Map(laneLayouts.map((layout) => [layout.lane.id, layout]))
  const dayWidth = timelineDayWidth(timeline)
  const scrollRef = useRef<HTMLDivElement>(null)
  const importInputRef = useRef<HTMLInputElement>(null)
  const assignmentPopoverRef = useRef<HTMLDivElement>(null)
  const creationMenuRef = useRef<HTMLDivElement>(null)
  const laneMenuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!laneMenu) return
    laneMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    const close = (event: PointerEvent) => { if (!laneMenuRef.current?.contains(event.target as Node)) setLaneMenu(null) }
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setLaneMenu(null) }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', escape)
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', escape) }
  }, [laneMenu])

  const editLaneLabel = async (lane: TimelineLane) => {
    const label = (await dialogs.prompt({ title: 'Edit lane label', label: 'Lane name', value: lane.label, confirmLabel: 'Save' }))?.trim()
    if (label && label !== lane.label) await onLanePatch(lane.id, { label })
  }

  useEffect(() => {
    if (deliverablesTaskId && deliverableResourcesLoading && !deliverableResourcesError) onLoadDeliverableResources?.()
  }, [deliverableResourcesError, deliverableResourcesLoading, deliverablesTaskId, onLoadDeliverableResources])

  useEffect(() => {
    if (!assignmentPopover) return
    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target as Element | null
      if (!assignmentPopoverRef.current?.contains(target) && !target?.closest('[data-assignment-trigger]')) setAssignmentPopover(null)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setAssignmentPopover(null)
    }
    const closeOnViewportChange = () => setAssignmentPopover(null)
    document.addEventListener('pointerdown', closeOnOutsidePointer)
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener('resize', closeOnViewportChange)
    scrollRef.current?.addEventListener('scroll', closeOnViewportChange)
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePointer)
      document.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener('resize', closeOnViewportChange)
      scrollRef.current?.removeEventListener('scroll', closeOnViewportChange)
    }
  }, [assignmentPopover])

  useEffect(() => {
    if (!creationMenu) return
    creationMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (!creationMenuRef.current?.contains(event.target as Node)) setCreationMenu(null)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setCreationMenu(null)
    }
    const closeOnViewportChange = () => setCreationMenu(null)
    document.addEventListener('pointerdown', closeOnOutsidePointer)
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener('resize', closeOnViewportChange)
    scrollRef.current?.addEventListener('scroll', closeOnViewportChange)
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePointer)
      document.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener('resize', closeOnViewportChange)
      scrollRef.current?.removeEventListener('scroll', closeOnViewportChange)
    }
  }, [creationMenu])

  useEffect(() => setCreationMenu(null), [selectedItemId, selectedItemIds?.join('|')])

  const selectedCreationAnchor = selectedItemId && schedules.some((item) => item.id === selectedItemId) ? selectedItemId : undefined
  const runCreation = (origin: TimelineTaskCreationPlacement['origin'], anchorTimelineTaskId?: string, position?: 'before' | 'after') => {
    setCreationMenu(null)
    void onCreateTask({ anchorTimelineTaskId, position, origin })
  }

  const persistTablePreferences = (next: TimelineTablePreferences) => {
    void onTablePreferencesChange?.(next).catch(() => undefined)
  }

  const persistColumnOrder = (nextColumns: typeof columns) => {
    const nextOrder = nextColumns.map((column) => column.key)
    setColumnOrder(nextOrder)
    persistTablePreferences({ columnWidths, frozenColumnCount, columnOrder: nextOrder })
    return nextOrder
  }

  const reorderedColumns = (sourceKey: string, targetIndex: number) => {
    const sourceIndex = columns.findIndex((column) => column.key === sourceKey)
    if (sourceIndex < 0) return columns
    const next = [...columns]
    const [source] = next.splice(sourceIndex, 1)
    next.splice(Math.max(0, Math.min(targetIndex, next.length)), 0, source)
    return next
  }

  const dropColumn = (event: ReactDragEvent<HTMLTableCellElement>, targetIndex: number, edge: 'before' | 'after') => {
    event.preventDefault()
    const sourceKey = draggedColumnKey || event.dataTransfer.getData('application/x-timeline-column')
    const sourceIndex = columns.findIndex((column) => column.key === sourceKey)
    if (sourceIndex < 0) return
    const insertionIndex = targetIndex + (edge === 'after' ? 1 : 0)
    const finalIndex = insertionIndex > sourceIndex ? insertionIndex - 1 : insertionIndex
    const next = reorderedColumns(sourceKey, finalIndex)
    persistColumnOrder(next)
    const moved = next[finalIndex]
    setColumnReorderAnnouncement(`${moved.label} moved to column ${finalIndex + 1} of ${next.length}.`)
    setDraggedColumnKey(null)
    setColumnDropTarget(null)
  }

  const handleColumnGripKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>, columnKey: string) => {
    if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault()
      if (keyboardColumnKey === columnKey) {
        const nextOrder = persistColumnOrder(columns)
        const index = nextOrder.indexOf(columnKey)
        setColumnReorderAnnouncement(`${columns[index].label} dropped at column ${index + 1} of ${columns.length}.`)
        setKeyboardColumnKey(null)
      } else {
        setColumnOrder(columns.map((column) => column.key))
        setKeyboardColumnKey(columnKey)
        const column = columns.find((candidate) => candidate.key === columnKey)!
        setColumnReorderAnnouncement(`${column.label} picked up. Use left and right arrow keys to move it.`)
      }
      return
    }
    if (keyboardColumnKey !== columnKey) return
    if (event.key === 'Escape') {
      event.preventDefault()
      setColumnOrder(tablePreferences.columnOrder || [])
      setKeyboardColumnKey(null)
      setColumnReorderAnnouncement('Column move cancelled.')
      return
    }
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight' && event.key !== 'Home' && event.key !== 'End') return
    event.preventDefault()
    const sourceIndex = columns.findIndex((column) => column.key === columnKey)
    const targetIndex = event.key === 'Home' ? 0 : event.key === 'End' ? columns.length - 1 : sourceIndex + (event.key === 'ArrowLeft' ? -1 : 1)
    if (targetIndex < 0 || targetIndex >= columns.length || targetIndex === sourceIndex) return
    const next = reorderedColumns(columnKey, targetIndex)
    setColumnOrder(next.map((column) => column.key))
    setColumnReorderAnnouncement(`${next[targetIndex].label} moved to column ${targetIndex + 1} of ${next.length}.`)
  }

  const beginColumnResize = (event: ReactPointerEvent<HTMLSpanElement>, column: (typeof columns)[number], index: number) => {
    event.preventDefault()
    event.stopPropagation()
    const startX = event.clientX
    const startWidth = resolvedColumnWidths[index]
    let width = startWidth
    const move = (moveEvent: PointerEvent) => {
      width = clampTimelineColumnWidth(startWidth + moveEvent.clientX - startX, column.minimumWidth)
      setColumnWidths((current) => ({ ...current, [column.key]: width }))
    }
    const finish = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', finish)
      window.removeEventListener('pointercancel', finish)
      const nextWidths = { ...columnWidths, [column.key]: width }
      setColumnWidths(nextWidths)
      persistTablePreferences({ columnWidths: nextWidths, frozenColumnCount, columnOrder })
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', finish)
    window.addEventListener('pointercancel', finish)
  }

  const commitRowDrop = (plan: RowDropPlan | null) => {
    if (structuralEditingEnabled && plan) {
      if (plan.sourceIds.length > 1) void onWbsBulkMove?.(plan.sourceIds, plan.targetId, plan.position)
      else void onWbsMove(plan.sourceIds[0], plan.targetId, plan.position)
    }
    setDraggedRows([])
    setDropTarget(null)
  }

  const rowDropAtPointer = (event: ReactDragEvent, targetId: string) => {
    const bounds = event.currentTarget.getBoundingClientRect()
    return planRowDrop(rows, displayedRows, draggedRows, targetId, event.clientY < bounds.top + bounds.height / 2 ? 'before' : 'after')
  }

  const columnCellProps = (index: number, className = '') => ({
    className: `${className}${index < frozenColumnCount ? ' timeline-table__cell--frozen' : ''}`.trim(),
    style: {
      width: `${resolvedColumnWidths[index]}px`,
      minWidth: `${resolvedColumnWidths[index]}px`,
      maxWidth: `${resolvedColumnWidths[index]}px`,
      ...(index < frozenColumnCount ? { '--timeline-frozen-left': `${frozenOffsets[index]}px` } : {}),
    } as CSSProperties,
  })

  const chooseImportFile = async (file: File) => {
    if (!onImportTimeline) return
    try {
      const inspection = await inspectTimelineXlsx(file)
      if (!inspection.rows.length) throw new Error('The workbook does not contain any populated rows.')
      if (!inspection.columns.length) throw new Error('The workbook does not contain a header row.')
      setImportState({ fileName: file.name, inspection })
    } catch (error) {
      await dialogs.alert({ title: 'Workbook could not be imported', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      if (importInputRef.current) importInputRef.current.value = ''
    }
  }

  useEffect(() => {
    if (!selectedItemId) return
    const frame = requestAnimationFrame(() => {
      const selectedRow = [...(scrollRef.current?.querySelectorAll<HTMLTableRowElement>('tr[data-timeline-item-id]') || [])]
        .find((row) => row.dataset.timelineItemId === selectedItemId)
      // Selection is also used by the canvas context-menu reveal action. Keep
      // this immediate so its subsequent screen-space camera centring cannot
      // race an in-flight smooth table scroll.
      selectedRow?.scrollIntoView({ behavior: 'auto', block: 'center', inline: 'nearest' })
      selectedRow?.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [selectedItemId, displayedRowKey])

  const chooseAssignment = async (taskId: string) => {
    if (!projectUsers.length) {
      await dialogs.alert({ title: 'No project users available', message: 'Add a user in the Project explorer before assigning this activity.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const assignment = await dialogs.form({
      title: 'Assign project user',
      message: 'Choose a project user and their responsibility for this activity.',
      confirmLabel: 'Add assignment',
      fields: [
        {
          name: 'user_id', label: 'Assignee', type: 'select', value: projectUsers[0].user_id, required: true,
          options: projectUsers.map((item) => ({ value: item.user_id, label: item.email ? `${item.display_name} · ${item.email}` : `${item.display_name} · email required` })),
        },
        { name: 'responsibility', label: 'Responsibility', type: 'select', value: 'responsible', options: [
          { value: 'responsible', label: 'Responsible' }, { value: 'accountable', label: 'Accountable' }, { value: 'consulted', label: 'Consulted' }, { value: 'informed', label: 'Informed' },
        ] },
      ],
    })
    if (assignment) await onAssignment(taskId, assignment.user_id, assignment.responsibility)
  }

  const toggleAssignmentPopover = (event: ReactMouseEvent<HTMLButtonElement>, task: Task) => {
    event.stopPropagation()
    if (assignmentPopover?.taskId === task.id) {
      setAssignmentPopover(null)
      return
    }
    const bounds = event.currentTarget.getBoundingClientRect()
    const popoverWidth = 340
    const estimatedHeight = 390
    const placeAbove = window.innerHeight - bounds.bottom < 300 && bounds.top > 300
    setAssignmentPopover({
      taskId: task.id,
      taskTitle: task.title,
      top: Math.max(12, placeAbove ? bounds.top - estimatedHeight - 6 : bounds.bottom + 6),
      left: Math.max(12, Math.min(bounds.left, window.innerWidth - popoverWidth - 12)),
    })
  }

  const removeAssignment = async (assignment: Assignment) => {
    if (!onAssignmentRemove) return
    const confirmed = await dialogs.confirm({
      title: `Remove ${assignment.subject_label}?`,
      message: `Remove their ${assignment.responsibility || 'current'} assignment from this activity?`,
      tone: 'danger',
      confirmLabel: 'Remove assignment',
      cancelLabel: 'Keep assignment',
    })
    if (!confirmed) return
    setAssignmentPopover(null)
    await onAssignmentRemove(assignment)
  }

  const content = (
    <section className="timeline-table" aria-label="Timeline work breakdown table" data-range-start={renderedRange.start} data-range-finish={renderedRange.finish} onContextMenu={canEdit ? (event) => {
      event.preventDefault()
      setCreationMenu({ x: Math.min(event.clientX, window.innerWidth - 210), y: Math.min(event.clientY, window.innerHeight - 56) })
    } : undefined}>
      <span className="timeline-column-reorder-status" aria-live="polite">{columnReorderAnnouncement}</span>
      <header className="timeline-table__title">
        <div>
          <strong>Activities</strong>
          <span>{userFilterIds.length ? `${resolvedView.matchingCount} of ${schedules.length} activities` : `${schedules.length} activities`}</span>
        </div>
        <div className="timeline-table__actions">
          {canEdit && <><button className="timeline-action--primary" onClick={() => runCreation('toolbar', selectedCreationAnchor, selectedCreationAnchor ? 'after' : undefined)}>＋ New task</button>
          <button onClick={() => setLanesOpen(true)}>Edit Lanes</button>
          <button onClick={async () => {
            const key = (await dialogs.prompt({ title: 'Add metadata column', message: 'The new field will be available on every activity in this timeline.', label: 'Column name', placeholder: 'e.g. Phase', confirmLabel: 'Add column' }))?.trim()
            if (key?.toLocaleLowerCase() === 'deliverables') {
              await dialogs.alert({ title: 'Deliverables is a structured column', message: 'Use the fixed Deliverables column for new activity outputs. Existing metadata with this name remains visible as legacy metadata.', tone: 'info', confirmLabel: 'Close' })
            } else if (key) void onAddMetadata(key)
          }}>Add column</button></>}
          {hasCustomColumnOrder && <button onClick={() => {
            setColumnOrder([])
            persistTablePreferences({ columnWidths, frozenColumnCount, columnOrder: [] })
            setColumnReorderAnnouncement('Column order reset to default.')
          }}>Reset column order</button>}
          <button onClick={() => setExportOpen(true)}>Export XLSX</button>
          {canEdit && onImportTimeline && <><input ref={importInputRef} className="timeline-import-input" type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" aria-label="Timeline XLSX file" onChange={(event) => {
            const file = event.target.files?.[0]
            if (file) void chooseImportFile(file)
          }} /><button onClick={() => importInputRef.current?.click()}>Import XLSX</button></>}
          <span className="timeline-table__action-divider" />
          <button className="timeline-maximise-control" aria-label="Maximise timeline and table" data-tooltip="Maximise timeline and table" onClick={onMaximiseView}><MaximiseIcon /></button>
        </div>
      </header>
      <div className="timeline-lane-strip">
        <span className="sr-only" aria-live="polite">{laneReorderAnnouncement}</span>
        {lanes.map((lane, laneIndex) => <div key={lane.id} className={`lane-chip${draggedLaneId === lane.id ? ' is-dragging' : ''}`} data-lane-label={lane.label} data-canvas-center-y={(laneLayoutById.get(lane.id)?.y || 0) + (laneLayoutById.get(lane.id)?.height || lane.base_height) / 2} onDragOver={(event) => { if (canEdit && draggedLaneId) event.preventDefault() }} onDrop={(event) => { event.preventDefault(); const source = lanes.find((item) => item.id === draggedLaneId); if (!source || !onLaneReorder || source.id === lane.id) return; const position = event.clientY < event.currentTarget.getBoundingClientRect().top + event.currentTarget.clientHeight / 2 ? 'before' : 'after'; void onLaneReorder(source, lane, position).then(() => setLaneReorderAnnouncement(`${source.label} moved ${position} ${lane.label}`)); setDraggedLaneId(null) }} onContextMenu={canEdit ? (event) => { event.preventDefault(); event.stopPropagation(); setCreationMenu(null); setLaneMenu({ laneId: lane.id, x: Math.min(event.clientX, window.innerWidth - 190), y: Math.min(event.clientY, window.innerHeight - 100) }) } : undefined}>
          {canEdit ? <><button className="timeline-lane-drag-handle" draggable={Boolean(onLaneReorder)} aria-label={`Reorder lane ${lane.label}. Use up and down arrow keys.`} title="Drag to reorder lane" onDragStart={(event) => { setDraggedLaneId(lane.id); event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', lane.id) }} onDragEnd={() => setDraggedLaneId(null)} onKeyDown={(event) => { if (!onLaneReorder || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return; event.preventDefault(); const direction = event.key === 'ArrowUp' ? -1 : 1; const target = lanes[laneIndex + direction]; if (target) void onLaneReorder(lane, target, direction < 0 ? 'before' : 'after').then(() => setLaneReorderAnnouncement(`${lane.label} moved ${direction < 0 ? 'up' : 'down'}`)) }}>⠿</button><button title="Edit lane label" onClick={() => void editLaneLabel(lane)}>{lane.label}</button>
          <button title={lane.collapsed ? 'Expand lane' : 'Collapse lane'} onClick={() => void onLanePatch(lane.id, { collapsed: !lane.collapsed })}>{lane.collapsed ? '＋' : '−'}</button></> : <span>{lane.label}</span>}
        </div>)}
      </div>
      <div ref={scrollRef} className="timeline-table__scroll" onDragOver={(event) => {
        if (!structuralEditingEnabled || !draggedRows.length) return
        event.preventDefault()
        event.stopPropagation()
        const bounds = event.currentTarget.getBoundingClientRect()
        if (event.clientY < bounds.top + 55) event.currentTarget.scrollTop -= 24
        if (event.clientY > bounds.bottom - 40) event.currentTarget.scrollTop += 24
        if ((event.target as Element).closest('tbody tr[data-timeline-item-id]')) return
        const rowElements = event.currentTarget.querySelectorAll<HTMLTableRowElement>('tr[data-timeline-item-id]')
        const first = rowElements[0]
        const last = rowElements[rowElements.length - 1]
        if (first && event.clientY < first.getBoundingClientRect().top) setDropTarget(planRowDrop(rows, displayedRows, draggedRows, first.dataset.timelineItemId!, 'before'))
        else if (last && event.clientY >= last.getBoundingClientRect().bottom) setDropTarget(planRowDrop(rows, displayedRows, draggedRows, last.dataset.timelineItemId!, 'after', true))
        else setDropTarget(null)
      }} onDrop={(event) => {
        if (!draggedRows.length) return
        event.preventDefault()
        event.stopPropagation()
        commitRowDrop(dropTarget)
      }} onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropTarget(null)
      }}>
        {draggedRows.length > 0 && <div className="timeline-row-drop-hint" role="status">{dropTarget?.position.startsWith('root_') ? 'Move to root level' : 'Move row — drag outside its parent’s group to move to root level'}</div>}
        <table style={tableStyle}>
          <colgroup><col style={{ width: TIMELINE_ROW_HANDLE_WIDTH }} />{columns.map((column, index) => <col key={column.key} style={{ width: `${resolvedColumnWidths[index]}px` }} />)}</colgroup>
          <thead><tr><th className="timeline-row-handle-cell" aria-label="Row movement" />{columns.map((column, index) => {
            const dropEdge = columnDropTarget?.index === index ? columnDropTarget.edge : null
            return <th
              key={column.key}
              {...columnCellProps(index, `${draggedColumnKey === column.key ? 'timeline-column-dragging' : ''}${dropEdge ? ` timeline-column-drop-${dropEdge}` : ''}`)}
              onDragOver={(event) => {
                if (!draggedColumnKey || draggedColumnKey === column.key) return
                event.preventDefault()
                event.dataTransfer.dropEffect = 'move'
                const bounds = event.currentTarget.getBoundingClientRect()
                const scrollBounds = scrollRef.current?.getBoundingClientRect()
                if (scrollRef.current && scrollBounds?.width) {
                  if (event.clientX < scrollBounds.left + 44) scrollRef.current.scrollLeft -= 24
                  if (event.clientX > scrollBounds.right - 44) scrollRef.current.scrollLeft += 24
                }
                setColumnDropTarget({ index, edge: event.clientX < bounds.left + bounds.width / 2 ? 'before' : 'after' })
              }}
              onDrop={(event) => {
                const bounds = event.currentTarget.getBoundingClientRect()
                dropColumn(event, index, event.clientX < bounds.left + bounds.width / 2 ? 'before' : 'after')
              }}
            >
            <div className="timeline-table__column-heading">
              <button
                type="button"
                className={`timeline-column-grip${keyboardColumnKey === column.key ? ' is-grabbed' : ''}`}
                draggable
                aria-label={`Reorder ${column.label} column`}
                aria-pressed={keyboardColumnKey === column.key}
                title="Drag to reorder. Keyboard: press Space, then use arrow keys."
                onClick={(event) => event.preventDefault()}
                onKeyDown={(event) => handleColumnGripKeyDown(event, column.key)}
                onDragStart={(event) => {
                  event.stopPropagation()
                  event.dataTransfer.effectAllowed = 'move'
                  event.dataTransfer.setData('application/x-timeline-column', column.key)
                  setDraggedColumnKey(column.key)
                  setColumnDropTarget(null)
                }}
                onDragEnd={() => { setDraggedColumnKey(null); setColumnDropTarget(null) }}
              ><ColumnGripIcon /></button>
              {column.metadataKey
                ? <button className="metadata-sort" onClick={() => setMetadataSort((current) => current && current.key === column.metadataKey ? { key: column.metadataKey!, direction: current.direction === 1 ? -1 : 1 } : { key: column.metadataKey!, direction: 1 })}>{column.label}{metadataSort?.key === column.metadataKey ? metadataSort.direction === 1 ? ' ↑' : ' ↓' : ''}</button>
                : <span>{column.label}</span>}
              <button
                type="button"
                className={`timeline-column-freeze${index < frozenColumnCount ? ' is-frozen' : ''}${index === frozenColumnCount - 1 ? ' is-boundary' : ''}`}
                aria-label={index === frozenColumnCount - 1 ? `Unfreeze all columns through ${column.label}` : `Freeze columns through ${column.label}`}
                aria-pressed={index < frozenColumnCount}
                title={index === frozenColumnCount - 1 ? `Unfreeze the first ${frozenColumnCount} columns` : `Freeze the first ${index + 1} columns`}
                onClick={() => persistTablePreferences({ columnWidths, frozenColumnCount: index === frozenColumnCount - 1 ? 0 : index + 1, columnOrder })}
              ><FreezeIcon /></button>
            </div>
            <span className="timeline-column-resize" role="separator" aria-orientation="vertical" aria-label={`Resize ${column.label} column`} onPointerDown={(event) => beginColumnResize(event, column, index)} />
          </th>})}</tr></thead>
          <tbody>
            {!displayedRows.length && <tr className="timeline-table__empty"><td colSpan={columns.length + 1}>{userFilterIds.length ? 'No activities match the selected people.' : 'No activities to show.'}</td></tr>}
            {displayedRows.map((row) => {
              const task = tasks.get(row.item.task_id)
              const assigned = snapshot.assignments.filter((item) => item.task_id === row.item.task_id)
              const dependencies = (snapshot.timelineDependencies || []).filter((item) => item.successor_id === row.item.id)
              const deliverables = (snapshot.taskDeliverables || []).filter((item) => item.task_id === row.item.task_id).sort((a, b) => a.sort_order - b.sort_order || a.id.localeCompare(b.id))
              if (!task) return null
              const siblings = rows.filter((candidate) => candidate.parentId === row.parentId)
              const siblingIndex = siblings.findIndex((candidate) => candidate.id === row.id)
              const displayedItem = visibleScheduleById.get(row.item.id) || row.item
              const laneLayout = laneLayoutById.get(displayedItem.lane_id)
              const barHeight = activityHeight(laneLayout?.lane.base_height)
              const canvasCenterX = xFromDate(renderedRange.start, row.item.start_date, dayWidth) + (task.is_milestone ? dayWidth / 2 : inclusiveDays(row.item.start_date, row.item.finish_date) * dayWidth / 2)
              const canvasCenterY = (laneLayout?.y || TIMELINE_GEOMETRY.headerHeight) + Math.max(7, Math.round(((laneLayout?.lane.base_height || 56) - barHeight) / 2)) + displayedItem.stack_index * (barHeight + TIMELINE_GEOMETRY.stackGap) + barHeight / 2
              const rowSelected = selectedIds.has(row.id)
              const dateWarnings = (task.metadata_values?._costruct_date_warnings || {}) as { start?: boolean; finish?: boolean }
              const dropClass = dropTarget?.markerId === row.id ? `wbs-drop-${dropTarget.edge}` : ''
              const contextOnly = resolvedView.contextRowIds.has(row.id)
              return <tr key={row.id} tabIndex={-1} aria-selected={rowSelected} data-timeline-item-id={row.item.id} data-filter-context={contextOnly || undefined} data-canvas-center-x={canvasCenterX} data-canvas-center-y={canvasCenterY} className={`${rowSelected ? 'selected-row' : ''} ${contextOnly ? 'timeline-table__row--filter-context' : ''} ${draggedRows.includes(row.id) ? 'dragging-row' : ''} ${dropClass}`.trim()} onClick={(event) => onSelectItem(row.id, event.ctrlKey || event.metaKey)} onContextMenu={canEdit ? (event) => {
                event.preventDefault()
                event.stopPropagation()
                setCreationMenu({ x: Math.min(event.clientX, window.innerWidth - 210), y: Math.min(event.clientY, window.innerHeight - 140), anchorTimelineTaskId: row.id })
              } : undefined} draggable={false} onDragOver={(event) => {
                if (!structuralEditingEnabled || !draggedRows.length) return
                event.preventDefault()
                event.dataTransfer.dropEffect = 'move'
                setDropTarget(rowDropAtPointer(event, row.id))
              }} onDrop={(event) => {
                if (!structuralEditingEnabled || !draggedRows.length) return
                event.preventDefault()
                event.stopPropagation()
                commitRowDrop(rowDropAtPointer(event, row.id))
              }}>
                <td className="timeline-row-handle-cell"><button type="button" className="timeline-row-grip"
                  aria-label={`Drag ${task.title} row`} disabled={!structuralEditingEnabled}
                  title={structuralEditingEnabled ? 'Drag to move row. Outside its parent’s group, the row moves to root level. Alt + ↑ / ↓ also moves the row.' : 'Row movement requires an editable, unfiltered outline view.'}
                  draggable={structuralEditingEnabled}
                  onClick={(event) => event.stopPropagation()}
                  onDragStart={(event) => {
                    if (!structuralEditingEnabled) { event.preventDefault(); return }
                    event.stopPropagation()
                    const movingIds = rowSelected && selectedIds.size > 1 && onWbsBulkMove
                      ? displayedRows.filter((candidate) => selectedIds.has(candidate.id)).map((candidate) => candidate.id)
                      : [row.id]
                    event.dataTransfer.effectAllowed = 'move'
                    event.dataTransfer.setData('application/x-timeline-rows', JSON.stringify(movingIds))
                    event.dataTransfer.setData('text/plain', movingIds[0])
                    event.dataTransfer.setDragImage(event.currentTarget.closest('tr')!, 16, 16)
                    setCreationMenu(null)
                    setDraggedRows(movingIds)
                  }}
                  onDragEnd={() => { setDraggedRows([]); setDropTarget(null) }}
                  onKeyDown={(event) => {
                    if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return
                    event.preventDefault()
                    event.stopPropagation()
                    const index = displayedRows.findIndex((candidate) => candidate.id === row.id)
                    const target = displayedRows[index + (event.key === 'ArrowUp' ? -1 : 1)]
                    if (target) commitRowDrop(planRowDrop(rows, displayedRows, [row.id], target.id, event.key === 'ArrowUp' ? 'before' : 'after'))
                  }}
                ><ColumnGripIcon /></button></td>
                {columns.map((column, columnIndex) => {
                  if (column.key === 'outline') return <td key={column.key} {...columnCellProps(columnIndex, 'outline-cell')}>
                    <div className="outline-cell__content" style={{ paddingLeft: row.depth * 16 }}>
                      <span className="tree-toggle-slot">
                        {!userFilterIds.length && hasChildren.has(row.id) && canToggleWbsBranch(row.depth, hierarchyFilter) && <button className="tree-toggle" aria-label={`${expanded.has(row.id) ? 'Collapse' : 'Expand'} ${task.title}`} onClick={() => {
                          const next = new Set(expanded)
                          next.has(row.id) ? next.delete(row.id) : next.add(row.id)
                          void onExpandedChange([...next], hierarchyFilter)
                        }}>{expanded.has(row.id) ? '▾' : '▸'}</button>}
                      </span>
                      <span className="outline-code">{row.code}</span>
                      {structuralEditingEnabled && <span className="wbs-row-actions" aria-label={`Hierarchy controls for ${task.title}`}>
                        <button disabled={siblingIndex === 0} title="Move up" aria-label={`Move ${task.title} up`} onClick={() => siblingIndex > 0 && void onWbsMove(row.id, siblings[siblingIndex - 1].id, 'before')}><WbsActionIcon path="M12 19V5m0 0-5 5m5-5 5 5" /></button>
                        <button disabled={siblingIndex >= siblings.length - 1} title="Move down" aria-label={`Move ${task.title} down`} onClick={() => siblingIndex < siblings.length - 1 && void onWbsMove(row.id, siblings[siblingIndex + 1].id, 'after')}><WbsActionIcon path="M12 5v14m0 0-5-5m5 5 5-5" /></button>
                        <button disabled={siblingIndex === 0} title="Indent under previous sibling" aria-label={`Indent ${task.title} under previous sibling`} onClick={() => siblingIndex > 0 && void onWbsMove(row.id, siblings[siblingIndex - 1].id, 'indent')}><WbsActionIcon path="M5 6h14M5 18h14M8 12h9m0 0-3-3m3 3-3 3" /></button>
                        <button disabled={!row.parentId} title="Outdent one level" aria-label={`Outdent ${task.title} one level`} onClick={() => row.parentId && void onWbsMove(row.id, row.parentId, 'outdent')}><WbsActionIcon path="M5 6h14M5 18h14M16 12H7m0 0 3-3m-3 3 3 3" /></button>
                      </span>}
                    </div>
                  </td>
                  if (column.key === 'activity') return <td key={column.key} {...columnCellProps(columnIndex)}><input key={`${task.id}:${task.title}`} aria-label={`Activity ${row.code}`} defaultValue={task.title} disabled={!canEdit} onBlur={(event) => canEdit && event.target.value !== task.title && void onTaskPatch(task.id, { title: event.target.value })} /></td>
                  if (column.key === 'type') return <td key={column.key} {...columnCellProps(columnIndex)}><select aria-label={`Type for ${task.title}`} value={task.is_milestone ? 'milestone' : 'standard'} disabled={!canEdit} onChange={(event) => void onTaskPatch(task.id, { is_milestone: event.target.value === 'milestone' })}><option value="standard">Standard</option><option value="milestone">Milestone</option></select></td>
                  if (column.key === 'lane') return <td key={column.key} {...columnCellProps(columnIndex)}><select aria-label={`Lane for ${task.title}`} title={row.parentId ? 'Nested activities inherit their parent lane' : 'Change lane'} disabled={!canEdit || Boolean(row.parentId)} value={row.item.lane_id} onChange={(event) => void onSchedulePatch(row.item, { lane_id: event.target.value })}>{lanes.map((lane) => <option key={lane.id} value={lane.id}>{lane.label}</option>)}</select></td>
                  if (column.key === 'start') return <td key={column.key} {...columnCellProps(columnIndex, dateWarnings.start ? 'timeline-date-warning' : '')}><TimelineDateInput label={`Start for ${task.title}`} value={row.item.start_date} disabled={!canEdit} onCommit={(startDate) => {
                    void onSchedulePatch(row.item, { start_date: startDate })
                    if (dateWarnings.start) {
                      const nextWarnings = { ...dateWarnings, start: false }
                      void onTaskPatch(task.id, { metadata_values: { ...task.metadata_values, _costruct_date_warnings: nextWarnings } })
                    }
                  }} />{dateWarnings.start && <span className="timeline-date-warning-badge" role="img" aria-label={`Start date warning for ${task.title}`} title="No start date was supplied and no ancestor had a start date. Enter a start date to resolve this warning.">!</span>}</td>
                  if (column.key === 'finish') return <td key={column.key} {...columnCellProps(columnIndex, dateWarnings.finish ? 'timeline-date-warning' : '')}><TimelineDateInput label={`Finish for ${task.title}`} value={row.item.finish_date} disabled={!canEdit} onCommit={(finishDate) => {
                    void onSchedulePatch(row.item, { finish_date: finishDate })
                    if (dateWarnings.finish) {
                      const nextWarnings = { ...dateWarnings, finish: false }
                      void onTaskPatch(task.id, { metadata_values: { ...task.metadata_values, _costruct_date_warnings: nextWarnings } })
                    }
                  }} />{dateWarnings.finish && <span className="timeline-date-warning-badge" role="img" aria-label={`Finish date warning for ${task.title}`} title="No end date was supplied and no ancestor had a start date. Enter an end date to resolve this warning.">!</span>}</td>
                  if (column.key === 'status') return <td key={column.key} {...columnCellProps(columnIndex)}><select aria-label={`Status for ${task.title}`} value={task.status} disabled={!canEdit} onChange={(event) => {
                    if (event.target.value === 'blocked' && task.status !== 'blocked') setNotesDialog({ taskId: task.id, intent: 'block' })
                    else void onTaskPatch(task.id, { status: event.target.value })
                  }}><option value="not_started">Not started</option><option value="in_progress">In progress</option><option value="blocked">Blocked</option><option value="complete">Complete</option></select></td>
                  if (column.key === 'notes') {
                    const description = task.description.trim()
                    const blockerLine = task.status === 'blocked' ? blockerFirstLine(description) : ''
                    const missingBlockerReason = task.status === 'blocked' && !blockerLine
                    const display = blockerLine || description || (missingBlockerReason ? 'BLOCKED — reason missing · Add' : canEdit ? 'Add notes' : 'No notes')
                    const label = description ? `Open notes for ${task.title}: ${description}` : missingBlockerReason ? `Reason missing for blocked activity ${task.title}; open notes` : `Open notes for ${task.title}`
                    return <td key={column.key} {...columnCellProps(columnIndex, `timeline-notes-cell${task.status === 'blocked' ? ' timeline-notes-cell--blocked' : ''}${missingBlockerReason ? ' timeline-notes-cell--missing' : ''}`)}><button
                      type="button"
                      className="timeline-notes-preview"
                      aria-label={label}
                      title={description || (missingBlockerReason ? 'This blocked activity does not have an explanation yet.' : 'No notes')}
                      onClick={(event) => { event.stopPropagation(); setNotesDialog({ taskId: task.id, intent: task.status === 'blocked' ? 'blocked-notes' : 'notes' }) }}
                    >{missingBlockerReason && <span aria-hidden="true">!</span>}<b className={blockerLine ? 'timeline-notes-blocker-line' : undefined}>{display}</b></button></td>
                  }
                  if (column.key === 'progress') return <td key={column.key} {...columnCellProps(columnIndex)}><input aria-label={`Progress for ${task.title}`} className="progress-input" type="number" min="0" max="100" value={task.progress} disabled={!canEdit} onChange={(event) => void onTaskPatch(task.id, { progress: Number(event.target.value) })} /></td>
                  if (column.key === 'assignments') return <td key={column.key} {...columnCellProps(columnIndex)}>{assigned.length ? <button
                    type="button"
                    className="assignment-cell"
                    data-assignment-trigger
                    aria-label={`Show all ${assigned.length} assignments for ${task.title}`}
                    aria-expanded={assignmentPopover?.taskId === task.id}
                    aria-controls={`assignment-popover-${task.id}`}
                    onClick={(event) => toggleAssignmentPopover(event, task)}
                  >
                    <span className="assignment-chip-list"><AssignmentChip assignment={assigned[0]} projectUsers={projectUsers} /></span>
                    {assigned.length > 1 && <span className="assignment-overflow-count">+{assigned.length - 1} more</span>}
                    <span className="assignment-disclosure" aria-hidden="true">▾</span>
                  </button> : canEdit ? <button className="assignment-cell assignment-cell--empty" onClick={(event) => { event.stopPropagation(); void chooseAssignment(task.id) }}>+ Assign</button> : <span>Unassigned</span>}</td>
                  if (column.key === 'dependencies') return <td key={column.key} {...columnCellProps(columnIndex)}><button className="dependency-cell" aria-label={`Manage dependencies for ${task.title}`} disabled={!canEdit} onClick={() => onManageDependencies(row.item.id)}>{dependencies.length ? `${dependencies.length} ${dependencies.length === 1 ? 'dependency' : 'dependencies'}` : canEdit ? '+ Add' : 'None'}</button></td>
                  if (column.key === 'deliverables') return <td key={column.key} {...columnCellProps(columnIndex, 'deliverables-cell')}>
                    {deliverables.length ? <div className="deliverable-chip-list" aria-label={`${deliverables.length} deliverables for ${task.title}`}>
                      {deliverables.slice(0, 2).map((deliverable) => <button
                        type="button"
                        key={deliverable.id}
                        className={`deliverable-chip deliverable-chip--${deliverable.status}`}
                        aria-label={`Open ${deliverable.title}; ${DELIVERABLE_KIND_LABELS[deliverable.kind]}; status ${deliverable.status}`}
                        onClick={(event) => {
                          event.stopPropagation()
                          if (deliverable.external_url && ['repository_file', 'ci_run', 'external_url'].includes(deliverable.kind)) window.open(deliverable.external_url, '_blank', 'noopener,noreferrer')
                          else onOpenDeliverable?.(deliverable)
                        }}
                      ><span>{deliverable.title}</span><small>{DELIVERABLE_KIND_LABELS[deliverable.kind]} · {deliverable.status}</small></button>)}
                      {deliverables.length > 2 && <button type="button" className="deliverable-overflow" aria-label={`Edit all ${deliverables.length} deliverables for ${task.title}`} onClick={(event) => { event.stopPropagation(); setDeliverablesTaskId(task.id) }}>+{deliverables.length - 2} more</button>}
                      {canEdit && <button type="button" className="deliverable-edit" aria-label={`Edit deliverables for ${task.title}`} onClick={(event) => { event.stopPropagation(); setDeliverablesTaskId(task.id) }}>Edit</button>}
                    </div> : canEdit ? <button type="button" className="deliverable-add" aria-label={`Add deliverable for ${task.title}`} onClick={(event) => { event.stopPropagation(); setDeliverablesTaskId(task.id) }}>＋ Add</button> : <span>None</span>}
                  </td>
                  if (column.metadataKey) return <td key={column.key} {...columnCellProps(columnIndex)}><input
                    aria-label={`${column.metadataKey} for ${task.title}`}
                    key={`${task.id}:${column.metadataKey}:${String(task.metadata_values?.[column.metadataKey] ?? '')}`}
                    defaultValue={String(task.metadata_values?.[column.metadataKey] ?? '')}
                    disabled={!canEdit}
                    onBlur={(event) => canEdit && event.target.value !== String(task.metadata_values?.[column.metadataKey!] ?? '') && void onTaskPatch(task.id, { metadata_values: { ...task.metadata_values, [column.metadataKey!]: event.target.value } })}
                  /></td>
                  return null
                })}
              </tr>
            })}
          </tbody>
        </table>
      </div>
    </section>
  )

  const table = content
  const popoverAssignments = assignmentPopover ? snapshot.assignments.filter((item) => item.task_id === assignmentPopover.taskId) : []
  const groupedPopoverAssignments = RESPONSIBILITY_ORDER
    .map((responsibility) => ({ responsibility, assignments: popoverAssignments.filter((item) => item.responsibility === responsibility) }))
    .filter((group) => group.assignments.length)
  const otherPopoverAssignments = popoverAssignments.filter((item) => !RESPONSIBILITY_ORDER.includes(item.responsibility))

  const assignmentOverlay = assignmentPopover && popoverAssignments.length ? createPortal(<div
    ref={assignmentPopoverRef}
    id={`assignment-popover-${assignmentPopover.taskId}`}
    className="assignment-popover"
    data-assignment-popover
    role="dialog"
    aria-label={`Assignments for ${assignmentPopover.taskTitle}`}
    style={{ top: assignmentPopover.top, left: assignmentPopover.left }}
  >
    <header>
      <div><span>Assignments</span><strong>{assignmentPopover.taskTitle}</strong></div>
      <button type="button" aria-label="Close assignments" onClick={() => setAssignmentPopover(null)}>×</button>
    </header>
    <div className="assignment-popover__content">
      {[...groupedPopoverAssignments, ...(otherPopoverAssignments.length ? [{ responsibility: 'other', assignments: otherPopoverAssignments }] : [])].map((group) => {
        const presentation = RESPONSIBILITY_BADGES[group.responsibility] || { code: '?', label: 'Other' }
        return <section className={`assignment-popover__group assignment-popover__group--${group.responsibility}`} key={group.responsibility}>
          <h3><b aria-label={`${presentation.label} group`} title={presentation.label}>{presentation.code}</b><span>{presentation.label}</span><small>{group.assignments.length}</small></h3>
          <ul>{group.assignments.map((item) => {
            const { needsEmail } = assignmentDetails(item, projectUsers)
            const projectUser = item.user_id ? projectUsers.find((candidate) => candidate.user_id === item.user_id) : undefined
            return <li key={item.id}>
              <span>{item.subject_label}</span>
              <span className="assignment-popover__member-actions">
                {needsEmail && <span className="assignment-popover__email-warning" role="status" aria-label={`${item.subject_label} needs an email address`} title={`${item.subject_label} does not have an email address. Add one from Project users to resolve this warning.`}><i aria-hidden="true">!</i>Email required</span>}
                {needsEmail && projectUser && onEditProjectUser && <button type="button" className="assignment-popover__email-action" onClick={() => { setAssignmentPopover(null); void onEditProjectUser(projectUser) }}>Add email</button>}
                {canEdit && onAssignmentRemove && <button type="button" className="assignment-popover__remove" aria-label={`Remove ${presentation.label} assignment for ${item.subject_label}`} title="Remove assignment" onClick={() => void removeAssignment(item)}>×</button>}
              </span>
            </li>
          })}</ul>
        </section>
      })}
    </div>
    <footer>
      <span>{popoverAssignments.length} {popoverAssignments.length === 1 ? 'person' : 'people'} assigned</span>
      {canEdit && <button type="button" onClick={() => { const taskId = assignmentPopover.taskId; setAssignmentPopover(null); void chooseAssignment(taskId) }}>＋ Add assignment</button>}
    </footer>
  </div>, document.body) : null

  const deliverablesTask = deliverablesTaskId ? snapshot.tasks.find((task) => task.id === deliverablesTaskId) : undefined
  const notesTask = notesDialog ? snapshot.tasks.find((task) => task.id === notesDialog.taskId) : undefined
  const creationOverlay = creationMenu ? createPortal(<div ref={creationMenuRef} className="workspace-resource-context-menu timeline-task-creation-menu" role="menu" aria-label="Timeline task creation" style={{ left: creationMenu.x, top: creationMenu.y }}>
    {creationMenu.anchorTimelineTaskId ? <>
      <button type="button" role="menuitem" onClick={() => runCreation('table', creationMenu.anchorTimelineTaskId, 'before')}>Add new task above</button>
      <button type="button" role="menuitem" onClick={() => runCreation('table', creationMenu.anchorTimelineTaskId, 'after')}>Add new task below</button>
      {onDeleteRow && canEdit && <button type="button" role="menuitem" className="timeline-row-delete" onClick={() => { const id = creationMenu.anchorTimelineTaskId!; setCreationMenu(null); void onDeleteRow(id) }}>Delete row</button>}
    </> : <button type="button" role="menuitem" onClick={() => runCreation('table', selectedCreationAnchor, selectedCreationAnchor ? 'after' : undefined)}>Add new task</button>}
  </div>, document.body) : null

  const menuLane = laneMenu && lanes.find((lane) => lane.id === laneMenu.laneId)
  const laneOverlay = menuLane ? createPortal(<div ref={laneMenuRef} className="workspace-resource-context-menu timeline-lane-context-menu" role="menu" aria-label={`Lane actions for ${menuLane.label}`} style={{ left: laneMenu!.x, top: laneMenu!.y }}>
    <button type="button" role="menuitem" onClick={() => { setLaneMenu(null); void editLaneLabel(menuLane) }}>Edit lane label</button>
    <button type="button" role="menuitem" disabled={lanes.length <= 1 || !onRemoveLane} onClick={() => { setLaneMenu(null); void onRemoveLane?.(menuLane) }}>Remove lane</button>
  </div>, document.body) : null

  return <>{table}{creationOverlay}{laneOverlay}{lanesOpen && canEdit && <TimelineLanesModal lanes={lanes} onAdd={onAddLane} onRename={(lane, label) => onLanePatch(lane.id, { label })} onReorder={(lane, target, position) => onLaneReorder ? onLaneReorder(lane, target, position) : Promise.resolve()} onRemove={(lane) => onRemoveLane ? onRemoveLane(lane) : Promise.resolve()} canRemove={!!onRemoveLane} onClose={() => setLanesOpen(false)} />}{assignmentOverlay}{notesTask && notesDialog && <TaskNotesDialog
    key={`${notesTask.id}:${notesDialog.intent}:${notesTask.description}`}
    task={notesTask}
    canEdit={canEdit}
    intent={notesDialog.intent}
    onClose={() => setNotesDialog(null)}
    onSave={(description) => onTaskPatch(notesTask.id, notesDialog.intent === 'block' ? { status: 'blocked', description } : { description })}
  />}{deliverablesTask && <DeliverablesEditor
    task={deliverablesTask}
    deliverables={(snapshot.taskDeliverables || []).filter((item) => item.task_id === deliverablesTask.id)}
    resourceOptions={deliverableResourceOptions}
    resourcesLoading={deliverableResourcesLoading}
    resourcesError={deliverableResourcesError}
    onReloadResources={onLoadDeliverableResources}
    onClose={() => setDeliverablesTaskId(null)}
    onSave={(deliverables) => onDeliverablesSave ? onDeliverablesSave(deliverablesTask, deliverables) : Promise.resolve()}
  />}{exportOpen && <TimelineExportModal
    timelineName={timeline.name}
    onClose={() => setExportOpen(false)}
    onExport={(settings) => {
      exportTimelineXlsx(timeline.name, schedules, snapshot.tasks, lanes, snapshot.assignments, snapshot.timelineDependencies.filter((item) => item.timeline_id === timeline.id), settings, snapshot.taskDeliverables || [])
      setExportOpen(false)
    }}
  />}{importState && <TimelineImportWizard
    fileName={importState.fileName}
    inspection={importState.inspection}
    onClose={() => setImportState(null)}
    onPreview={(rows, strategy, clientRequestId, deliverables, deliverablesMode, contract) => onImportTimeline!(rows, true, clientRequestId, strategy, deliverables, deliverablesMode, contract)}
    onImport={(rows, strategy, clientRequestId, deliverables, deliverablesMode, contract) => onImportTimeline!(rows, false, clientRequestId, strategy, deliverables, deliverablesMode, contract)}
  />}</>
}
