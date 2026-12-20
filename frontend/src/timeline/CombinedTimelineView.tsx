import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react'
import type {
  BoardSnapshot,
  CanvasNode,
  CombinedTimelineGrouping,
  CombinedTimelinePreference,
  Timeline,
  TimelineGridFrequency,
  TimelineGridPreference,
  TimelineHierarchyFilter,
  TimelineTask,
} from '../types'
import { formatTimelineDate } from './dateFormat'
import { addDays, automaticTimelineGridFrequency, isTimelineGridLine, TIMELINE_GRID_DAY_WIDTH } from './geometry'
import { CombinedTimelineControls } from './CombinedTimelineControls'
import { combinedTimelineApi } from './combinedTimelineApi'
import { combinedTimelineIds, combinedViewForNode, type CombinedTimelineActivityContext } from './combinedTimelineModel'
import type { CombinedTimelineActivityLink } from '../types'
import './CombinedTimelineView.css'

export { combinedTimelineIds, combinedViewForNode }
export type { CombinedTimelineActivityContext }

interface Props {
  node: CanvasNode
  snapshot: BoardSnapshot
  onGroupingChange: (grouping: CombinedTimelineGrouping) => void
  onToggleTimeline: (timelineId: string) => void
  onOpenTask: (timeline: Timeline, item: TimelineTask, context?: CombinedTimelineActivityContext) => void
  onScheduleChange?: (timeline: Timeline, item: TimelineTask, context: CombinedTimelineActivityContext, dates: { startDate: string; finishDate: string }) => void
  onManageSources?: () => void
  onMaximise?: () => void
  preference?: CombinedTimelinePreference
  canEditSharedSettings?: boolean
  onHierarchyChange?: (value: TimelineHierarchyFilter, scope: 'personal' | 'project') => Promise<void>
  onGridFrequencyChange?: (value: TimelineGridPreference, scope: 'personal' | 'project') => Promise<void>
  onVisibleRangeChange?: (scope: 'personal' | 'project', start: string, finish: string) => Promise<void>
  onResetPreference?: (setting: 'hierarchy' | 'grid' | 'date_range', scope: 'personal' | 'project') => Promise<void>
}

const DAY = 86_400_000
const SOURCE_COLOURS = ['#38bdf8', '#a78bfa', '#34d399', '#fbbf24', '#fb7185', '#22d3ee']

const utcDay = (value: string) => Date.parse(`${value}T00:00:00Z`)
const daysBetween = (start: string, finish: string) => Math.round((utcDay(finish) - utcDay(start)) / DAY)
const shiftDate = (value: string, days: number) => new Date(utcDay(value) + days * DAY).toISOString().slice(0, 10)
const maximum = (left: string, right: string) => left > right ? left : right
const minimum = (left: string, right: string) => left < right ? left : right
const COMBINED_PREFERENCE_EVENT = 'combined-timeline-preference-changed'

const defaultPreference = (view: ReturnType<typeof combinedViewForNode>): CombinedTimelinePreference | undefined => view ? ({
  viewId: view.id,
  hierarchyFilter: view.hierarchy_filter || 'level:1',
  gridFrequency: view.grid_frequency || 'auto',
  visibleRangeStart: view.range_start || null,
  visibleRangeEnd: view.range_end || null,
  sharedHierarchyFilter: view.hierarchy_filter || 'level:1',
  sharedGridFrequency: view.grid_frequency || 'auto',
  sharedRangeStart: view.range_start || null,
  sharedRangeEnd: view.range_end || null,
  personalOverrides: { hierarchy: false, grid: false, dateRange: false },
  revision: view.revision,
}) : undefined

function useCombinedPreference(view: ReturnType<typeof combinedViewForNode>) {
  const [preference, setPreference] = useState<CombinedTimelinePreference | undefined>(() => defaultPreference(view))
  useEffect(() => {
    let active = true
    setPreference(defaultPreference(view))
    if (view) void combinedTimelineApi.preferences(view.id).then((next) => { if (active) setPreference(next) }).catch(() => undefined)
    const changed = (event: Event) => {
      const detail = (event as CustomEvent<CombinedTimelinePreference>).detail
      if (detail?.viewId === view?.id) setPreference(detail)
    }
    window.addEventListener(COMBINED_PREFERENCE_EVENT, changed)
    return () => { active = false; window.removeEventListener(COMBINED_PREFERENCE_EVENT, changed) }
  }, [view?.id, view?.revision])
  return preference
}

