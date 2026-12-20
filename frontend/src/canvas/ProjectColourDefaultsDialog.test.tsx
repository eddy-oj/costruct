import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ProjectColourDefaultsDialog } from './ProjectColourDefaultsDialog'

afterEach(cleanup)

describe('ProjectColourDefaultsDialog', () => {
  it('edits, resets and saves the shared defaults', async () => {
    const onSave = vi.fn()
    const onClose = vi.fn()
    render(<ProjectColourDefaultsDialog defaults={{ bpmnTask: { stroke: '#b45309' } }} canEdit onSave={onSave} onClose={onClose} />)

    expect(screen.getByRole('dialog', { name: 'Project colour defaults' })).toBeInTheDocument()
    expect(screen.getByLabelText('BPMN group fill colour')).toHaveValue('#c2c2c2')
    expect(screen.getByLabelText('BPMN group fill opacity')).toHaveValue('35')
    fireEvent.change(screen.getByLabelText('BPMN group fill colour'), { target: { value: '#fde68a' } })
    fireEvent.change(screen.getByLabelText('BPMN group fill opacity'), { target: { value: '50' } })
    fireEvent.change(screen.getByLabelText('Text text colour'), { target: { value: '#333333' } })
    const taskFieldset = screen.getByLabelText('BPMN task border colour').closest('fieldset')!
    fireEvent.click(taskFieldset.querySelector('button')!)
    fireEvent.click(screen.getByRole('button', { name: 'Save defaults' }))

    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onSave).toHaveBeenCalledWith({ bpmnGroup: { fill: '#fde68a', fillOpacity: 0.5 }, canvasText: { textColor: '#333333' } })
  })

  it('is read-only for people who cannot edit the project', () => {
    render(<ProjectColourDefaultsDialog defaults={{}} canEdit={false} onSave={vi.fn()} onClose={vi.fn()} />)
    expect(screen.getByText('Only project editors can change these defaults.')).toBeInTheDocument()
    expect(screen.getByLabelText('BPMN group fill colour')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Save defaults' })).toBeDisabled()
  })
})
