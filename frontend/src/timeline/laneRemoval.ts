export interface LaneRemovalImpact {
  timelineEntryCount: number
  projectTaskCount: number
  otherTimelines: Array<{ name: string; entryCount: number }>
}

export function laneRemovalWarning(impact: LaneRemovalImpact): string {
  const rows = `${impact.timelineEntryCount} ${impact.timelineEntryCount === 1 ? 'row' : 'rows'}`
  const tasks = `${impact.projectTaskCount} underlying project ${impact.projectTaskCount === 1 ? 'task' : 'tasks'}`
  const elsewhere = impact.otherTimelines.length
    ? ` These tasks also appear in ${impact.otherTimelines.map((other) => `${other.name} (${other.entryCount})`).join(', ')}. Their entries will be removed there too.`
    : ''
  return `This will remove ${rows} from this timeline and delete ${tasks}. This also deletes their project task records and removes them from the task list.${elsewhere} This cannot be undone.`
}