const publishPreference = (preference: CombinedTimelinePreference) => {
  window.dispatchEvent(new CustomEvent(COMBINED_PREFERENCE_EVENT, { detail: preference }))
}

function CombinedActivityBar({ item, task, colour, groupName, rangeStart, rangeFinish, totalDays, dependencyCount, disabled, onOpen, onScheduleChange }: {
  item: TimelineTask
  task: BoardSnapshot['tasks'][number] | undefined
  colour: string
  groupName: string
  rangeStart: string
  rangeFinish: string
  totalDays: number
  dependencyCount: number
  disabled: boolean
  onOpen: () => void
  onScheduleChange?: (dates: { startDate: string; finishDate: string }) => void
}) {
  const [preview, setPreview] = useState<{ startDate: string; finishDate: string } | null>(null)
  const drag = useRef<{ pointerId: number; mode: 'move' | 'start' | 'finish'; originX: number; trackWidth: number; delta: number; dates: { startDate: string; finishDate: string } } | null>(null)
  const suppressClick = useRef(false)
  const dates = preview || { startDate: item.start_date, finishDate: item.finish_date }
  const visible = dates.finishDate >= rangeStart && dates.startDate <= rangeFinish
  const visibleStart = maximum(rangeStart, dates.startDate)
  const visibleFinish = minimum(rangeFinish, dates.finishDate)
  const left = (daysBetween(rangeStart, visibleStart) / totalDays) * 100
  const width = Math.max(0.8, ((daysBetween(visibleStart, visibleFinish) + 1) / totalDays) * 100)
  const style = { '--combined-bar-left': `${left}%`, '--combined-bar-width': `${width}%`, '--combined-source-colour': colour } as CSSProperties

  const updatePreview = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const state = drag.current
    const pointerId = Number(event.pointerId) || 0
    if (!state || state.pointerId !== pointerId) return
    const delta = Math.round(((event.clientX - state.originX) / Math.max(1, state.trackWidth)) * totalDays)
    if (delta === state.delta) return
    state.delta = delta
    if (state.mode === 'move') state.dates = { startDate: shiftDate(item.start_date, delta), finishDate: shiftDate(item.finish_date, delta) }
    else if (state.mode === 'start') state.dates = { startDate: shiftDate(item.start_date, Math.min(delta, daysBetween(item.start_date, item.finish_date))), finishDate: item.finish_date }
    else state.dates = { startDate: item.start_date, finishDate: shiftDate(item.finish_date, Math.max(delta, -daysBetween(item.start_date, item.finish_date))) }
    setPreview(state.dates)
  }

  const finishDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const state = drag.current
    const pointerId = Number(event.pointerId) || 0
    if (!state || state.pointerId !== pointerId) return
    drag.current = null
    if (pointerId) event.currentTarget.releasePointerCapture?.(pointerId)
    suppressClick.current = state.delta !== 0
    const next = state.dates
    setPreview(null)
    if (state.delta !== 0 && next) onScheduleChange?.(next)
  }

  if (!visible) return null
  return <>
    <button
      type="button"
      className={`combined-timeline-bar combined-timeline-bar--${task?.status || 'not_started'}${task?.is_milestone ? ' combined-timeline-bar--milestone' : ''}${preview ? ' combined-timeline-bar--dragging' : ''}`}
      style={style}
      disabled={disabled}
      onClick={() => {
        if (suppressClick.current) { suppressClick.current = false; return }
        onOpen()
      }}
      onPointerDown={(event) => {
        if (event.button !== 0 || disabled || !onScheduleChange) return
        const handle = (event.target as HTMLElement).dataset.resizeHandle
        drag.current = {
          pointerId: Number(event.pointerId) || 0,
          mode: handle === 'start' || handle === 'finish' ? handle : 'move',
          originX: event.clientX,
          trackWidth: event.currentTarget.parentElement?.getBoundingClientRect().width || 1,
          delta: 0,
          dates: { startDate: item.start_date, finishDate: item.finish_date },
        }
        if (event.pointerId) event.currentTarget.setPointerCapture?.(event.pointerId)
        event.preventDefault()
      }}
      onPointerMove={updatePreview}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      title={`${task?.title || 'Activity'} · ${dates.startDate} to ${dates.finishDate} · ${groupName}`}
    >
      {!task?.is_milestone && <span className="combined-timeline-bar__resize combined-timeline-bar__resize--start" data-resize-handle="start" aria-hidden="true" />}
      <span>{task?.is_milestone ? '◆ ' : ''}{task?.title || 'Activity'}</span>
      {!task?.is_milestone && <span className="combined-timeline-bar__resize combined-timeline-bar__resize--finish" data-resize-handle="finish" aria-hidden="true" />}
    </button>
    {!!dependencyCount && <i className="combined-timeline-dependencies" style={{ left: `${Math.min(98, left + width)}%` }} title={`${dependencyCount} source dependency ${dependencyCount === 1 ? 'link' : 'links'}`}>↳{dependencyCount}</i>}
  </>
}

