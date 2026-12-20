import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimelineImportWizard } from './TimelineImportWizard'
import type { TimelineImportReport, TimelineWorkbookInspection } from './xlsx'

afterEach(cleanup)

const inspection: TimelineWorkbookInspection = {
  columns: [
    { index: 0, header: 'WBS Ref', samples: ['1', '1.1'], suggestedTarget: 'outline', confidence: .78 },
    { index: 1, header: 'Task Descriptin', samples: ['Plan', 'Build'], suggestedTarget: 'activity', confidence: .9 },
    { index: 2, header: 'Business Phase', samples: ['Discovery'], suggestedTarget: 'metadata', confidence: .5 },
  ],
  rows: [['1', 'Plan', 'Discovery'], ['1.1', 'Build', 'Delivery']],
}

const report: TimelineImportReport = {
  dryRun: true,
  canImport: true,
  summary: { totalRows: 2, acceptedRows: 2, skippedRows: 0, createdActivities: 2, updatedActivities: 0, createdLanes: 0, createdAssignments: 0, createdDependencies: 0 },
  issues: [],
}

describe('TimelineImportWizard', () => {
  it('shows guessed mappings and passes the chosen date rule into preview', async () => {
    const onPreview = vi.fn().mockResolvedValue(report)
    render(<TimelineImportWizard fileName="plan.xlsx" inspection={inspection} onClose={vi.fn()} onPreview={onPreview} onImport={vi.fn()} />)

    expect(screen.getByLabelText('Import mapping for Task Descriptin')).toHaveValue('activity')
    expect(screen.getByLabelText('Import mapping for Business Phase')).toHaveValue('metadata')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('radio', { name: /Skip incomplete rows/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Preview import' }))

    await waitFor(() => expect(onPreview).toHaveBeenCalled())
    expect(onPreview.mock.calls[0][1]).toBe('skip_row')
    expect(onPreview.mock.calls[0][0][1]).toMatchObject({ outline: '1.1', activity: 'Build', metadata: { 'Business Phase': 'Delivery' } })
    expect(await screen.findByText('New activities')).toBeInTheDocument()
  })

  it('requires exactly one Activity mapping', () => {
    render(<TimelineImportWizard fileName="plan.xlsx" inspection={inspection} onClose={vi.fn()} onPreview={vi.fn()} onImport={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Import mapping for Task Descriptin'), { target: { value: 'metadata' } })
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
    expect(screen.getByText(/Map one workbook column to Activity/)).toBeInTheDocument()
  })
})
