import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BpmnPlacementChoiceModal } from './BpmnPlacementChoiceModal'

afterEach(cleanup)

describe('BpmnPlacementChoiceModal', () => {
  it('offers the complete diagram and reference choices explicitly', async () => {
    const onChoose = vi.fn()
    render(<BpmnPlacementChoiceModal processName="Pizza sales order" onChoose={onChoose} onClose={vi.fn()} />)

    expect(screen.getByRole('dialog')).toHaveTextContent('Pizza sales order')
    fireEvent.click(screen.getByRole('button', { name: /Add entire diagram/ }))
    await waitFor(() => expect(onChoose).toHaveBeenCalledWith('entire'))
  })

  it('keeps the modal open and explains a failed graph load', async () => {
    render(<BpmnPlacementChoiceModal processName="Refund" onChoose={async () => { throw new Error('Source diagram is unavailable') }} onClose={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: /Add as reference/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Source diagram is unavailable')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