function displayedActivities(node: CanvasNode, snapshot: BoardSnapshot) {
  const view = combinedViewForNode(node, snapshot)
  const legacyIds = combinedTimelineIds(node)
  const sources = view
    ? (snapshot.combinedTimelineSources || []).filter((item) => item.view_id === view.id).sort((a, b) => a.sort_order - b.sort_order)
    : legacyIds.map((timelineId, sortOrder) => ({ id: timelineId, view_id: '', timeline_id: timelineId, timeline_name: snapshot.timelines.find((item) => item.id === timelineId)?.name || 'Unavailable timeline', sort_order: sortOrder }))
  const links = view ? (snapshot.combinedTimelineActivityLinks || []).filter((item) => item.view_id === view.id) : []
  const schedules = new Map(snapshot.timelineTasks.map((item) => [item.id, item]))
  const timelines = new Map(snapshot.timelines.map((item) => [item.id, item]))
  const result: Array<{
    groupId: string
    groupName: string
    sourceTimeline: Timeline | null
    sourceItem: TimelineTask | null
    displayItem: TimelineTask
    link: CombinedTimelineActivityLink | null
    missing: boolean
    depth: number
  }> = []

  for (const source of sources) {
    const timeline = source.timeline_id ? timelines.get(source.timeline_id) || null : null
    const sourceItems = timeline ? snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id) : []
    const sourceLinks = links.filter((item) => item.source_timeline_id === source.timeline_id)
    if (view?.mode === 'copy') {
      for (const link of sourceLinks) {
        const copy = schedules.get(link.copy_timeline_task_id)
        if (!copy) continue
        result.push({
          groupId: source.timeline_id || source.id,
          groupName: timeline?.name || source.timeline_name,
          sourceTimeline: timeline,
          sourceItem: link.source_timeline_task_id ? schedules.get(link.source_timeline_task_id) || null : null,
          displayItem: copy,
          link,
          missing: !timeline,
          depth: 1,
        })
      }
      continue
    }
    for (const sourceItem of sourceItems) {
      const link = sourceLinks.find((item) => item.source_timeline_task_id === sourceItem.id) || null
      const override = link ? schedules.get(link.copy_timeline_task_id) : null
      result.push({
        groupId: timeline?.id || source.id,
        groupName: timeline?.name || source.timeline_name,
        sourceTimeline: timeline,
        sourceItem,
        displayItem: override || sourceItem,
        link,
        missing: !timeline,
        depth: 1,
      })
    }
  }
  if (view?.mode === 'copy') {
    for (const link of links.filter((item) => item.source_timeline_id === null)) {
      const copy = schedules.get(link.copy_timeline_task_id)
      if (copy) result.push({
        groupId: 'detached', groupName: 'Detached PMO work', sourceTimeline: null, sourceItem: null,
        displayItem: copy, link, missing: false, depth: 1,
      })
    }
  }
  for (const groupId of new Set(result.map((item) => item.groupId))) {
    const activities = result.filter((item) => item.groupId === groupId)
    const hierarchyItem = (activity: typeof activities[number]) => view?.mode === 'copy' ? activity.displayItem : activity.sourceItem || activity.displayItem
    const byId = new Map(activities.map((item) => [hierarchyItem(item).id, item]))
    const resolving = new Set<string>()
    const depth = (activity: typeof activities[number]): number => {
      const item = hierarchyItem(activity)
      if (activity.depth > 1 || !item.parent_id) return activity.depth
      if (resolving.has(item.id)) return 1
      resolving.add(item.id)
      const parent = byId.get(item.parent_id)
      activity.depth = parent ? depth(parent) + 1 : 1
      resolving.delete(item.id)
      return activity.depth
    }
    activities.forEach(depth)
  }
  return { view, sources, result, maximumDepth: Math.max(1, ...result.map((item) => item.depth)) }
}

