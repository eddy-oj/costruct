import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimelineExportModal } from './TimelineExportModal'

afterEach(cleanup)

describe('TimelineExportModal', () => {
  it('defaults to a black header with white text and combined assignments', () => {
    const onExport = vi.fn()
    render(<TimelineExportModal timelineName="Delivery plan" onClose={vi.fn()} onExport={onExport} />)

    expect(screen.getByLabelText('Header background colour')).toHaveValue('#000000')
    expect(screen.getByLabelText('Header text colour')).toHaveValue('#ffffff')
    expect(screen.getByRole('radio', { name: /Combined column/ })).toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Export XLSX' }))

    expect(onExport).toHaveBeenCalledWith({
      headerBackgroundColor: '#000000',
      headerTextColor: '#ffffff',
      assignmentLayout: 'combined',
    })
  })

  it('allows separate RACI columns and custom header colours', () => {
    const onExport = vi.fn()
    render(<TimelineExportModal timelineName="Delivery plan" onClose={vi.fn()} onExport={onExport} />)

    fireEvent.change(screen.getByLabelText('Header background colour'), { target: { value: '#123456' } })
    fireEvent.change(screen.getByLabelText('Header text colour'), { target: { value: '#fedcba' } })
    fireEvent.click(screen.getByRole('radio', { name: /Separate RACI columns/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Export XLSX' }))

    expect(onExport).toHaveBeenCalledWith({
      headerBackgroundColor: '#123456',
      headerTextColor: '#fedcba',
      assignmentLayout: 'separate',
    })
  })
})
