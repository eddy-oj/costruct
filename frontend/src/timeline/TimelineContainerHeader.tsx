import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { BoardSnapshot, ProjectUser, Timeline, TimelineGridFrequency, TimelineGridPreference, TimelineHierarchyFilter, TimelineSortMode } from '../types'
import { resolveRange } from './geometry'
import { formatTimelineDate } from './dateFormat'
import { buildWbsRows } from './wbs'
import { api } from '../api'
import { TimelineSettingPopover } from './TimelineSettingPopover'
import { timelineLaneTreeRows } from './laneHierarchy'

const TimelineRangeModal = lazy(() => import('./TimelineRangeModal').then((module) => ({ default: module.TimelineRangeModal })))

interface Props {
  snapshot: BoardSnapshot
  timeline: Timeline
  hierarchyFilter: TimelineHierarchyFilter
  projectUsers?: ProjectUser[]
  userFilterIds?: string[]
  sortMode?: TimelineSortMode
  gridFrequency: TimelineGridPreference
  effectiveGridFrequency: TimelineGridFrequency
  sharedHierarchyFilter?: TimelineHierarchyFilter
  sharedGridFrequency?: TimelineGridPreference
  personalOverrides?: { hierarchy: boolean; grid: boolean }
  hasPersonalRange: boolean
  canEditSharedRange: boolean
  onHierarchyFilter: (filter: TimelineHierarchyFilter, scope: 'personal' | 'project') => Promise<void>
  onUserFilter?: (userIds: string[]) => Promise<void>
  onSortMode?: (sortMode: TimelineSortMode) => Promise<void>
  onGridFrequency: (frequency: TimelineGridPreference, scope: 'personal' | 'project') => Promise<void>
  onResetDisplayPreference?: (setting: 'hierarchy' | 'grid') => Promise<void>
  onVisibleRange: (scope: 'personal' | 'project', start: string, finish: string) => Promise<void>
  onResetPersonalRange: () => Promise<void>
  onMaximiseView: () => void
  canRename?: boolean
  onRename?: (name: string) => Promise<boolean>
}

const MaximiseIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5M4 9l6-6M20 9l-6-6M4 15l6 6M20 15l-6 6" /></svg>