export function CombinedTimelineHeader({ node, snapshot, onGroupingChange, onManageSources, onMaximise, preference, canEditSharedSettings = false, onHierarchyChange, onGridFrequencyChange, onVisibleRangeChange, onResetPreference }: Pick<Props, 'node' | 'snapshot' | 'onGroupingChange' | 'onManageSources' | 'onMaximise' | 'preference' | 'canEditSharedSettings' | 'onHierarchyChange' | 'onGridFrequencyChange' | 'onVisibleRangeChange' | 'onResetPreference'>) {
  const { view, sources, result, maximumDepth } = displayedActivities(node, snapshot)
  const loadedPreference = useCombinedPreference(view)
  const grouping = node.payload.grouping === 'none' ? 'none' : 'source'
  const mode = view?.mode || (node.payload.mode === 'copy' ? 'copy' : 'live')
  const overrideCount = result.filter((item) => item.link && view?.mode !== 'copy').length
  const today = new Date().toISOString().slice(0, 10)
  const automaticRange = result.length ? {
    start: result.reduce((value, item) => minimum(value, item.displayItem.start_date), result[0].displayItem.start_date),
    finish: result.reduce((value, item) => maximum(value, item.displayItem.finish_date), result[0].displayItem.finish_date),
  } : { start: today, finish: today }
  const effectivePreference: CombinedTimelinePreference = preference || loadedPreference || {
    viewId: view?.id || '',
    hierarchyFilter: view?.hierarchy_filter || 'level:1',
    gridFrequency: view?.grid_frequency || 'auto',
    visibleRangeStart: view?.range_start || null,
    visibleRangeEnd: view?.range_end || null,
    sharedHierarchyFilter: view?.hierarchy_filter || 'level:1',
    sharedGridFrequency: view?.grid_frequency || 'auto',
    sharedRangeStart: view?.range_start || null,
    sharedRangeEnd: view?.range_end || null,
    personalOverrides: { hierarchy: false, grid: false, dateRange: false },
    revision: view?.revision || 0,
  }
  return <header className="combined-timeline-header" aria-label="Combined timeline view header">
    <div className="combined-timeline-header__identity">
      <strong>{node.label.text || view?.name || 'Combined timeline'}</strong>
      <span>{result.length} activities · {sources.length} timelines</span>
      <div className="combined-timeline-header__badges">
        <i className={`combined-timeline-mode combined-timeline-mode--${mode}`} title={mode === 'copy' ? 'This PMO working copy changes only when a user edits it.' : 'Unchanged activities stay synchronised with their source timelines.'}>● {mode === 'copy' ? 'PMO working copy' : 'Live presentation'}</i>
        {overrideCount > 0 && <i className="combined-timeline-overrides">{overrideCount} local {overrideCount === 1 ? 'override' : 'overrides'}</i>}
      </div>
    </div>
    <div className="combined-timeline-header__actions">
      {view && onHierarchyChange && onGridFrequencyChange && onVisibleRangeChange && onResetPreference && <CombinedTimelineControls
        preference={effectivePreference} maximumDepth={maximumDepth} automaticRange={automaticRange}
        canEditShared={canEditSharedSettings} onHierarchy={onHierarchyChange} onGrid={onGridFrequencyChange}
        onRange={onVisibleRangeChange} onReset={onResetPreference}
      />}
      {view && !(onHierarchyChange && onGridFrequencyChange && onVisibleRangeChange && onResetPreference) && <CombinedTimelineControls
        preference={effectivePreference} maximumDepth={maximumDepth} automaticRange={automaticRange} canEditShared={canEditSharedSettings}
        onHierarchy={async (value, scope) => publishPreference(await combinedTimelineApi.updatePreference(view.id, { scope, setting: 'hierarchy', value, baseRevision: scope === 'project' ? effectivePreference.revision : undefined }))}
        onGrid={async (value, scope) => publishPreference(await combinedTimelineApi.updatePreference(view.id, { scope, setting: 'grid', value, baseRevision: scope === 'project' ? effectivePreference.revision : undefined }))}
        onRange={async (scope, start, finish) => publishPreference(await combinedTimelineApi.updatePreference(view.id, { scope, setting: 'date_range', start, finish, baseRevision: scope === 'project' ? effectivePreference.revision : undefined }))}
        onReset={async (setting, scope) => publishPreference(await combinedTimelineApi.updatePreference(view.id, { scope, setting, reset: true, baseRevision: scope === 'project' ? effectivePreference.revision : undefined }))}
      />}
      <label>
        <span>Group by</span>
        <select aria-label="Combined timeline grouping" value={grouping} onChange={(event) => onGroupingChange(event.target.value as CombinedTimelineGrouping)}>
          <option value="source">Source timeline</option>
          <option value="none">No grouping</option>
        </select>
      </label>
      {onManageSources && <button type="button" onClick={onManageSources}>Manage timelines</button>}
      {onMaximise && <button type="button" aria-label="Maximise combined timeline view" onClick={onMaximise}>Maximise</button>}
    </div>
  </header>
}

