import { describe, expect, it } from 'vitest'
import { orderedTimelineTableColumns, type TimelineColumnGeometry } from './tableGeometry'

const columns: TimelineColumnGeometry[] = [
  { key: 'activity', label: 'Activity', defaultWidth: 200 },
  { key: 'status', label: 'Status', defaultWidth: 120 },
  { key: 'notes', label: 'Notes', defaultWidth: 280 },
  { key: 'progress', label: 'Progress', defaultWidth: 88 },
  { key: 'metadata:phase', label: 'Phase', defaultWidth: 150, metadataKey: 'phase' },
]

describe('timeline table geometry', () => {
  it('inserts Notes after Status for saved column orders created before Notes existed', () => {
    expect(orderedTimelineTableColumns(columns, ['metadata:phase', 'activity', 'status', 'progress']).map((column) => column.key)).toEqual([
      'metadata:phase', 'activity', 'status', 'notes', 'progress',
    ])
  })

  it('respects an explicit user position for Notes', () => {
    expect(orderedTimelineTableColumns(columns, ['notes', 'activity', 'status', 'progress', 'metadata:phase']).map((column) => column.key)).toEqual([
      'notes', 'activity', 'status', 'progress', 'metadata:phase',
    ])
  })
})
