import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CombinedTimelineDialog } from './CombinedTimelineDialog'

afterEach(cleanup)

const options = [
  { value: 'product', label: 'Product & design' },
  { value: 'technology', label: 'Technology delivery' },
  { value: 'change', label: 'Change & rollout' },
]

describe('CombinedTimelineDialog', () => {
  it('requires two sources and creates a source-grouped PMO working copy', () => {
    const onSubmit = vi.fn()
    render(<CombinedTimelineDialog
      title="Create PMO timeline view"
      message="Combine schedules."
      options={options}
      initial={{ name: 'Programme overview', sourceIds: ['product'], mode: 'live', grouping: 'source' }}
      minimumSources={2}
      showMode
      onCancel={() => undefined}
      onSubmit={onSubmit}
    />)

    fireEvent.click(screen.getByRole('button', { name: 'Create view' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Choose at least 2 timelines.')
    fireEvent.click(screen.getByLabelText('Technology delivery'))
    fireEvent.click(screen.getByRole('radio', { name: /PMO working copy/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Create view' }))
    expect(onSubmit).toHaveBeenCalledWith({
      name: 'Programme overview', sourceIds: ['product', 'technology'], mode: 'copy', grouping: 'source',
    })
  })

  it('filters sources and closes on Escape', () => {
    const onCancel = vi.fn()
    render(<CombinedTimelineDialog
      title="Manage PMO view timelines"
      message="Manage schedules."
      options={options}
      initial={{ name: 'Programme overview', sourceIds: ['product', 'technology'], mode: 'live', grouping: 'source' }}
      minimumSources={1}
      showMode={false}
      onCancel={onCancel}
      onSubmit={() => undefined}
    />)

    fireEvent.change(screen.getByLabelText('Filter source timelines'), { target: { value: 'rollout' } })
    expect(screen.getByLabelText('Change & rollout')).toBeVisible()
    expect(screen.queryByLabelText('Technology delivery')).not.toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onCancel).toHaveBeenCalledOnce()
  })
})
