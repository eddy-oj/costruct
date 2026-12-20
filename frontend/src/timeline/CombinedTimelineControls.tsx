import { useState } from 'react'
import type { CombinedTimelinePreference, TimelineGridPreference, TimelineHierarchyFilter } from '../types'
import { formatTimelineDate } from './dateFormat'
import { TimelineRangeModal } from './TimelineRangeModal'
import { TimelineSettingPopover } from './TimelineSettingPopover'

export function CombinedTimelineControls({ preference, maximumDepth, automaticRange, canEditShared, onHierarchy, onGrid, onRange, onReset }: {
  preference: CombinedTimelinePreference
  maximumDepth: number
  automaticRange: { start: string; finish: string }
  canEditShared: boolean
  onHierarchy: (value: TimelineHierarchyFilter, scope: 'personal' | 'project') => Promise<void>
  onGrid: (value: TimelineGridPreference, scope: 'personal' | 'project') => Promise<void>
  onRange: (scope: 'personal' | 'project', start: string, finish: string) => Promise<void>
  onReset: (setting: 'hierarchy' | 'grid' | 'date_range', scope: 'personal' | 'project') => Promise<void>
}) {
  const [rangeOpen, setRangeOpen] = useState(false)
  const hierarchyOptions = [
    ...Array.from({ length: Math.max(1, maximumDepth) }, (_, index) => ({
      value: `level:${index + 1}`,
      label: index === 0 ? 'Level 1 · Root tasks' : `Levels 1–${index + 1}`,
    })),
    { value: 'all', label: 'All levels' },
  ]
  const gridOptions = [
    { value: 'auto', label: 'Auto' },
    { value: 'daily', label: 'Daily' },
    { value: 'weekly', label: 'Weekly' },
    { value: 'fortnightly', label: '2-weekly' },
    { value: 'monthly', label: 'Monthly' },
  ]
  const range = preference.visibleRangeStart && preference.visibleRangeEnd
    ? { start: preference.visibleRangeStart, finish: preference.visibleRangeEnd }
    : automaticRange
  const hierarchyLabel = hierarchyOptions.find((option) => option.value === preference.hierarchyFilter)?.label || preference.hierarchyFilter
  const gridLabel = gridOptions.find((option) => option.value === preference.gridFrequency)?.label || preference.gridFrequency

  return <>
    <TimelineSettingPopover
      label="Hierarchy" valueLabel={hierarchyLabel} value={preference.hierarchyFilter}
      options={hierarchyOptions} shared={preference.sharedHierarchyFilter} canShare={canEditShared}
      hasPersonalOverride={preference.personalOverrides.hierarchy}
      onApply={(value, scope) => onHierarchy(value as TimelineHierarchyFilter, scope)}
      onUseShared={() => onReset('hierarchy', 'personal')}
    />
    <button type="button" className="combined-timeline-range-control" aria-label="Combined timeline date range" onClick={() => setRangeOpen(true)}>
      <span>Date range{preference.personalOverrides.dateRange ? ' · Only me' : ''}</span>
      <strong>{formatTimelineDate(range.start)} – {formatTimelineDate(range.finish)}</strong>
    </button>
    <TimelineSettingPopover
      label="Grid" valueLabel={gridLabel} value={preference.gridFrequency}
      options={gridOptions} shared={preference.sharedGridFrequency} canShare={canEditShared}
      hasPersonalOverride={preference.personalOverrides.grid}
      onApply={(value, scope) => onGrid(value as TimelineGridPreference, scope)}
      onUseShared={() => onReset('grid', 'personal')}
    />
    {rangeOpen && <TimelineRangeModal
      range={range}
      hasPersonalRange={preference.personalOverrides.dateRange}
      canEditSharedRange={canEditShared}
      onApply={onRange}
      onReset={() => onReset('date_range', 'personal')}
      onClose={() => setRangeOpen(false)}
    />}
    {!preference.personalOverrides.dateRange && preference.sharedRangeStart && preference.sharedRangeEnd && canEditShared && <button
      type="button" className="combined-timeline-range-reset"
      onClick={() => void onReset('date_range', 'project')}
    >Use automatic range for everyone</button>}
  </>
}
