import type { DialogApi } from '../dialogs/DialogProvider'
import type { CombinedTimelineEditScope, Task, Timeline, TimelineTask } from '../types'

export async function promptCombinedTimelineActivityEdit(
  dialogs: DialogApi,
  timeline: Timeline,
  task: Task,
  item: TimelineTask,
  affectedTimelineNames: string[],
  laneOptions: Array<{ value: string; label: string }>,
  canPropagate: boolean,
): Promise<{ scope: CombinedTimelineEditScope; title: string; startDate: string; finishDate: string; status: string; progress: number; isMilestone: boolean; laneId?: string } | null> {
  const result = await dialogs.form({
    title: 'Edit PMO activity',
    message: `From ${timeline.name}. After reviewing the change, choose whether it stays in this PMO view or also updates the linked source.`,
    confirmLabel: 'Review where to apply',
    fields: [
      { name: 'title', label: 'Activity name', value: task.title, required: true },
      { name: 'start', label: 'Start date', type: 'date', value: item.start_date, required: true },
      { name: 'finish', label: 'Finish date', type: 'date', value: item.finish_date, required: true },
      { name: 'status', label: 'Status', type: 'select', value: task.status, options: [
        { value: 'not_started', label: 'Not started' }, { value: 'in_progress', label: 'In progress' },
        { value: 'complete', label: 'Complete' }, { value: 'blocked', label: 'Blocked' },
      ] },
      { name: 'progress', label: 'Progress (%)', type: 'number', value: String(task.progress) },
      { name: 'milestone', label: 'Activity type', type: 'select', value: task.is_milestone ? 'milestone' : 'activity', options: [
        { value: 'activity', label: 'Standard activity' }, { value: 'milestone', label: 'Milestone' },
      ] },
      ...(laneOptions.length ? [{ name: 'lane', label: 'Source lane', type: 'select' as const, value: item.lane_id, options: laneOptions }] : []),
    ],
  })
  if (!result) return null
  if (result.finish < result.start) {
    await dialogs.alert({ title: 'Invalid schedule', message: 'Finish must be on or after start.', tone: 'danger', confirmLabel: 'Review dates' })
    return null
  }
  const scope = await dialogs.choose<CombinedTimelineEditScope>({
    title: 'Where should this change apply?',
    message: !canPropagate ? 'The linked source is unavailable, so this change can only be kept in the PMO view.' : affectedTimelineNames.length > 1 ? `The linked activity is shared by ${affectedTimelineNames.join(', ')}. Updating the source may be visible in each of them.` : `The linked source is ${timeline.name}.`,
    cancelLabel: 'Cancel',
    choices: [
      { value: 'view_only', label: 'PMO view only', description: 'Keep the linked source unchanged. A local PMO copy is created when needed.', tone: 'primary' },
      ...(canPropagate ? [{ value: 'view_and_source' as const, label: 'PMO view and linked timeline', description: 'Apply the change to this PMO view and its linked source in one transaction.' }] : []),
    ],
  })
  return scope ? {
    scope, title: result.title.trim(), startDate: result.start, finishDate: result.finish, status: result.status,
    progress: Math.max(0, Math.min(100, Number(result.progress) || 0)), isMilestone: result.milestone === 'milestone',
    laneId: result.lane || undefined,
  } : null
}
