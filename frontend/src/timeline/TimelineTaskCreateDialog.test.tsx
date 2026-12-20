import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimelineTaskCreateDialog } from './TimelineTaskCreateDialog'

afterEach(cleanup)

describe('TimelineTaskCreateDialog', () => {
  const lanes = [
    { id: 'lane-1', timeline_id: 'timeline-1', label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 },
    { id: 'lane-2', timeline_id: 'timeline-1', label: 'Operations', sort_order: 1, collapsed: false, base_height: 56 },
  ]

  it('shows anchored defaults, locks the lane, and validates parent schedule boundaries inline', async () => {
    const onSubmit = vi.fn(async () => undefined)
    render(<TimelineTaskCreateDialog
      lanes={lanes}
      laneLocked
      parentBounds={{ startDate: '2026-08-01', finishDate: '2026-08-31' }}
      initialValues={{ name: '', startDate: '2026-08-10', finishDate: '2026-08-14', laneId: 'lane-2', isMilestone: false }}
      onClose={() => undefined}
      onSubmit={onSubmit}
    />)

    expect(screen.getByRole('dialog', { name: 'New task' })).toBeVisible()
    expect(screen.getByLabelText('Start')).toHaveValue('2026-08-10')
    expect(screen.getByLabelText('Finish')).toHaveValue('2026-08-14')
    expect(screen.getByLabelText('Lane')).toHaveValue('lane-2')
    expect(screen.getByLabelText('Lane')).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Create task' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Task name is required.')
    fireEvent.change(screen.getByLabelText('Task name'), { target: { value: 'Sibling task' } })
    fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2026-07-31' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create task' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Dates must stay within the parent schedule')
    expect(onSubmit).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2026-08-12' } })
    fireEvent.change(screen.getByLabelText('Finish'), { target: { value: '2026-08-11' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create task' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Finish must be on or after start.')
    fireEvent.change(screen.getByLabelText('Finish'), { target: { value: '2026-08-16' } })
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'milestone' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create task' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({
      name: 'Sibling task', startDate: '2026-08-12', finishDate: '2026-08-16', laneId: 'lane-2', isMilestone: true,
    }))
  })

  it('allows an unanchored lane choice and closes on Escape', () => {
    const onClose = vi.fn()
    render(<TimelineTaskCreateDialog
      lanes={lanes}
      laneLocked={false}
      initialValues={{ name: '', startDate: '2026-08-30', finishDate: '2026-09-03', laneId: 'lane-1', isMilestone: false }}
      onClose={onClose}
      onSubmit={async () => undefined}
    />)

    expect(screen.getByLabelText('Lane')).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Lane'), { target: { value: 'lane-2' } })
    expect(screen.getByLabelText('Lane')).toHaveValue('lane-2')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })
})