export function CombinedTimelineBody({ node, snapshot, onToggleTimeline, onOpenTask, onScheduleChange, preference }: Pick<Props, 'node' | 'snapshot' | 'onToggleTimeline' | 'onOpenTask' | 'onScheduleChange' | 'preference'>) {
  const { view, sources, result } = displayedActivities(node, snapshot)
  const loadedPreference = useCombinedPreference(view)
  const effectivePreference = preference || loadedPreference
  const tasks = new Map(snapshot.tasks.map((task) => [task.id, task]))
  const lanes = new Map(snapshot.lanes.map((lane) => [lane.id, lane]))
  const collapsed = new Set(Array.isArray(node.payload.collapsedTimelineIds) ? node.payload.collapsedTimelineIds.filter((value): value is string => typeof value === 'string') : [])
  const grouping = node.payload.grouping === 'none' ? 'none' : 'source'
  const hierarchyFilter = effectivePreference?.hierarchyFilter || view?.hierarchy_filter || 'level:1'
  const visibleDepth = hierarchyFilter === 'all' ? null : Math.max(1, Number(hierarchyFilter.slice(6)) || 1)
  const visibleResult = visibleDepth === null ? result : result.filter((item) => item.depth <= visibleDepth)
  const fallbackDate = new Date().toISOString().slice(0, 10)
  const automaticStart = result.length ? result.reduce((value, item) => minimum(value, item.displayItem.start_date), result[0].displayItem.start_date) : fallbackDate
  const automaticFinish = result.length ? result.reduce((value, item) => maximum(value, item.displayItem.finish_date), result[0].displayItem.finish_date) : fallbackDate
  const start = effectivePreference?.visibleRangeStart || view?.range_start || automaticStart
  const finish = effectivePreference?.visibleRangeEnd || view?.range_end || automaticFinish
  const totalDays = start && finish ? Math.max(1, daysBetween(start, finish) + 1) : 1
  const gridPreference = effectivePreference?.gridFrequency || view?.grid_frequency || 'auto'
  const gridFrequency: TimelineGridFrequency = gridPreference === 'auto' ? automaticTimelineGridFrequency(start, finish) : gridPreference
  const trackWidth = Math.max(420, totalDays * TIMELINE_GRID_DAY_WIDTH[gridFrequency])
  const ticks = Array.from({ length: totalDays }, (_, day) => ({ day, date: addDays(start, day) }))
    .filter(({ day, date }) => day === 0 || day === totalDays - 1 || isTimelineGridLine(start, date, gridFrequency))
  const sourceOrder = sources.map((item) => item.timeline_id || item.id)
  const sourceIndex = new Map(sourceOrder.map((id, index) => [id, index]))
  const missingSources = sources.filter((source) => source.timeline_id === null || !snapshot.timelines.some((item) => item.id === source.timeline_id))
  const groups = grouping === 'none'
    ? [{ id: 'all', name: 'All activities', missing: false, activities: [...visibleResult].sort((a, b) => a.displayItem.start_date.localeCompare(b.displayItem.start_date) || a.displayItem.finish_date.localeCompare(b.displayItem.finish_date)) }]
    : [...new Map([
      ...sources.map((source) => [source.timeline_id || source.id, { id: source.timeline_id || source.id, name: snapshot.timelines.find((item) => item.id === source.timeline_id)?.name || source.timeline_name, missing: source.timeline_id === null || !snapshot.timelines.some((item) => item.id === source.timeline_id), activities: visibleResult.filter((item) => item.groupId === (source.timeline_id || source.id)) }] as const),
      ...(visibleResult.some((item) => item.groupId === 'detached') ? [['detached', { id: 'detached', name: 'Detached PMO work', missing: false, activities: visibleResult.filter((item) => item.groupId === 'detached') }] as const] : []),
    ]).values()]

  if (!result.length && !missingSources.length) return <div className="combined-timeline-body combined-timeline-body--empty" data-combined-timeline-node-id={node.id}>
    <strong>No activities to show</strong><span>The source timelines remain linked. New activities will appear here automatically.</span>
  </div>

  return <div className="combined-timeline-body" data-combined-timeline-node-id={node.id}>
    {!!missingSources.length && <div className="combined-timeline-warning" role="status"><strong>{missingSources.length} source {missingSources.length === 1 ? 'timeline is' : 'timelines are'} unavailable.</strong><span>The PMO view remains open so its sources can be repaired.</span></div>}
    {!!result.length && <>
      <div className="combined-timeline-scroll">
        <div className="combined-timeline-scroll__content" style={{ width: 190 + trackWidth }}>
        <div className="combined-timeline-axis" style={{ gridTemplateColumns: `190px ${trackWidth}px` }}>
          <b>Programme schedule</b>
          <div className="combined-timeline-calendar">{ticks.map(({ day, date }) => <span key={date} style={{ left: `${(day / totalDays) * 100}%` }}><i />{formatTimelineDate(date)}</span>)}</div>
        </div>
        {groups.map((group) => {
          const isCollapsed = grouping === 'source' && collapsed.has(group.id)
          const colour = group.id === 'detached' ? '#94a3b8' : SOURCE_COLOURS[(sourceIndex.get(group.id) ?? 0) % SOURCE_COLOURS.length]
          return <section className={`combined-timeline-group${group.missing ? ' combined-timeline-group--missing' : ''}`} key={group.id}>
            <button type="button" className="combined-timeline-group__heading" onClick={() => grouping === 'source' && onToggleTimeline(group.id)} aria-expanded={!isCollapsed}>
              <span style={{ background: colour }} />
              <strong>{group.name}</strong>
              {group.missing && <em>Source unavailable</em>}
              <small>{group.activities.length} {group.activities.length === 1 ? 'activity' : 'activities'}</small>
              {grouping === 'source' && <i aria-hidden="true">{isCollapsed ? '›' : '⌄'}</i>}
            </button>
            {!isCollapsed && group.activities.map((activity) => {
              const item = activity.displayItem
              const task = tasks.get(item.task_id)
              const itemColour = group.id === 'detached' ? '#94a3b8' : SOURCE_COLOURS[(sourceIndex.get(activity.groupId) ?? 0) % SOURCE_COLOURS.length]
              const laneLabel = activity.link?.source_lane_label || lanes.get(activity.sourceItem?.lane_id || item.lane_id)?.label || 'Work'
              const dependencies = snapshot.timelineDependencies.filter((dependency) => dependency.predecessor_id === activity.sourceItem?.id || dependency.successor_id === activity.sourceItem?.id).length
              const sourceTimeline = activity.sourceTimeline || snapshot.timelines.find((timeline) => timeline.id === item.timeline_id)
              const context = sourceTimeline ? { view, link: activity.link, sourceTimeline, sourceItem: activity.sourceItem || item, displayItem: item } : null
              const open = () => sourceTimeline && context && onOpenTask(sourceTimeline, activity.sourceItem || item, context)
              return <div className="combined-timeline-row" style={{ gridTemplateColumns: `190px ${trackWidth}px` }} data-timeline-item-id={item.id} key={`${activity.groupId}:${item.id}`}>
                <button type="button" className="combined-timeline-row__label" onClick={open} disabled={!sourceTimeline} title={`${task?.title || 'Activity'} · ${activity.groupName}`}>
                  <strong>{task?.title || 'Activity'}</strong>
                  <small>{laneLabel}{grouping === 'none' ? ` · ${activity.groupName}` : ''}{activity.link && view?.mode !== 'copy' ? ' · Local override' : ''}</small>
                </button>
                <div className="combined-timeline-row__track">
                  {ticks.map(({ day, date }) => <i className="combined-timeline-grid-line" key={date} style={{ left: `${(day / totalDays) * 100}%` }} />)}
                  <CombinedActivityBar item={item} task={task} colour={itemColour} groupName={activity.groupName} rangeStart={start} rangeFinish={finish} totalDays={totalDays} dependencyCount={dependencies} disabled={!sourceTimeline} onOpen={open} onScheduleChange={sourceTimeline && context && onScheduleChange ? (dates) => onScheduleChange(sourceTimeline, activity.sourceItem || item, context, dates) : undefined} />
                </div>
              </div>
            })}
          </section>
        })}
        </div>
      </div>
    </>}
  </div>
}