export function TimelineContainerHeader({ snapshot, timeline, hierarchyFilter, projectUsers = [], userFilterIds = [], sortMode = 'outline', gridFrequency, effectiveGridFrequency, sharedHierarchyFilter = 'all', sharedGridFrequency = 'auto', personalOverrides = { hierarchy: false, grid: false }, hasPersonalRange, canEditSharedRange, onHierarchyFilter, onUserFilter, onSortMode, onGridFrequency, onResetDisplayPreference, onVisibleRange, onResetPersonalRange, onMaximiseView, canRename, onRename }: Props) {
  const [rangeOpen, setRangeOpen] = useState(false)
  const [peopleQuery, setPeopleQuery] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [nameDraft, setNameDraft] = useState(timeline.name)
  const [renameBusy, setRenameBusy] = useState(false)
  const [displayName, setDisplayName] = useState(timeline.name)
  const [renameError, setRenameError] = useState('')
  const cancelRename = useRef(false)
  useEffect(() => {
    setDisplayName(timeline.name)
    if (!renaming) setNameDraft(timeline.name)
    // Renaming deliberately stays local until the next canonical name arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeline.name])
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id)
  const laneOrder = snapshot.lanes.filter((lane) => lane.timeline_id === timeline.id).sort((a, b) => a.sort_order - b.sort_order).map((lane) => lane.id)
  const hierarchyDepth = Math.max(1, ...buildWbsRows(schedules, laneOrder).map((row) => row.depth + 1))
  const milestoneIds = new Set(snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id))
  const range = resolveRange(timeline, schedules, milestoneIds)
  const timelineTaskIds = new Set(schedules.map((item) => item.task_id))
  const assignedUserIds = new Set(snapshot.assignments.filter((assignment) => timelineTaskIds.has(assignment.task_id) && assignment.user_id).map((assignment) => assignment.user_id!))
  const assignedUsers = projectUsers.filter((user) => assignedUserIds.has(user.user_id)).sort((left, right) => left.display_name.localeCompare(right.display_name))
  const visiblePeople = assignedUsers.filter((user) => `${user.display_name} ${user.email}`.toLocaleLowerCase().includes(peopleQuery.trim().toLocaleLowerCase()))
  const matchingTaskIds = new Set(snapshot.assignments.filter((assignment) => assignment.user_id && userFilterIds.includes(assignment.user_id)).map((assignment) => assignment.task_id))
  const matchingCount = userFilterIds.length ? schedules.filter((item) => matchingTaskIds.has(item.task_id)).length : schedules.length
  const timelineLanes = snapshot.lanes.filter((lane) => lane.timeline_id === timeline.id)
  const laneDepth = Math.max(1, ...timelineLaneTreeRows(timelineLanes).map((row) => row.depth + 1))
  const hierarchyOptions = [
    ...Array.from({ length: laneDepth }, (_, index) => ({
      value: `level:-${index + 1}`,
      label: index === 0 ? 'Level -1 · Root lanes' : `Level -${index + 1} · Nested lanes`,
    })),
    ...Array.from({ length: hierarchyDepth }, (_, index) => ({
      value: `level:${index + 1}`,
      label: index === 0 ? 'Root level · Root tasks' : `Level ${index} · Task hierarchy`,
    })),
    { value: 'all', label: 'All lanes and tasks' },
  ]
  const gridOptions = [
    { value: 'auto', label: 'Auto' },
    { value: 'daily', label: 'Daily' },
    { value: 'weekly', label: 'Weekly' },
    { value: 'fortnightly', label: '2-weekly' },
    { value: 'monthly', label: 'Monthly' },
  ]
  const hierarchyLabel = hierarchyOptions.find((option) => option.value === hierarchyFilter)?.label || hierarchyFilter
  const gridLabel = gridFrequency === 'auto'
    ? `Auto · ${effectiveGridFrequency}`
    : gridOptions.find((option) => option.value === gridFrequency)?.label || gridFrequency

  const toggleUser = (userId: string) => {
    const next = userFilterIds.includes(userId) ? userFilterIds.filter((id) => id !== userId) : [...userFilterIds, userId]
    void onUserFilter?.(next)
  }

  const finishRename = async () => {
    if (cancelRename.current) { cancelRename.current = false; setNameDraft(displayName); setRenaming(false); return }
    const name = nameDraft.trim()
    if (!name || name === displayName) { setNameDraft(displayName); setRenaming(false); return }
    setRenameBusy(true)
    setRenameError('')
    let saved = false
    try {
      if (onRename) saved = await onRename(name)
      else { await api.patchTimeline(timeline.id, { name }); saved = true }
    } catch (caught) { setRenameError((caught as Error).message) }
    setRenameBusy(false)
    if (saved) setDisplayName(name)
    else setNameDraft(displayName)
    setRenaming(false)
  }
  const canEditName = canRename ?? snapshot.access?.board === 'edit'

  return <>
    <header className="timeline-container-header" aria-label="Timeline container header">
      <div className="timeline-container-header__identity">
        {renaming ? <input
          className="timeline-container-header__name-input" aria-label="Timeline title" value={nameDraft} maxLength={200} autoFocus disabled={renameBusy}
          onPointerDown={(event) => event.stopPropagation()} onChange={(event) => setNameDraft(event.target.value)} onBlur={() => void finishRename()}
          onKeyDown={(event) => {
            if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur() }
            if (event.key === 'Escape') { event.preventDefault(); cancelRename.current = true; event.currentTarget.blur() }
          }}
        /> : canEditName ? <button type="button" className="timeline-container-header__name" title="Double-click to rename timeline"
          onPointerDown={(event) => event.stopPropagation()} onDoubleClick={(event) => { event.stopPropagation(); setRenameError(''); setNameDraft(displayName); setRenaming(true) }}
        ><strong>{displayName}</strong></button> : <strong>{displayName}</strong>}
        {renameError && <span className="timeline-container-header__rename-error" role="alert" title={renameError}>Rename failed</span>}
        <span>{userFilterIds.length ? `${matchingCount} of ${schedules.length} activities` : `${schedules.length} activities`}</span>
      </div>
      <div className="timeline-container-header__controls">
        <details className="timeline-people-filter">
          <summary aria-label="Filter timeline by people"><span>People</span><strong>{userFilterIds.length ? `${userFilterIds.length} selected` : 'All users'}</strong></summary>
          <div className="timeline-people-filter__popover">
            <header><strong>Assigned people</strong>{Boolean(userFilterIds.length) && <button type="button" onClick={() => void onUserFilter?.([])}>Clear</button>}</header>
            {assignedUsers.length > 6 && <input aria-label="Search assigned people" value={peopleQuery} onChange={(event) => setPeopleQuery(event.target.value)} placeholder="Search people" />}
            <div role="group" aria-label="People assigned to timeline activities">
              {visiblePeople.map((user) => <label key={user.user_id}>
                <input type="checkbox" checked={userFilterIds.includes(user.user_id)} onChange={() => toggleUser(user.user_id)} />
                <span><strong>{user.display_name}</strong><small>{user.email}</small></span>
              </label>)}
              {!visiblePeople.length && <p>{assignedUsers.length ? 'No people match your search.' : 'No project users are assigned on this timeline.'}</p>}
            </div>
          </div>
        </details>
        <label>
          <span>Sort by</span>
          <select aria-label="Timeline sort order" value={sortMode} onChange={(event) => void onSortMode?.(event.target.value as TimelineSortMode)}>
            <option value="outline">Outline</option>
            <option value="start_asc">Date · earliest first</option>
            <option value="start_desc">Date · latest first</option>
          </select>
        </label>
        <TimelineSettingPopover
          label="Hierarchy" valueLabel={hierarchyLabel} value={hierarchyFilter} options={hierarchyOptions}
          shared={sharedHierarchyFilter} canShare={canEditSharedRange} hasPersonalOverride={personalOverrides.hierarchy}
          onApply={(value, scope) => onHierarchyFilter(value as TimelineHierarchyFilter, scope)}
          onUseShared={() => onResetDisplayPreference?.('hierarchy') || Promise.resolve()}
          ariaPrefix="Timeline"
        />
        <button type="button" aria-label="Timeline date range" onClick={() => setRangeOpen(true)}>
          <span>Date range{hasPersonalRange ? ' · Only me' : ''}</span>
          <strong>{formatTimelineDate(range.start)} – {formatTimelineDate(range.finish)}</strong>
        </button>
        <TimelineSettingPopover
          label="Grid" valueLabel={gridLabel} value={gridFrequency} options={gridOptions}
          shared={sharedGridFrequency} canShare={canEditSharedRange} hasPersonalOverride={personalOverrides.grid}
          onApply={(value, scope) => onGridFrequency(value as TimelineGridPreference, scope)}
          onUseShared={() => onResetDisplayPreference?.('grid') || Promise.resolve()}
          ariaPrefix="Timeline"
        />
        <button type="button" className="timeline-maximise-control" aria-label="Maximise timeline and table" data-tooltip="Maximise timeline and table" onClick={onMaximiseView}><MaximiseIcon /></button>
      </div>
    </header>
    {rangeOpen && <Suspense fallback={null}><TimelineRangeModal range={range} hasPersonalRange={hasPersonalRange} canEditSharedRange={canEditSharedRange} onApply={onVisibleRange} onReset={onResetPersonalRange} onClose={() => setRangeOpen(false)} /></Suspense>}
  </>
}
