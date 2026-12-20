import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AIChatWizard } from './AIChatWizard'

describe('AIChatWizard', () => {
  afterEach(cleanup)

  it('runs the selected-object grilling and readiness flow', () => {
    const submit = vi.fn()
    render(<AIChatWizard kind="grill" selectedObjectCount={3} disabled={false} onCancel={() => undefined} onSubmit={submit} />)

    fireEvent.click(screen.getByRole('button', { name: /Selected objects/ }))
    fireEvent.click(screen.getByRole('button', { name: /Yes, assess readiness/ }))
    expect(screen.getByText('Which readiness areas should I assess?')).toBeVisible()
    fireEvent.click(screen.getByLabelText('Full readiness assessment'))
    fireEvent.click(screen.getByLabelText('Approvals and exceptions'))
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: /Risks and concerns/ }))
    fireEvent.click(screen.getByRole('button', { name: /Deep-dive assessment/ }))

    expect(submit).toHaveBeenCalledWith(expect.stringContaining('[GRILL_ME_SESSION]'), 'plan')
    expect(submit).toHaveBeenCalledWith(expect.stringContaining('scope=selection'), 'plan')
    expect(submit).toHaveBeenCalledWith(expect.stringContaining('readiness_focus=[approvals]'), 'plan')
    expect(submit).toHaveBeenCalledWith(expect.stringContaining('intensity=relentless'), 'plan')
  })

  it('prepares project-plan updates as governed agent work', () => {
    const submit = vi.fn()
    render(<AIChatWizard kind="planning" selectedObjectCount={0} disabled={false} onCancel={() => undefined} onSubmit={submit} />)

    fireEvent.click(screen.getByRole('button', { name: /Update the project plan/ }))
    fireEvent.change(screen.getByLabelText('Plan update'), { target: { value: 'Move the API milestone back two weeks' } })
    fireEvent.click(screen.getByRole('button', { name: 'Prepare update' }))

    expect(submit).toHaveBeenCalledWith(expect.stringContaining('action=update_project_plan'), 'agent')
    expect(submit).toHaveBeenCalledWith(expect.stringContaining('Move the API milestone back two weeks'), 'agent')
  })
})
